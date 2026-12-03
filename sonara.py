#!/usr/bin/env python3
"""Local PDF-to-speech prototype using Poppler and Piper subprocesses."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any

from document import (
    Document,
    extract_docx_document,
    extract_epub_document,
    extract_txt_document,
    parse_bbox_layout,
)
from narration import (
    DICTIONARY_ID_PREFIX,
    SENTENCE_PAUSE_STYLES,
    NarrationError,
    build_narration_plan,
    load_pronunciation_dictionary,
)
from parent_watch import start_parent_watch
from tts_engine import (
    KOKORO_JOINS,
    KokoroEngine,
    KokoroSettings,
    PiperEngine,
    PiperSettings,
    SynthesisStream,
    TtsError,
    kokoro_controls,
    kokoro_language,
    piper_controls,
    validate_voice_name,
)
from resource_policy import get_resource_profile
from word_timing import unit_timings


# 2: adds total_units/completed_units/complete to every manifest, and page_count.
MANIFEST_SCHEMA_VERSION = 2
# One JSON line per finished passage, after a header line with the manifest's
# fields; written while synthesis runs and removed once audio_chunks.json is.
# Rewriting the whole manifest after every passage cost 17 GB of writes for a
# 3,000-passage book (docs/BENCHMARKS.md, "Following a long synthesis").
PROGRESS_LOG = "audio_chunks.progress.jsonl"


class SonaraError(RuntimeError):
    """A user-actionable extraction or synthesis error."""


MAX_PDF_BYTES = 100 * 1024 * 1024
MAX_BBOX_OUTPUT_BYTES = 32 * 1024 * 1024
MAX_TOOL_STDERR_BYTES = 1024 * 1024
PDF_EXTRACTION_TIMEOUT_SECONDS = 60


def extract_pdf(pdf: Path, pdftotext: str = "pdftotext") -> str:
    """Compatibility helper returning source text in structured block order."""
    return extract_document(pdf, pdftotext).text


def extract_document(document_path: Path, pdftotext: str = "pdftotext") -> Document:
    """Extract a supported document (.pdf, .txt/.text, .md, .docx, .epub) into a schema-v1 Document."""
    ext = document_path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf_document(document_path, pdftotext)
    elif ext in (".txt", ".text", ".md", ".markdown"):
        try:
            return extract_txt_document(document_path)
        except ValueError as exc:
            raise SonaraError(str(exc)) from exc
    elif ext == ".docx":
        try:
            return extract_docx_document(document_path)
        except ValueError as exc:
            raise SonaraError(str(exc)) from exc
    elif ext == ".epub":
        try:
            return extract_epub_document(document_path)
        except ValueError as exc:
            raise SonaraError(str(exc)) from exc
    else:
        raise SonaraError(
            f"Unsupported document format: '{ext}'. Supported formats are: .pdf, .txt, .text, .md, .docx, .epub"
        )


def extract_pdf_document(pdf: Path, pdftotext: str = "pdftotext") -> Document:
    if not pdf.is_file():
        raise SonaraError(f"PDF does not exist or is not a file: {pdf}")
    try:
        pdf_size = pdf.stat().st_size
    except OSError as exc:
        raise SonaraError(f"Could not inspect PDF: {exc}") from exc
    if pdf_size > MAX_PDF_BYTES:
        raise SonaraError(f"PDF is larger than the {MAX_PDF_BYTES // (1024 * 1024)} MiB extraction limit.")
    try:
        source_sha256 = _file_sha256(pdf)
    except OSError as exc:
        raise SonaraError(f"Could not read PDF for integrity metadata: {exc}") from exc
    executable = shutil.which(pdftotext)
    if executable is None:
        raise SonaraError(f"pdftotext was not found: {pdftotext}")
    version = _pdftotext_version(executable)
    command = [executable, "-bbox-layout", "-enc", "UTF-8", str(pdf), "-"]
    stdout, stderr, returncode, failure = _run_bounded(command)
    if failure == "timeout":
        raise SonaraError(f"PDF extraction exceeded {PDF_EXTRACTION_TIMEOUT_SECONDS} seconds and was stopped.")
    if failure == "stdout_limit":
        raise SonaraError(f"PDF extraction output exceeded the {MAX_BBOX_OUTPUT_BYTES // (1024 * 1024)} MiB limit.")
    if failure == "stderr_limit":
        raise SonaraError("PDF extraction produced excessive diagnostic output and was stopped.")
    if returncode != 0:
        detail = stderr.decode("utf-8", errors="replace").strip() or f"exit status {returncode}"
        raise SonaraError(f"PDF extraction failed: {detail}")
    try:
        markup = stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SonaraError("Poppler returned text that was not valid UTF-8 despite the UTF-8 output setting.") from exc
    try:
        document = parse_bbox_layout(
            markup,
            source_name=pdf.name,
            source_sha256=source_sha256,
            extractor_version=version,
        )
    except ValueError as exc:
        if "No selectable text was found" in str(exc):
            from ocr import is_tesseract_available, extract_scanned_pdf, page_sizes_from_bbox_layout
            if is_tesseract_available():
                try:
                    # The bbox pass already lists every page and its size, so
                    # OCR does not need pdfinfo (which packaged builds omit).
                    return extract_scanned_pdf(pdf, page_sizes=page_sizes_from_bbox_layout(markup) or None)
                except Exception as ocr_err:
                    raise SonaraError(f"No selectable text was found, and OCR failed: {ocr_err}") from ocr_err
            raise SonaraError(
                "No selectable text was found. This may be a scanned PDF, and Tesseract OCR is not installed. "
                "To enable reading for scanned documents, install 'tesseract-ocr' "
                "or provide a document with selectable text."
            )
        raise SonaraError(str(exc)) from exc
    return document


def _run_bounded(command: list[str]) -> tuple[bytes, bytes, int, str | None]:
    """Run Poppler while bounding captured output and wall-clock time."""
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise SonaraError(f"Could not start pdftotext: {exc}") from exc

    stdout = bytearray()
    stderr = bytearray()
    exceeded = {"stdout": threading.Event(), "stderr": threading.Event()}

    def drain(stream, destination: bytearray, limit: int, event: threading.Event) -> None:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                return
            remaining = limit + 1 - len(destination)
            if remaining > 0:
                destination.extend(chunk[:remaining])
            if len(destination) > limit:
                event.set()
                return

    readers = [
        threading.Thread(target=drain, args=(process.stdout, stdout, MAX_BBOX_OUTPUT_BYTES, exceeded["stdout"]), daemon=True),
        threading.Thread(target=drain, args=(process.stderr, stderr, MAX_TOOL_STDERR_BYTES, exceeded["stderr"]), daemon=True),
    ]
    for reader in readers:
        reader.start()

    deadline = time.monotonic() + PDF_EXTRACTION_TIMEOUT_SECONDS
    failure = None
    while process.poll() is None:
        if exceeded["stdout"].is_set():
            failure = "stdout_limit"
        elif exceeded["stderr"].is_set():
            failure = "stderr_limit"
        elif time.monotonic() >= deadline:
            failure = "timeout"
        if failure is not None:
            process.kill()
            break
        time.sleep(0.025)
    returncode = process.wait()
    for reader in readers:
        reader.join()
    process.stdout.close()
    process.stderr.close()
    if failure is None:
        if exceeded["stdout"].is_set():
            failure = "stdout_limit"
        elif exceeded["stderr"].is_set():
            failure = "stderr_limit"
    return bytes(stdout), bytes(stderr), returncode, failure


@lru_cache(maxsize=8)
def _pdftotext_version(executable: str) -> str:
    try:
        result = subprocess.run([executable, "-v"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    output = result.stdout + result.stderr
    match = re.search(r"pdftotext version\s+([^\s]+)", output, re.IGNORECASE)
    return match.group(1) if match else "unknown"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def synthesize(text: str, voice: str, data_dir: Path, output: Path, piper: str) -> None:
    try:
        validate_voice_name(voice)
    except ValueError as exc:
        raise SonaraError(str(exc)) from exc
    if len(text.encode("utf-8")) > 100_000:
        raise SonaraError(
            "The one-shot Piper executable path supports up to 100 KB of text; "
            "use the default installed Python engine for chunked synthesis."
        )
    if piper == "piper":
        try:
            module_available = importlib.util.find_spec("piper") is not None
        except ModuleNotFoundError:
            module_available = False
        if module_available:
            command_prefix = [sys.executable, "-m", "piper"]
        else:
            executable = shutil.which(piper)
            if executable is None:
                raise SonaraError(f"Piper was not found: {piper}. Install piper-tts in an isolated environment or provide --piper.")
            command_prefix = [executable]
    else:
        executable = shutil.which(piper)
        if executable is None:
            raise SonaraError(f"Piper executable was not found: {piper}")
        command_prefix = [executable]
    if not data_dir.is_dir():
        raise SonaraError(f"Piper data directory does not exist: {data_dir}")
    try:
        with tempfile.TemporaryDirectory(prefix="sonara-piper-input-") as temp_dir:
            input_path = Path(temp_dir) / "document.txt"
            input_path.write_text(text, encoding="utf-8")
            command = command_prefix + [
                "-m", voice,
                "--data-dir", str(data_dir),
                "--output_file", str(output),
                "--input-file", str(input_path),
            ]
            result = subprocess.run(command, check=False, capture_output=True, text=True, encoding="utf-8")
    except OSError as exc:
        raise SonaraError(f"Could not run Piper speech synthesis: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        raise SonaraError(f"Speech synthesis failed: {detail}")
    if not output.is_file() or output.stat().st_size == 0:
        raise SonaraError("Piper reported success but did not create a non-empty WAV file.")


def _word_fields(chunk) -> dict:
    """``words`` ([start, end, t0, t1] in source-block offsets and seconds)
    and ``word_timing`` ("engine" or "estimate") for one chunk."""
    words, kind = unit_timings(
        chunk.source_text, chunk.spoken_text, chunk.source_start, chunk.duration_seconds, chunk.word_times,
    )
    return {"words": words, "word_timing": kind}


def read_document(args: argparse.Namespace) -> Path:
    """Extract, plan and synthesize a document; return its audio manifest path."""
    doc_path = (getattr(args, "document", None) or getattr(args, "pdf", None))
    if doc_path is None:
        raise SonaraError("No input document was specified.")
    doc_path = doc_path.expanduser().resolve()
    document = extract_document(doc_path, getattr(args, "pdftotext", "pdftotext"))
    text = document.text
    for note in document.notes:
        page = f" (page {note.page})" if note.page is not None else ""
        print(f"sonara: review: {note.message}{page}", file=sys.stderr)
    out = args.output_dir.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(out / "extracted_document.json", document.to_dict())
    _write_text_atomic(out / "document_text.txt", text)
    speech = out / "speech.wav"
    old_manifest = _load_audio_manifest(out / "audio_chunks.json")
    data_dir = args.data_dir.expanduser().resolve()
    try:
        plan = _plan(document, args)
    except NarrationError as exc:
        raise SonaraError(f"Could not plan document narration: {exc}") from exc
    cache_dir = getattr(args, "cache_dir", None)
    cache_dir = cache_dir.expanduser().resolve() if cache_dir is not None else out / ".sonara-audio-cache"
    write_combined = not getattr(args, "no_combined_audio", False)
    if getattr(args, "engine", "piper") == "kokoro":
        manifest = _synthesize_plan(
            plan, args.voice, data_dir, speech,
            variation=getattr(args, "variation", "voice_default"),
            sentence_pauses=getattr(args, "sentence_pauses", "fixed"),
            engine_name="kokoro",
            kokoro_dir=getattr(args, "kokoro_dir", Path("models/kokoro")),
            kokoro_settings=_kokoro_settings(args),
            resource_profile=getattr(args, "resource_profile", "standard"),
            cache_dir=cache_dir,
            write_combined=write_combined,
            page_count=document.page_count,
        )
    elif _piper_python_api_available(args.piper):
        manifest = _synthesize_plan(
            plan, args.voice, data_dir, speech,
            variation=getattr(args, "variation", "voice_default"),
            sentence_pauses=getattr(args, "sentence_pauses", "fixed"),
            piper_settings=_piper_settings(args),
            resource_profile=getattr(args, "resource_profile", "standard"),
            cache_dir=cache_dir,
            write_combined=write_combined,
            page_count=document.page_count,
        )
    else:
        # Keep explicit executable overrides and the PATH fallback working.
        synthesize(" ".join(unit.spoken_text for unit in plan.units), args.voice, data_dir, speech, args.piper)
        manifest = _legacy_audio_manifest(document, speech, args.voice)
        _write_json_atomic(out / "audio_chunks.json", manifest)
    _cleanup_old_chunks(out, old_manifest, manifest)
    return out / "audio_chunks.json"


def _engine_name(args: argparse.Namespace) -> str:
    return getattr(args, "engine", "piper") or "piper"


def _plan(document: Document, args: argparse.Namespace):
    """The narration plan for the selected engine, voice and dictionary."""
    dictionary_path = getattr(args, "pronunciations", None)
    dictionary = load_pronunciation_dictionary(dictionary_path.expanduser()) if dictionary_path else ()
    return build_narration_plan(
        document,
        language=_narration_language(args),
        expand_dates=getattr(args, "expand_dates", False),
        expand_citations=getattr(args, "expand_citations", False),
        voice=args.voice,
        engine=_engine_name(args),
        pronunciation_dictionary=dictionary,
    )


def _piper_settings(args: argparse.Namespace) -> PiperSettings:
    try:
        return PiperSettings(
            length_scale=getattr(args, "piper_length_scale", None),
            noise_scale=getattr(args, "piper_noise_scale", None),
            noise_w=getattr(args, "piper_noise_w", None),
            speaker=getattr(args, "piper_speaker", None),
        )
    except ValueError as exc:
        raise SonaraError(str(exc)) from exc


def _kokoro_settings(args: argparse.Namespace) -> KokoroSettings:
    defaults = KokoroSettings()
    try:
        return KokoroSettings(
            sentence_pause_s=_or_default(getattr(args, "kokoro_sentence_pause", None), defaults.sentence_pause_s),
            clause_pause_s=_or_default(getattr(args, "kokoro_clause_pause", None), defaults.clause_pause_s),
            sentence_pauses=getattr(args, "sentence_pauses", "fixed") or "fixed",
            joins=getattr(args, "kokoro_joins", None) or defaults.joins,
            grouping=(getattr(args, "kokoro_grouping", None) or "off") == "on",
        )
    except ValueError as exc:
        raise SonaraError(str(exc)) from exc


def _or_default(value, default):
    return default if value is None else value


def engine_controls(args: argparse.Namespace) -> dict[str, Any]:
    """Engine-specific settings the selected voice accepts, for the CLI and the app."""
    if _engine_name(args) == "kokoro":
        controls = kokoro_controls()
    else:
        config_path = args.data_dir.expanduser().resolve() / f"{validate_voice_name(args.voice)}.onnx.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SonaraError(f"Could not read the Piper voice configuration: {exc}") from exc
        controls = piper_controls(config)
    return {"engine": _engine_name(args), "voice": args.voice, "controls": [control.to_dict() for control in controls]}


def _piper_python_api_available(piper: str) -> bool:
    if piper != "piper":
        return False
    try:
        return importlib.util.find_spec("piper") is not None
    except ModuleNotFoundError:
        return False


def _narration_language(args: argparse.Namespace) -> str:
    """Language for narration rules: from the Kokoro voice prefix or the Piper voice ID."""
    if getattr(args, "engine", "piper") == "kokoro":
        try:
            return kokoro_language(args.voice)[1]
        except TtsError as exc:
            raise SonaraError(str(exc)) from exc
    return _voice_language(args.voice)


def _voice_language(voice: str) -> str:
    """Read the language prefix from installed Piper voice IDs such as en_US-name."""
    candidate = voice.split("-", 1)[0]
    return candidate if re.fullmatch(r"[a-z]{2}(?:_[A-Z]{2})?", candidate) else "und"


def preview_document(args: argparse.Namespace) -> dict[str, Any]:
    """Return a bounded preview of planned spoken text without generating audio."""
    document = extract_document(args.document.expanduser().resolve(), getattr(args, "pdftotext", "pdftotext"))
    try:
        plan = _plan(document, args)
    except NarrationError as exc:
        raise SonaraError(f"Could not plan document narration: {exc}") from exc
    units = []
    for unit in plan.units[:12]:
        changes = [{
            "overrideId": change.override_id,
            "sourceTerm": change.source_term,
            "replacement": change.replacement,
            "matchedSourceText": change.matched_source_text,
            "sourceStart": change.source_start,
            "sourceEnd": change.source_end,
            "origin": _change_origin(change.override_id),
        } for change in unit.applied_overrides]
        units.append({
            "order": unit.order,
            "sourceText": _preview_text(unit.source_text),
            "spokenText": _preview_text(unit.spoken_text),
            "contentType": unit.content_type,
            "changes": changes,
        })
    return {
        "sourceName": document.source_name,
        "language": _narration_language(args),
        "engine": _engine_name(args),
        "totalUnits": len(plan.units),
        "units": units,
    }


def _change_origin(rule_id: str) -> str:
    if rule_id.startswith(DICTIONARY_ID_PREFIX):
        return "dictionary"
    return "automatic" if rule_id.startswith("auto:") else "override"


def _preview_text(value: str, limit: int = 700) -> str:
    return value if len(value) <= limit else value[:limit].rstrip() + "…"


def _synthesize_plan(
    plan,
    voice: str,
    data_dir: Path,
    output: Path,
    *,
    variation: str = "voice_default",
    sentence_pauses: str = "fixed",
    engine_name: str = "piper",
    kokoro_dir: Path = Path("models/kokoro"),
    kokoro_settings: KokoroSettings | None = None,
    piper_settings: PiperSettings | None = None,
    resource_profile: str = "standard",
    cache_dir: Path | None = None,
    write_combined: bool = True,
    page_count: int | None = None,
) -> dict[str, Any]:
    """Generate mapped unit WAVs with one worker and return a playback manifest.

    The manifest is rewritten after every passage (``complete: false``) so a
    reader can start before synthesis ends. ``write_combined=False`` skips the
    whole-document ``speech.wav``, which only the CLI needs.
    """
    try:
        validate_voice_name(voice)
        policy = get_resource_profile(resource_profile)
        if engine_name == "kokoro":
            engine = KokoroEngine(kokoro_dir, voice=voice, settings=kokoro_settings)
        else:
            model_path = data_dir / f"{voice}.onnx"
            config_path = model_path.with_suffix(model_path.suffix + ".json")
            engine = PiperEngine(
                model_path, config_path, variation=variation, sentence_pauses=sentence_pauses, settings=piper_settings,
            )
    except (TtsError, ValueError) as exc:
        raise SonaraError(str(exc)) from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    if cache_dir is None:
        cache_dir = output.parent / ".sonara-audio-cache"
    audio_format = engine.capabilities.audio_format
    temporary_output: Path | None = None
    if write_combined:
        temp_handle = tempfile.NamedTemporaryFile(
            prefix=".sonara-speech-", suffix=".wav", dir=output.parent, delete=False
        )
        temporary_output = Path(temp_handle.name)
        temp_handle.close()
    manifest_chunks: list[dict[str, Any]] = []
    chunk_root = output.parent / "chunks"
    run_chunk_dir = chunk_root / plan.document_source_sha256 / uuid.uuid4().hex
    try:
        run_chunk_dir.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        _unlink_optional(temporary_output)
        engine.close()
        raise SonaraError(f"Could not prepare the document audio directory: {exc}") from exc
    manifest_committed = False

    def manifest_for(complete: bool) -> dict[str, Any]:
        return {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "document_source_sha256": plan.document_source_sha256,
            "narration_ruleset_version": plan.ruleset_version,
            "engine": engine.capabilities.engine,
            "engine_version": engine.capabilities.engine_version,
            "voice": engine.capabilities.voice,
            "language": engine.capabilities.language,
            "page_count": page_count,
            "audio_format": {
                "sample_rate": audio_format.sample_rate,
                "channels": audio_format.channels,
                "sample_width_bytes": audio_format.sample_width_bytes,
            },
            "total_units": len(plan.units),
            "completed_units": len(manifest_chunks),
            "complete": complete,
            "chunks": list(manifest_chunks),
        }

    progress_path = output.parent / PROGRESS_LOG
    try:
        with contextlib.ExitStack() as stack:
            # While the run lasts, the desktop app follows this log; the
            # manifest itself is written once, when every passage is ready.
            progress = stack.enter_context(progress_path.open("w", encoding="utf-8"))
            header = manifest_for(False)
            del header["chunks"], header["completed_units"]
            _append_json_line(progress, header)
            combined = None
            if temporary_output is not None:
                combined = stack.enter_context(wave.open(str(temporary_output), "wb"))
                combined.setnchannels(audio_format.channels)
                combined.setsampwidth(audio_format.sample_width_bytes)
                combined.setframerate(audio_format.sample_rate)
            chunk_count = 0
            with SynthesisStream(
                engine,
                plan,
                prefetch_chunks=policy.tts_prefetch_chunks,
                cache_dir=cache_dir,
                cache_max_bytes=policy.audio_cache_bytes,
            ) as chunks:
                for chunk in chunks:
                    chunk_name = f"chunk-{chunk.sequence:06d}.wav"
                    chunk_path = run_chunk_dir / chunk_name
                    _copy_file_atomic(chunk.wav_path, chunk_path)
                    audio_file = chunk_path.relative_to(output.parent).as_posix()
                    with wave.open(str(chunk.wav_path), "rb") as source:
                        if (
                            source.getframerate() != audio_format.sample_rate
                            or source.getnchannels() != audio_format.channels
                            or source.getsampwidth() != audio_format.sample_width_bytes
                        ):
                            raise SonaraError("Piper returned incompatible audio chunk formats.")
                        if combined is not None:
                            _append_to_combined(combined, source, plan, chunk.sequence)
                    manifest_chunks.append({
                        "sequence": chunk.sequence,
                        "unit_id": chunk.unit_id,
                        "source_block_id": chunk.source_block_id,
                        "source_start": chunk.source_start,
                        "source_end": chunk.source_end,
                        "content_type": plan.units[chunk.sequence].content_type,
                        "pause_after_ms": plan.units[chunk.sequence].pause_after_ms,
                        "duration_seconds": chunk.duration_seconds,
                        "audio_file": audio_file,
                        **_word_fields(chunk),
                    })
                    chunk_count += 1
                    _append_json_line(progress, manifest_chunks[-1])
            if chunk_count == 0:
                raise SonaraError("Narration plan contains no speech units.")
        if temporary_output is not None:
            os.replace(temporary_output, output)
        manifest = manifest_for(True)
        _write_json_atomic(output.with_name("audio_chunks.json"), manifest)
        manifest_committed = True
        _unlink_optional(progress_path)
        return manifest
    except TtsError as exc:
        _unlink_optional(temporary_output)
        raise SonaraError(str(exc)) from exc
    except (OSError, wave.Error) as exc:
        _unlink_optional(temporary_output)
        raise SonaraError(f"Could not assemble synthesized audio: {exc}") from exc
    except BaseException:
        _unlink_optional(temporary_output)
        raise
    finally:
        engine.close()
        if not manifest_committed:
            shutil.rmtree(run_chunk_dir, ignore_errors=True)
            _unlink_optional(progress_path)


def _append_to_combined(combined: wave.Wave_write, source: wave.Wave_read, plan, sequence: int) -> None:
    if sequence > 0:
        # Chunks are trimmed to short edge pads, so write the planned pause
        # the player would leave between them.
        pause_frames = round(combined.getframerate() * plan.units[sequence - 1].pause_after_ms / 1000)
        combined.writeframes(bytes(pause_frames * combined.getnchannels() * combined.getsampwidth()))
    frames_left = source.getnframes()
    while frames_left:
        frames = source.readframes(min(frames_left, 65_536))
        if not frames:
            raise SonaraError("A synthesized WAV chunk ended before its declared frame count.")
        combined.writeframes(frames)
        frames_left -= len(frames) // (source.getnchannels() * source.getsampwidth())


def _unlink_optional(path: Path | None) -> None:
    if path is not None:
        path.unlink(missing_ok=True)


def _legacy_audio_manifest(document: Document, speech: Path, voice: str) -> dict[str, Any]:
    try:
        with wave.open(str(speech), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
            audio_format = {
                "sample_rate": audio.getframerate(),
                "channels": audio.getnchannels(),
                "sample_width_bytes": audio.getsampwidth(),
            }
    except (OSError, EOFError, wave.Error, ZeroDivisionError) as exc:
        raise SonaraError(f"Could not inspect the one-shot Piper WAV: {exc}") from exc
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "document_source_sha256": document.source_sha256,
        "narration_ruleset_version": "legacy-whole-document",
        "engine": "Piper CLI override",
        "voice": voice,
        "page_count": document.page_count,
        "audio_format": audio_format,
        "total_units": 1,
        "completed_units": 1,
        "complete": True,
        "chunks": [{
            "sequence": 0,
            "unit_id": "legacy-whole-document",
            "source_block_id": None,
            "source_start": 0,
            "source_end": len(document.text),
            "pause_after_ms": 0,
            "duration_seconds": duration,
            "audio_file": "speech.wav",
        }],
    }


def _load_audio_manifest(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and isinstance(value.get("chunks"), list) else None


def _cleanup_old_chunks(
    output_dir: Path,
    old_manifest: dict[str, Any] | None,
    new_manifest: dict[str, Any],
) -> None:
    """Delete only old WAVs explicitly named by the previous Sonara manifest."""
    if old_manifest is None:
        return
    chunk_root = (output_dir / "chunks").resolve()
    current_files = {
        item.get("audio_file")
        for item in new_manifest.get("chunks", [])
        if isinstance(item, dict) and isinstance(item.get("audio_file"), str)
    }
    for item in old_manifest.get("chunks", []):
        if not isinstance(item, dict):
            continue
        audio_file = item.get("audio_file")
        if not isinstance(audio_file, str) or audio_file in current_files:
            continue
        candidate = (output_dir / audio_file).resolve()
        if candidate == chunk_root or not candidate.is_relative_to(chunk_root):
            continue
        if candidate.is_file():
            candidate.unlink()
        parent = candidate.parent
        while parent != chunk_root and parent.is_relative_to(chunk_root):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


def _copy_file_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _append_json_line(handle: Any, value: dict[str, Any]) -> None:
    """Append one compact JSON line, flushed so a reader sees whole lines."""
    handle.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
    handle.flush()


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_text_atomic(path: Path, value: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(value, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _voice_argument(value: str) -> str:
    try:
        return validate_voice_name(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sonara", description="Read a document (.pdf, .txt, .text, .md, .docx, .epub) aloud with local Piper TTS.")
    sub = parser.add_subparsers(dest="command", required=True)
    read = sub.add_parser("read", help="extract a document (.pdf, .txt, .text, .md, .docx, .epub) and synthesize mapped passage WAVs with a manifest")
    read.add_argument("document", type=Path, metavar="DOCUMENT", help="Path to document (.pdf, .txt, .text, .md, .docx, .epub)")
    read.add_argument("--voice", required=True, type=_voice_argument, help="installed Piper voice model name or Kokoro voice id")
    read.add_argument("--engine", choices=("piper", "kokoro"), default="piper", help="local speech engine")
    read.add_argument("--resource-profile", choices=("low_resource", "standard", "high_performance"), default="standard", help="resource policy; does not change the selected model or voice")
    read.add_argument("--kokoro-dir", type=Path, default=Path("models/kokoro"), help="directory containing Kokoro ONNX and voice files")
    read.add_argument(
        "--variation",
        choices=("voice_default", "less", "more"),
        default="voice_default",
        help="Piper variation profile; voice_default preserves the model's configured values",
    )
    read.add_argument(
        "--sentence-pauses",
        choices=SENTENCE_PAUSE_STYLES,
        default="fixed",
        help="pause between sentences of a passage: one fixed pause, or longer after questions and exclamations (experimental; Piper and Kokoro)",
    )
    read.add_argument("--pronunciations", type=Path, default=None, help="pronunciation dictionary (JSON, see docs/CONFIGURATION.md); entries apply where they occur")
    piper = read.add_argument_group("Piper settings (replace the voice's configured values)")
    piper.add_argument("--piper-length-scale", type=float, default=None, help="tempo before the reading speed, 0.5-2.0 (higher is slower)")
    piper.add_argument("--piper-noise-scale", type=float, default=None, help="waveform variation, 0-1; overrides --variation")
    piper.add_argument("--piper-noise-w", type=float, default=None, help="phoneme timing variation, 0-1; overrides --variation")
    piper.add_argument("--piper-speaker", default=None, help="speaker name or number, for multi-speaker voices")
    kokoro = read.add_argument_group("Kokoro settings")
    kokoro.add_argument("--kokoro-sentence-pause", type=float, default=None, help="seconds after a sentence inside a passage (default 0.25)")
    kokoro.add_argument("--kokoro-clause-pause", type=float, default=None, help="seconds after a comma, semicolon or colon (default 0.1)")
    kokoro.add_argument("--kokoro-joins", choices=KOKORO_JOINS, default=None, help="how passages over 510 phonemes are joined (default batch)")
    kokoro.add_argument("--kokoro-grouping", choices=("off", "on"), default=None,
                        help="speak short neighbouring passages in one request (experimental; default off)")
    read.add_argument("--data-dir", type=Path, required=True, help="directory containing the reviewed Piper voice files")
    read.add_argument("--output-dir", type=Path, default=Path("sonara-reading"))
    read.add_argument("--cache-dir", type=Path, default=None, help="synthesis cache directory (default: .sonara-audio-cache inside --output-dir)")
    read.add_argument("--no-combined-audio", action="store_true", help="write only the per-passage WAVs, not the combined speech.wav")
    read.add_argument(
        "--piper",
        default="piper",
        help="Piper runner: use the persistent active-Python worker when piper-tts is installed; otherwise use piper on PATH. Set this to override the executable.",
    )
    read.add_argument("--pdftotext", default="pdftotext", help="Poppler pdftotext executable")
    read.add_argument("--expand-dates", action="store_true", help="Speak unambiguous ISO dates as words")
    read.add_argument("--expand-citations", action="store_true", help="Speak numeric bracket citations as references")
    read.add_argument("--preview", action="store_true", help="Print the spoken-text preview as JSON without synthesizing")
    controls = sub.add_parser("controls", help="print the engine-specific settings a voice accepts, as JSON")
    controls.add_argument("--engine", choices=("piper", "kokoro"), default="piper")
    controls.add_argument("--voice", required=True, type=_voice_argument)
    controls.add_argument("--data-dir", type=Path, default=Path("models/piper"), help="directory containing the Piper voice files")
    return parser


def _exit_on_sigterm(signum: int, _frame: Any) -> None:
    # Raising here unwinds synthesis normally: the engine worker is closed
    # and an uncommitted run's chunks are removed by its ``finally``.
    raise SystemExit(128 + signum)


def install_sigterm_handler() -> None:
    """Make SIGTERM (the desktop app's cancel) run normal cleanup."""
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _exit_on_sigterm)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    install_sigterm_handler()
    start_parent_watch()
    try:
        if args.command == "controls":
            print(json.dumps(engine_controls(args), ensure_ascii=False))
            return 0
        if args.preview:
            if not args.document.is_file():
                raise SonaraError(f"Document does not exist or is not a file: {args.document}")
            print(json.dumps(preview_document(args), ensure_ascii=False))
            return 0
        manifest_path = read_document(args)
    except (SonaraError, OSError) as exc:
        print(f"sonara: {exc}", file=sys.stderr)
        return 2
    out = manifest_path.parent
    print(f"Synthesized audio in {out}")
    print(f"  manifest: {manifest_path}")
    if (out / "speech.wav").is_file() and not getattr(args, "no_combined_audio", False):
        print(f"  combined audio: {out / 'speech.wav'}")
    print("Open the document in the Sonara desktop app to listen with read-along and saved progress.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
