"""Replaceable local TTS contract and bounded narration-unit synthesis stream."""

from __future__ import annotations

import hashlib
import json
import importlib.metadata
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from audio_processing import (
    AUDIO_FINISH_VERSION,
    AudioIssue,
    analyze_speech,
    finish_wav_trimmed,
    read_mono_pcm16,
    validate_speech,
)
from narration import NarrationPlan, NarrationUnit, VoiceProfile, voice_profile


# SHA-256 of the bundled voices' model and config files, as published by
# rhasspy/piper-voices (also listed in models/piper/README.md). A file with a
# known voice id that does not match is corrupt or has been replaced, and is
# refused. Other, user-installed voices are allowed and are identified in the
# cache key by their own hashes.
PINNED_PIPER_VOICES: dict[str, tuple[str, str]] = {
    "en_US-ryan-medium": (
        "abf4c274862564ed647ba0d2c47f8ee7c9b717d27bdad9219100eb310db4047a",
        "44034c056cb15681b2ad494307c7f3f2e4499d1253c700c711fa0a4607ffe78d",
    ),
    "en_US-lessac-medium": (
        "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
        "efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
    ),
    "en_US-bryce-medium": (
        "dc9caa6c313199ffb5ac698b6e542fa6cba388aeaf2731e25262e33b9810aef1",
        "7ceb1bc4af6d4e41b6d1edbb86c67e91e01eaa71f66db4cd0ae92ac704d415be",
    ),
    "en_US-john-medium": (
        "789c6c875726e627ddee93d51d8727859abe9c091c3d141591f4b83c2072e988",
        "af60f177b6b550f3d7a302720c0fb89e7f94a82b5dca464775ef63b1c69ba09a",
    ),
}

# Voice ids name files under the model directory, so they may not contain
# path separators, dots or anything else that could leave it.
_VOICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def validate_voice_name(voice: str) -> str:
    """Return ``voice`` if it is a plain voice id, otherwise raise ValueError."""
    if not isinstance(voice, str) or not _VOICE_NAME.fullmatch(voice):
        raise ValueError(
            f"Invalid voice name {voice!r}: use letters, digits, '_' and '-' only (for example en_US-ryan-medium)."
        )
    return voice


class TtsError(RuntimeError):
    """A recoverable engine, model, cache, or synthesis failure."""


class SynthesisCancelled(TtsError):
    """The consumer cancelled pending synthesis work."""


@dataclass(frozen=True)
class AudioFormat:
    sample_rate: int
    channels: int
    sample_width_bytes: int


@dataclass(frozen=True)
class EngineCapabilities:
    engine: str
    engine_version: str
    voice: str
    language: str
    model_available: bool
    audio_format: AudioFormat
    minimum_speed: float
    maximum_speed: float
    supported_controls: tuple[str, ...]
    unsupported_controls: tuple[str, ...]
    supports_inflight_cancellation: bool
    device: str
    # Engine-specific settings this voice accepts (11.C); see EngineControl.
    controls: tuple["EngineControl", ...] = ()


@dataclass(frozen=True)
class EngineControl:
    """One engine-specific synthesis setting, as reported to the CLI and the app.

    Controls mean different things per engine, so they are never shared:
    Piper's ``noise_w`` has no Kokoro counterpart, and Kokoro's pauses are
    placed by its own model timings.
    """

    name: str
    label: str
    kind: str  # "number" or "choice"
    default: float | str | None
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    description: str = ""

    def to_dict(self) -> dict:
        return {key: (list(value) if isinstance(value, tuple) else value) for key, value in self.__dict__.items()}


def _check_range(name: str, value: float | None, low: float, high: float) -> None:
    if value is not None and not (isinstance(value, (int, float)) and low <= float(value) <= high):
        raise ValueError(f"{name} must be between {low:g} and {high:g}")


@dataclass(frozen=True)
class PiperSettings:
    """Piper's own synthesis controls; None keeps the voice's configured value.

    ``length_scale`` is the voice's tempo before the reading speed is applied
    (Piper divides by speed); ``noise_scale`` and ``noise_w`` replace the
    less/more variation presets when given. ``speaker`` selects a speaker of
    a multi-speaker voice, by number or by name.
    """

    length_scale: float | None = None
    noise_scale: float | None = None
    noise_w: float | None = None
    speaker: str | None = None

    def __post_init__(self) -> None:
        _check_range("Piper length_scale", self.length_scale, 0.5, 2.0)
        _check_range("Piper noise_scale", self.noise_scale, 0.0, 1.0)
        _check_range("Piper noise_w", self.noise_w, 0.0, 1.0)


KOKORO_JOINS = ("batch", "continuous")


@dataclass(frozen=True)
class KokoroSettings:
    """Kokoro's own controls (kokoro-onnx with a timing-capable model).

    ``sentence_pause_s``/``clause_pause_s`` are the silences kokoro-onnx tops
    up after sentence and clause marks, placed with the model's phoneme
    timings. ``sentence_pauses="punctuation"`` lengthens the pause after "?"
    and "!" in the same ratios as Piper's punctuation style. ``joins`` is how
    text over 510 phonemes is split: ``batch`` synthesizes the pieces
    separately; ``continuous`` uses overlapping windows so intonation carries
    across the join, at about 1.4 times the work. ``grouping`` synthesizes
    short neighbouring narration units of one synthesis group as one request
    and cuts the audio apart at the silences between them (Phase 11.D), so a
    short sentence is not spoken like a separate recording; it is off until a
    listening comparison prefers it.
    """

    sentence_pause_s: float = 0.25
    clause_pause_s: float = 0.1
    sentence_pauses: str = "fixed"
    joins: str = "batch"
    grouping: bool = False

    def __post_init__(self) -> None:
        _check_range("Kokoro sentence pause", self.sentence_pause_s, 0.0, 1.5)
        _check_range("Kokoro clause pause", self.clause_pause_s, 0.0, 1.0)
        if self.sentence_pauses not in ("fixed", "punctuation"):
            raise ValueError("Kokoro sentence pauses must be fixed or punctuation")
        if self.joins not in KOKORO_JOINS:
            raise ValueError("Kokoro joins must be batch or continuous")
        if not isinstance(self.grouping, bool):
            raise ValueError("Kokoro grouping must be true or false")

    def sentence_pause_table(self) -> dict[str, float]:
        base = self.sentence_pause_s
        if self.sentence_pauses == "fixed":
            return {".": base, "?": base, "!": base, "…": base}
        return {".": base, "?": base * 420 / 300, "!": base * 360 / 300, "…": base}


class GroupSynthesisUnavailable(Exception):
    """A group could not be synthesized as one request; synthesize its units one by one."""


@dataclass(frozen=True)
class SynthesisSettings:
    """Settings supported by the common adapter contract."""

    speed: float = 1.0

    def __post_init__(self) -> None:
        if not 0.5 <= self.speed <= 2.0:
            raise ValueError("speed must be between 0.5 and 2.0")


@dataclass(frozen=True)
class SynthesizedChunk:
    """A WAV chunk tied to its original narration passage.

    The path is owned by its SynthesisStream unless it came from the optional
    persistent cache. Consumers must finish reading before closing the stream.
    """

    sequence: int
    unit_id: str
    source_block_id: str
    source_start: int
    source_end: int
    source_text: str
    spoken_text: str
    wav_path: Path
    audio_format: AudioFormat
    duration_seconds: float
    cached: bool = False
    # Word (start, end[, sounds]) from the engine, times in seconds, when
    # it reported them.
    word_times: tuple[tuple[float, ...], ...] | None = None
    # Validation of freshly synthesized audio: how many takes it took, and
    # the non-fatal issues of the take kept. Cached chunks report 1 and none.
    synthesis_attempts: int = 1
    audio_issues: tuple[str, ...] = ()


class SpeechEngine(Protocol):
    """Engine contract: synthesize one narration unit to a WAV file."""

    @property
    def capabilities(self) -> EngineCapabilities: ...

    @property
    def cache_identity(self) -> str: ...

    def synthesize_to_wav(
        self,
        text: str,
        speed: float,
        output_path: Path,
        cancel_event: threading.Event,
        timeout_seconds: float,
    ) -> AudioFormat: ...

    def cancel_active(self) -> None: ...

    def begin_stream(self) -> object: ...

    def end_stream(self, token: object) -> None: ...


_END = object()


class SynthesisStream:
    """Bounded background producer; iteration yields audio before the plan ends."""

    def __init__(
        self,
        engine: SpeechEngine,
        plan: NarrationPlan,
        *,
        settings: SynthesisSettings | None = None,
        prefetch_chunks: int = 2,
        cache_dir: Path | None = None,
        cache_max_bytes: int = 512 * 1024 * 1024,
        synthesis_timeout_seconds: float = 180.0,
        validate_audio: bool = True,
    ) -> None:
        if prefetch_chunks < 1:
            raise ValueError("prefetch_chunks must be at least one")
        if synthesis_timeout_seconds <= 0:
            raise ValueError("synthesis timeout must be positive")
        if cache_max_bytes <= 0:
            raise ValueError("cache size limit must be positive")
        self.engine = engine
        self.plan = plan
        self.settings = settings or SynthesisSettings()
        self.cache_dir = cache_dir
        self.cache_max_bytes = cache_max_bytes
        self.synthesis_timeout_seconds = synthesis_timeout_seconds
        self.validate_audio = validate_audio
        self._queue: queue.Queue[object] = queue.Queue(maxsize=prefetch_chunks)
        self._cancel = threading.Event()
        lease_token = self.engine.begin_stream()
        try:
            self._temporary = tempfile.TemporaryDirectory(prefix="sonara-audio-chunks-")
        except BaseException:
            self.engine.end_stream(lease_token)
            raise
        self._lease_token = lease_token
        # Cache keys hash every unit's text, so compute them once per stream.
        self._cache_paths: dict[str, Path] = {}
        self._protected: set[Path] = set()
        # Pruning lists the whole cache directory, so do it at start, after
        # every tenth of the budget (at least 8 MiB) of new audio, and at the end.
        self._prune_every_bytes = max(8 * 1024 * 1024, cache_max_bytes // 10)
        self._stored_since_prune = 0
        self._failed_groups: set[int] = set()
        try:
            if self.cache_dir is not None:
                self._cache_paths = {unit.id: self._compute_cache_path(unit) for unit in self.plan.units}
                self._protected = {path.resolve() for path in self._cache_paths.values()}
                self._prune_cache()
        except BaseException:
            self._temporary.cleanup()
            self.engine.end_stream(self._lease_token)
            raise
        self._thread = threading.Thread(target=self._produce, name="sonara-tts-producer", daemon=True)
        self._closed = False
        self._finished = False
        try:
            self._thread.start()
        except BaseException:
            self._temporary.cleanup()
            self.engine.end_stream(self._lease_token)
            raise

    def __iter__(self) -> SynthesisStream:
        return self

    def __next__(self) -> SynthesizedChunk:
        if self._closed:
            raise StopIteration
        while True:
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                if not self._thread.is_alive():
                    self.close()
                    raise StopIteration
                continue
            if item is _END:
                self._finished = True
                self.close()
                raise StopIteration
            if isinstance(item, BaseException):
                self.close(cancel=False)
                raise item
            return item  # type: ignore[return-value]

    def cancel(self) -> None:
        """Stop the worker process, interrupting active Piper inference."""
        if self._closed:
            return
        self._cancel.set()
        self.engine.cancel_active()
        self.close(cancel=False)

    def close(self, *, cancel: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        if cancel and not self._finished:
            self._cancel.set()
            self.engine.cancel_active()
        if self._thread is not threading.current_thread():
            self._thread.join()
        self._temporary.cleanup()
        self.engine.end_stream(self._lease_token)

    def __enter__(self) -> SynthesisStream:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close(cancel=not self._finished)

    def _group_texts(self) -> dict[int, list[str]]:
        texts = getattr(self, "_group_text_index", None)
        if texts is None:
            texts = {}
            for member in self.plan.units:
                if member.synthesis_group is not None:
                    texts.setdefault(member.synthesis_group, []).append(member.spoken_text)
            self._group_text_index = texts
        return texts

    def _groups_enabled(self) -> bool:
        return bool(getattr(self.engine, "supports_grouped_synthesis", False))

    def _group_members(self, sequence: int) -> list[int]:
        """Units from ``sequence`` on that share its synthesis group and are not cached."""
        group = self.plan.units[sequence].synthesis_group
        if group is None or not self._groups_enabled() or group in self._failed_groups:
            return [sequence]
        members = []
        for index in range(sequence, len(self.plan.units)):
            unit = self.plan.units[index]
            if unit.synthesis_group != group or (self.cache_dir is not None and self._cache_path(unit).is_file()):
                break
            members.append(index)
        return members or [sequence]

    def _synthesize_group(self, members: list[int]) -> dict[int, tuple[Path, int, tuple[AudioIssue, ...]]]:
        """Synthesize a group in one request; units that fail validation are made again alone."""
        units = [self.plan.units[index] for index in members]
        paths = [Path(self._temporary.name) / f"chunk-{index:06d}.wav" for index in members]
        started = time.monotonic()
        try:
            audio_format = self.engine.synthesize_group_to_wavs(  # type: ignore[attr-defined]
                [unit.spoken_text for unit in units], self.settings.speed, paths, self._cancel,
                self.synthesis_timeout_seconds * len(units),
            )
        except GroupSynthesisUnavailable:
            for path in paths:
                path.unlink(missing_ok=True)
            self._failed_groups.add(units[0].synthesis_group)  # type: ignore[arg-type]
            return {}
        if audio_format != self.engine.capabilities.audio_format:
            raise TtsError("Speech engine returned an unexpected audio format.")
        if time.monotonic() - started > self.synthesis_timeout_seconds * len(units):
            raise TtsError(f"Synthesis of a group of {len(units)} narration units timed out.")
        results: dict[int, tuple[Path, int, tuple[AudioIssue, ...]]] = {}
        for index, unit, path in zip(members, units, paths):
            issues = self._issues(unit, path) if self.validate_audio else ()
            if any(issue.fatal for issue in issues):
                attempts, issues = self._synthesize_validated(unit, path)
                results[index] = (path, attempts + 1, issues)
            else:
                results[index] = (path, 1, issues)
        return results

    def _produce(self) -> None:
        try:
            grouped: dict[int, tuple[Path, int, tuple[AudioIssue, ...]]] = {}
            for sequence, unit in enumerate(self.plan.units):
                if self._cancel.is_set():
                    raise SynthesisCancelled("Synthesis was cancelled.")
                wav_path, cached = self._cache_lookup(unit, sequence)
                attempts, issues = 1, ()
                if wav_path is None and sequence not in grouped:
                    members = self._group_members(sequence)
                    if len(members) > 1:
                        grouped.update(self._synthesize_group(members))
                if wav_path is None and sequence in grouped:
                    wav_path, attempts, issues = grouped.pop(sequence)
                elif wav_path is None:
                    wav_path = Path(self._temporary.name) / f"chunk-{sequence:06d}.wav"
                    attempts, issues = self._synthesize_validated(unit, wav_path)
                if not cached:
                    # Trim edge silence, match level and fade before caching,
                    # so cached and fresh chunks sound the same.
                    try:
                        _, lead = finish_wav_trimmed(wav_path)
                    except (OSError, ValueError, wave.Error) as exc:
                        raise TtsError(f"Could not finish synthesized audio for unit {unit.id}: {exc}") from exc
                    _shift_word_sidecar(wav_path, lead)
                    if self.cache_dir is not None:
                        wav_path = self._cache_store(wav_path, unit)
                audio_format, duration = _inspect_wav(
                    wav_path,
                    expected=self.engine.capabilities.audio_format,
                )
                word_times = read_word_sidecar(wav_path, audio_format.sample_rate)
                chunk = SynthesizedChunk(
                    sequence=sequence,
                    unit_id=unit.id,
                    source_block_id=unit.source_block_id,
                    source_start=unit.source_start,
                    source_end=unit.source_end,
                    source_text=unit.source_text,
                    spoken_text=unit.spoken_text,
                    wav_path=wav_path,
                    audio_format=audio_format,
                    duration_seconds=duration,
                    cached=cached,
                    word_times=word_times,
                    synthesis_attempts=attempts,
                    audio_issues=tuple(issue.code for issue in issues),
                )
                if not self._put(chunk):
                    return
            if self.cache_dir is not None and self._stored_since_prune:
                self._prune_cache()
            self._put(_END)
        except BaseException as exc:
            if not self._cancel.is_set():
                self._put(exc)

    def _synthesize_once(self, unit: NarrationUnit, wav_path: Path) -> None:
        started = time.monotonic()
        generated_format = self.engine.synthesize_to_wav(
            unit.spoken_text,
            self.settings.speed,
            wav_path,
            self._cancel,
            self.synthesis_timeout_seconds,
        )
        if generated_format != self.engine.capabilities.audio_format:
            wav_path.unlink(missing_ok=True)
            raise TtsError("Speech engine returned an unexpected audio format.")
        if self._cancel.is_set():
            raise SynthesisCancelled("Synthesis was cancelled.")
        if time.monotonic() - started > self.synthesis_timeout_seconds:
            raise TtsError(
                f"Synthesis of narration unit {unit.id} exceeded "
                f"{self.synthesis_timeout_seconds:g} seconds."
            )

    def _issues(self, unit: NarrationUnit, wav_path: Path) -> tuple[AudioIssue, ...]:
        try:
            samples, sample_rate = read_mono_pcm16(wav_path)
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            raise TtsError(f"Could not read synthesized audio for unit {unit.id}: {exc}") from exc
        return validate_speech(analyze_speech(samples, sample_rate), unit.spoken_text, self.settings.speed)

    def _synthesize_validated(self, unit: NarrationUnit, wav_path: Path) -> tuple[int, tuple[AudioIssue, ...]]:
        """Synthesize ``unit`` into ``wav_path``; retry once if the audio fails validation.

        Piper samples new noise on every call, so a second take usually
        differs; Kokoro is deterministic and repeats its result. The take
        with fewer fatal, then fewer other, issues is kept. A take that is
        still silent or truncated is an error: playing it would skip text.
        """
        self._synthesize_once(unit, wav_path)
        if not self.validate_audio:
            return 1, ()
        issues = self._issues(unit, wav_path)
        if not issues:
            return 1, ()
        retry_path = wav_path.with_name(f"{wav_path.stem}.retry{wav_path.suffix}")
        try:
            self._synthesize_once(unit, retry_path)
            retry_issues = self._issues(unit, retry_path)

            def rank(found: tuple[AudioIssue, ...]) -> tuple[int, int]:
                return sum(issue.fatal for issue in found), len(found)

            if rank(retry_issues) < rank(issues):
                os.replace(retry_path, wav_path)
                retry_sidecar = word_sidecar(retry_path)
                if retry_sidecar.is_file():
                    os.replace(retry_sidecar, word_sidecar(wav_path))
                else:
                    word_sidecar(wav_path).unlink(missing_ok=True)
                issues = retry_issues
        finally:
            retry_path.unlink(missing_ok=True)
            word_sidecar(retry_path).unlink(missing_ok=True)
        fatal = [issue for issue in issues if issue.fatal]
        if fatal:
            wav_path.unlink(missing_ok=True)
            word_sidecar(wav_path).unlink(missing_ok=True)
            raise TtsError(
                f"Synthesis of narration unit {unit.id} produced unusable audio twice "
                f"({'; '.join(f'{issue.code}: {issue.detail}' for issue in fatal)})."
            )
        return 2, tuple(issues)

    def _put(self, value: object) -> bool:
        while not self._cancel.is_set():
            try:
                self._queue.put(value, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _cache_path(self, unit: NarrationUnit) -> Path:
        path = self._cache_paths.get(unit.id)
        return path if path is not None else self._compute_cache_path(unit)

    def _prune_cache(self) -> None:
        if self.cache_dir is not None:
            prune_audio_cache(self.cache_dir, self.cache_max_bytes, protected=self._protected)
        self._stored_since_prune = 0

    def _compute_cache_path(self, unit: NarrationUnit) -> Path:
        cache_key_data = {
            "document_source_sha256": self.plan.document_source_sha256,
            "plan_schema": self.plan.schema_version,
            "ruleset": self.plan.ruleset_version,
            "audio_finish": AUDIO_FINISH_VERSION,
            "engine": self.engine.cache_identity,
            "voice": self.engine.capabilities.voice,
            "speed": self.settings.speed,
            "unit_id": unit.id,
            "source_text": unit.source_text,
            "spoken_text": unit.spoken_text,
        }
        if unit.synthesis_group is not None and self._groups_enabled():
            # Grouped audio depends on the neighbouring units' text too.
            cache_key_data["group"] = self._group_texts()[unit.synthesis_group]
        digest = hashlib.sha256(
            json.dumps(cache_key_data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return self.cache_dir / f"{digest}.wav"  # type: ignore[operator]

    def _cache_lookup(self, unit: NarrationUnit, sequence: int) -> tuple[Path | None, bool]:
        if self.cache_dir is None:
            return None, False
        path = self._cache_path(unit)
        if not path.is_file():
            return None, False
        try:
            _inspect_wav(path, expected=self.engine.capabilities.audio_format)
        except (OSError, wave.Error, TtsError):
            path.unlink(missing_ok=True)
            word_sidecar(path).unlink(missing_ok=True)
            return None, False
        os.utime(path, None)
        return path, True

    def _cache_store(self, source: Path, unit: NarrationUnit) -> Path:
        destination = self._cache_path(unit)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_file():
            try:
                _inspect_wav(destination, expected=self.engine.capabilities.audio_format)
                return destination
            except (OSError, wave.Error, TtsError):
                destination.unlink(missing_ok=True)
        temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        sidecar = word_sidecar(source)
        try:
            # The word times first, so a cached WAV never has someone else's.
            if sidecar.is_file():
                shutil.copyfile(sidecar, temporary)
                os.replace(temporary, word_sidecar(destination))
            else:
                word_sidecar(destination).unlink(missing_ok=True)
            shutil.copyfile(source, temporary)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        self._stored_since_prune += destination.stat().st_size
        if self._stored_since_prune >= self._prune_every_bytes:
            self._prune_cache()
        return destination


def word_sidecar(wav_path: Path) -> Path:
    """Where an engine records a WAV's word boundaries: ``<name>.words.json``."""
    return wav_path.with_name(wav_path.stem + ".words.json")


def write_word_sidecar(wav_path: Path, word_samples: object) -> None:
    """Record word (start, end[, sounds]) samples for ``wav_path``; drop malformed input."""
    sidecar = word_sidecar(wav_path)
    valid = isinstance(word_samples, list) and word_samples and all(
        isinstance(item, list) and len(item) in (2, 3) and all(type(v) is int and v >= 0 for v in item)
        for item in word_samples
    )
    if not valid:
        sidecar.unlink(missing_ok=True)
        return
    sidecar.write_text(json.dumps({"word_samples": word_samples}), encoding="utf-8")


def _shift_word_sidecar(wav_path: Path, lead_samples: int) -> None:
    """Move word boundaries back by the leading samples finishing trimmed."""
    sidecar = word_sidecar(wav_path)
    if lead_samples <= 0 or not sidecar.is_file():
        return
    try:
        pairs = json.loads(sidecar.read_text(encoding="utf-8"))["word_samples"]
        shifted = [[max(0, item[0] - lead_samples), max(0, item[1] - lead_samples), *item[2:]] for item in pairs]
    except (OSError, ValueError, KeyError, TypeError):
        sidecar.unlink(missing_ok=True)
        return
    write_word_sidecar(wav_path, shifted)


def read_word_sidecar(wav_path: Path, sample_rate: int) -> tuple[tuple[float, ...], ...] | None:
    """Word (start, end[, sounds]) recorded for ``wav_path``, times in seconds."""
    try:
        items = json.loads(word_sidecar(wav_path).read_text(encoding="utf-8"))["word_samples"]
        return tuple((item[0] / sample_rate, item[1] / sample_rate, *item[2:]) for item in items)
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def _inspect_wav(path: Path, expected: AudioFormat | None = None) -> tuple[AudioFormat, float]:
    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getcomptype() != "NONE":
                raise TtsError(f"Generated audio is not uncompressed PCM: {path.name}")
            audio_format = AudioFormat(audio.getframerate(), audio.getnchannels(), audio.getsampwidth())
            frames = audio.getnframes()
            if min(audio_format.sample_rate, audio_format.channels, audio_format.sample_width_bytes, frames) <= 0:
                raise TtsError(f"Generated audio is empty or has invalid format: {path.name}")
            if expected is not None and audio_format != expected:
                raise TtsError(f"Cached audio format does not match the active engine: {path.name}")
            duration = frames / audio_format.sample_rate
            return audio_format, duration
    except (OSError, EOFError, wave.Error) as exc:
        raise TtsError(f"Could not read generated WAV {path.name}: {exc}") from exc


def prune_audio_cache(
    cache_dir: Path,
    max_bytes: int,
    *,
    protected: set[Path] | None = None,
) -> tuple[int, int]:
    """Remove least-recently-used Sonara hash WAVs, preserving active entries.

    The directory must be dedicated to Sonara's content-addressed WAV cache.
    Active-plan entries are protected; one active document may temporarily use
    more than the budget when its own required chunks exceed the configured cap.
    """
    if max_bytes <= 0:
        raise ValueError("cache size limit must be positive")
    root = cache_dir.expanduser().resolve()
    if not root.exists():
        return 0, 0
    protected_paths = {path.expanduser().resolve() for path in (protected or set())}
    entries: list[tuple[float, Path, int]] = []
    for path in root.glob("*.wav"):
        if not re.fullmatch(r"[0-9a-f]{64}\.wav", path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, path, stat.st_size))
    total = sum(size for _, _, size in entries)
    removed = 0
    for _, path, size in sorted(entries):
        if total <= max_bytes:
            break
        if path.resolve() in protected_paths:
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        word_sidecar(path).unlink(missing_ok=True)
        total -= size
        removed += 1
    return removed, total


class PiperEngine:
    """Persistent Piper Python-API adapter using a cancellable local worker."""

    def __init__(
        self,
        model_path: Path,
        config_path: Path | None = None,
        *,
        load_timeout_seconds: float = 180.0,
        variation: str = "voice_default",
        profile: VoiceProfile | None = None,
        sentence_pauses: str = "fixed",
        settings: PiperSettings | None = None,
    ) -> None:
        if variation not in {"voice_default", "less", "more"}:
            raise ValueError("variation must be voice_default, less, or more")
        self.variation = variation
        self.settings = settings or PiperSettings()
        self.sentence_pauses = sentence_pauses
        self.model_path = model_path.expanduser().resolve()
        # "en_US-ryan-medium.onnx" -> the measured profile for that voice.
        self.profile = profile or voice_profile(self.model_path.name.removesuffix(".onnx"))
        preset = self.profile.noise_scales(variation)
        # Explicit settings replace the preset value by value.
        self.noise_scale = self.settings.noise_scale if self.settings.noise_scale is not None else (preset[0] if preset else None)
        self.noise_w = self.settings.noise_w if self.settings.noise_w is not None else (preset[1] if preset else None)
        # Validates the style; None means one fixed pause after every sentence.
        self.sentence_pause_table = self.profile.sentence_pauses(sentence_pauses)
        self.config_path = (config_path or self.model_path.with_suffix(self.model_path.suffix + ".json")).expanduser().resolve()
        if not self.model_path.is_file() or self.model_path.stat().st_size == 0:
            raise TtsError(f"Piper model is missing or empty: {self.model_path}")
        if not self.config_path.is_file() or self.config_path.stat().st_size == 0:
            raise TtsError(f"Piper model configuration is missing or empty: {self.config_path}")
        if load_timeout_seconds <= 0:
            raise ValueError("model load timeout must be positive")
        try:
            self._model_metadata = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TtsError(f"Could not read Piper model configuration: {exc}") from exc
        self.speaker_id = resolve_piper_speaker(self._model_metadata, self.settings.speaker)
        sample_rate = self._model_metadata.get("audio", {}).get("sample_rate")
        if not isinstance(sample_rate, int) or sample_rate <= 0:
            raise TtsError("Piper configuration has no valid audio.sample_rate")
        try:
            runtime_version = importlib.metadata.version("piper-tts")
        except importlib.metadata.PackageNotFoundError as exc:
            raise TtsError("piper-tts is not installed in the active Python environment") from exc
        language = self._model_metadata.get("language", {}).get("code", "unknown")
        self.capabilities = EngineCapabilities(
            engine="Piper",
            engine_version=runtime_version,
            voice=self.model_path.stem,
            language=language,
            model_available=True,
            audio_format=AudioFormat(sample_rate, 1, 2),
            minimum_speed=0.5,
            maximum_speed=2.0,
            supported_controls=("speed", "variation", "sentence pauses", "length scale", "noise scale", "noise width", "speaker"),
            unsupported_controls=("emotion", "phrase emphasis", "speaker diarization", "GPU selection"),
            supports_inflight_cancellation=True,
            device="CPU",
            controls=piper_controls(self._model_metadata),
        )
        self.load_timeout_seconds = load_timeout_seconds
        model_sha256 = _sha256_file(self.model_path)
        config_sha256 = _sha256_file(self.config_path)
        _verify_pinned_voice(self.model_path, model_sha256, config_sha256)
        self.cache_identity = ":".join((
            "piper",
            runtime_version,
            model_sha256,
            config_sha256,
            f"variation={self.variation}",
            f"noise={(self.noise_scale, self.noise_w) if (self.noise_scale, self.noise_w) != (None, None) else None}",
            f"sentence_pause_ms={self.profile.sentence_pause_ms}",
            *((f"length_scale={self.settings.length_scale}",) if self.settings.length_scale is not None else ()),
            *((f"speaker={self.speaker_id}",) if self.speaker_id is not None else ()),
            # Only non-default styles extend the key, so caches made with the
            # fixed pause stay valid.
            *((f"sentence_pauses={json.dumps(self.sentence_pause_table, sort_keys=True)}",)
              if self.sentence_pause_table is not None else ()),
        ))
        self._worker: _PiperWorkerClient | None = None
        self._worker_lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._active_token: object | None = None
        self._next_token = 0
        self.model_load_count = 0

    def begin_stream(self) -> object:
        if not self._stream_lock.acquire(blocking=False):
            raise TtsError("This Piper engine already has an active synthesis stream.")
        self._next_token += 1
        self._active_token = self._next_token
        return self._active_token

    def end_stream(self, token: object) -> None:
        if self._active_token == token:
            self._active_token = None
            self._stream_lock.release()

    def synthesize_to_wav(
        self,
        text: str,
        speed: float,
        output_path: Path,
        cancel_event: threading.Event,
        timeout_seconds: float,
    ) -> AudioFormat:
        if cancel_event.is_set():
            raise SynthesisCancelled("Synthesis was cancelled before the next narration unit.")
        if not text.strip():
            raise TtsError("Cannot synthesize an empty narration unit.")
        if not self.capabilities.minimum_speed <= speed <= self.capabilities.maximum_speed:
            raise TtsError(
                f"Piper speed must be between {self.capabilities.minimum_speed:g} and "
                f"{self.capabilities.maximum_speed:g}."
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        client = self._get_worker(cancel_event)
        request_id = uuid.uuid4().hex
        response = client.synthesize(
            request_id,
            text,
            speed,
            self.variation,
            output_path,
            timeout=timeout_seconds,
            cancel_event=cancel_event,
            noise_scale=self.noise_scale,
            noise_w=self.noise_w,
            sentence_pause_ms=self.profile.sentence_pause_ms,
            sentence_pauses_ms=self.sentence_pause_table,
            length_scale=self.settings.length_scale,
            speaker_id=self.speaker_id,
        )
        write_word_sidecar(output_path, response.get("word_samples"))
        audio_format = AudioFormat(
            response.get("sample_rate", 0),
            response.get("channels", 0),
            response.get("sample_width_bytes", 0),
        )
        if audio_format != self.capabilities.audio_format:
            output_path.unlink(missing_ok=True)
            self.cancel_active()
            raise TtsError("Piper returned audio with a format different from its model configuration.")
        if not output_path.is_file() or output_path.stat().st_size <= 44:
            raise TtsError("Piper reported success but did not create a non-empty audio chunk.")
        return audio_format

    def cancel_active(self) -> None:
        with self._worker_lock:
            worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()

    def close(self) -> None:
        self.cancel_active()

    def _get_worker(self, cancel_event: threading.Event) -> _PiperWorkerClient:
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive:
                worker = self._worker
                created = False
            else:
                if cancel_event.is_set():
                    raise SynthesisCancelled("Synthesis was cancelled before Piper startup.")
                worker = _PiperWorkerClient(self.model_path, self.config_path)
                self._worker = worker
                created = True
        try:
            worker.wait_ready(self.load_timeout_seconds, cancel_event)
            if created:
                self.model_load_count += 1
        except BaseException:
            if created:
                with self._worker_lock:
                    if self._worker is worker:
                        self._worker = None
                worker.stop()
            raise
        return worker


# Kokoro voice IDs start with a language letter: af_sarah is American English.
# Value: (espeak-ng language for kokoro-onnx's phonemizer, Sonara narration
# language). Japanese ("j") is left out: kokoro-onnx phonemizes it with
# espeak-ng, which reads kanji as "Chinese letter"; Kokoro's Japanese needs
# the misaki G2P, which Sonara does not ship. Mandarin works but is marked
# experimental in the desktop voice list.
KOKORO_LANGUAGES: dict[str, tuple[str, str]] = {
    "a": ("en-us", "en_US"),
    "b": ("en-gb", "en_GB"),
    "e": ("es", "es_ES"),
    "f": ("fr-fr", "fr_FR"),
    "h": ("hi", "hi_IN"),
    "i": ("it", "it_IT"),
    "p": ("pt-br", "pt_BR"),
    "z": ("cmn", "zh_CN"),
}
_KOKORO_VOICE = re.compile(r"([a-z])[fm]_[a-z]+")


def kokoro_language(voice: str) -> tuple[str, str]:
    """(phonemizer language, narration language) for a Kokoro voice ID."""
    match = _KOKORO_VOICE.fullmatch(voice)
    if not match:
        raise TtsError(f"Invalid Kokoro voice {voice!r}.")
    if match.group(1) == "j":
        raise TtsError("Japanese Kokoro voices need the misaki G2P, which Sonara does not include.")
    try:
        return KOKORO_LANGUAGES[match.group(1)]
    except KeyError:
        raise TtsError(f"Kokoro voice {voice!r} has no supported language.") from None


class _CancellableSession:
    """An ONNX Runtime session whose running inference can be stopped.

    kokoro-onnx calls ``session.run`` without run options, so a Kokoro
    passage could only be cancelled after it finished, which on two slow
    cores takes about as long as the speech. Every run here uses the current
    ``RunOptions``; ``terminate()`` sets their terminate flag, which ONNX
    Runtime checks between graph nodes, and ``rearm()`` gives the next
    synthesis fresh options. Everything else is the wrapped session's.
    """

    def __init__(self, session) -> None:
        import onnxruntime

        self._session = session
        self._run_options_type = onnxruntime.RunOptions
        self._options = onnxruntime.RunOptions()

    def __getattr__(self, name):
        return getattr(self._session, name)

    def run(self, output_names, input_feed, run_options=None):
        return self._session.run(output_names, input_feed, run_options or self._options)

    def rearm(self) -> None:
        self._options = self._run_options_type()

    def terminate(self) -> None:
        self._options.terminate = True


def _load_kokoro(kokoro_class, model_path: Path, voices_path: Path):
    """Load Kokoro with ONNX Runtime's memory pattern off, on a cancellable session.

    Returns ``(kokoro, session)``; ``session`` is a ``_CancellableSession``,
    or None for a kokoro-onnx without ``from_session``.

    The memory pattern keeps an allocation plan for every input shape, and
    every passage has a different length, so Kokoro grew from 920 to 1,170 MiB
    over 300 passages and kept growing (1.6 GiB after an hour of speech).
    Without it the process stays at 820 MiB at the same speed. Turning off
    the CPU arena, which helped Piper, made Kokoro use 1.4 GiB, so it is left
    on (docs/BENCHMARKS.md, "Speech worker memory"). Providers are the ones
    kokoro-onnx would choose. A kokoro-onnx without ``from_session`` falls back
    to its own loader.
    """
    from_session = getattr(kokoro_class, "from_session", None)
    if from_session is None:
        return kokoro_class(str(model_path), str(voices_path)), None
    import onnxruntime
    try:
        from kokoro_onnx.session import resolve_providers
        providers = resolve_providers()
    except ImportError:
        providers = ["CPUExecutionProvider"]
    options = onnxruntime.SessionOptions()
    options.enable_mem_pattern = False
    session = _CancellableSession(
        onnxruntime.InferenceSession(str(model_path), sess_options=options, providers=providers)
    )
    return from_session(session, str(voices_path)), session


class KokoroEngine:
    """Optional local Kokoro ONNX adapter. Requires kokoro-onnx and local model files."""

    def __init__(self, model_dir: Path, voice: str = "af_sarah", settings: KokoroSettings | None = None) -> None:
        self.settings = settings or KokoroSettings()
        self.lang, self.narration_language = kokoro_language(voice)
        self.model_dir = model_dir.expanduser().resolve()
        self.model_path = self.model_dir / "kokoro-v1.0.onnx"
        self.voices_path = self.model_dir / "voices-v1.0.bin"
        if not self.model_path.is_file() or not self.voices_path.is_file():
            raise TtsError(
                f"Kokoro files are not installed. Download Kokoro in Settings → Speech models, "
                f"or place {self.model_path.name} and {self.voices_path.name} in {self.model_dir}."
            )
        try:
            import importlib.metadata
            from kokoro_onnx import Kokoro
            self._runtime_version = importlib.metadata.version("kokoro-onnx")
            self._kokoro, self._session = _load_kokoro(Kokoro, self.model_path, self.voices_path)
        except Exception as exc:
            raise TtsError(
                "Kokoro runtime is unavailable. Install kokoro-onnx in Sonara's Python environment (Python 3.10–3.13). "
                f"Details: {exc}"
            ) from exc
        self.voice = voice
        # kokoro-onnx reports phoneme timings only for models that export
        # durations; the v1.0 model does. Without them, pauses fall back to
        # batch joins and groups are synthesized unit by unit.
        self.has_timings = bool(getattr(self._kokoro, "has_timings", False))
        if self.settings.joins == "continuous" and not self.has_timings:
            raise TtsError("Kokoro continuous joins need a model that reports phoneme timings.")
        self.supports_grouped_synthesis = self.has_timings and self.settings.grouping
        self.capabilities = EngineCapabilities(
            engine="Kokoro", engine_version=self._runtime_version, voice=voice,
            language=self.lang, model_available=True, audio_format=AudioFormat(24000, 1, 2),
            minimum_speed=0.5, maximum_speed=2.0,
            supported_controls=("speed", "voice", "sentence pause", "clause pause", "sentence pauses", "joins", "grouping"),
            unsupported_controls=("Piper variation", "speaker diarization", "GPU selection"),
            supports_inflight_cancellation=self._session is not None, device="CPU",
            controls=kokoro_controls(),
        )
        self.cache_identity = ":".join((
            "kokoro", self._runtime_version, _sha256_file(self.model_path), _sha256_file(self.voices_path), voice,
            # Only non-default settings extend the key, so existing caches stay valid.
            *((f"settings={json.dumps(self.settings.__dict__, sort_keys=True)}",) if self.settings != KokoroSettings() else ()),
        ))
        self._active = threading.Event()
        self._stream_lock = threading.Lock()

    def begin_stream(self) -> object:
        if not self._stream_lock.acquire(blocking=False):
            raise TtsError("This Kokoro engine already has an active synthesis stream.")
        return object()

    def end_stream(self, token: object) -> None:
        self._stream_lock.release()

    def cancel_active(self) -> None:
        """Stop the inference in progress; the caller's cancel event says why."""
        self._active.set()
        if self._session is not None:
            self._session.terminate()

    def _start_request(self, cancel_event: threading.Event) -> None:
        # Fresh run options first, so a cancel that arrives from here on stops
        # this request rather than being lost with the previous one's options.
        if self._session is not None:
            self._session.rearm()
        if cancel_event.is_set():
            raise SynthesisCancelled("Synthesis was cancelled before the next narration unit.")

    def close(self) -> None:
        """Release the adapter; Kokoro owns no persistent subprocess."""
        return None

    def synthesize_to_wav(self, text: str, speed: float, output_path: Path, cancel_event: threading.Event, timeout_seconds: float) -> AudioFormat:
        self._start_request(cancel_event)
        if not self.capabilities.minimum_speed <= speed <= self.capabilities.maximum_speed:
            raise TtsError("Kokoro speed must be between 0.5 and 2.0.")
        try:
            import numpy as np
            audio, sample_rate, _ = self._create(text, speed)
            self._write(output_path, audio, sample_rate)
            actual = AudioFormat(int(sample_rate), 1, 2)
            if actual != self.capabilities.audio_format:
                self.capabilities = EngineCapabilities(**{**self.capabilities.__dict__, "audio_format": actual})
            if cancel_event.is_set():
                output_path.unlink(missing_ok=True)
                raise SynthesisCancelled("Synthesis was cancelled.")
            return actual
        except SynthesisCancelled:
            raise
        except Exception as exc:
            if cancel_event.is_set():
                # ONNX Runtime stopped the run because of cancel_active().
                output_path.unlink(missing_ok=True)
                raise SynthesisCancelled("Synthesis was cancelled.") from exc
            if "Nothing to synthesize" in str(exc) and "produced no phonemes" in str(exc):
                # Keep source/audio chunk indices aligned for PDF artifacts such
                # as table separators that contain no speakable phonemes.
                output_path.parent.mkdir(parents=True, exist_ok=True)
                audio_format = self.capabilities.audio_format
                silence_frames = max(1, int(audio_format.sample_rate * 0.1))
                with wave.open(str(output_path), "wb") as wav:
                    wav.setnchannels(audio_format.channels)
                    wav.setsampwidth(audio_format.sample_width_bytes)
                    wav.setframerate(audio_format.sample_rate)
                    wav.writeframes(b"\x00" * silence_frames * audio_format.channels * audio_format.sample_width_bytes)
                return audio_format
            output_path.unlink(missing_ok=True)
            raise TtsError(f"Kokoro synthesis failed: {exc}") from exc

    def _create(self, text: str, speed: float, *, is_phonemes: bool = False):
        """Synthesize with the configured pauses; returns float samples, rate and timings."""
        import numpy as np

        if not self.has_timings:
            samples, sample_rate = self._kokoro.create(
                text, voice=self.voice, speed=speed, lang=self.lang, is_phonemes=is_phonemes,
                sentence_pause=self.settings.sentence_pause_s, clause_pause=self.settings.clause_pause_s,
            )
            return np.asarray(samples, dtype=np.float32).reshape(-1), int(sample_rate), []
        punctuation = self.settings.sentence_pauses == "punctuation"
        samples, sample_rate, timings = self._kokoro.create_timed(
            text, voice=self.voice, speed=speed, lang=self.lang, is_phonemes=is_phonemes,
            # With the punctuation style the sentence pauses are placed below.
            sentence_pause=0.0 if punctuation else self.settings.sentence_pause_s,
            clause_pause=self.settings.clause_pause_s,
            continuous=self.settings.joins == "continuous",
        )
        audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        timings = list(timings)
        if punctuation:
            audio, timings = top_up_mark_pauses(audio, timings, int(sample_rate), self.settings.sentence_pause_table())
        return audio, int(sample_rate), timings

    @staticmethod
    def _write(output_path: Path, audio, sample_rate: int) -> None:
        import numpy as np

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(int(sample_rate))
            wav.writeframes((np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes())

    def synthesize_group_to_wavs(
        self,
        texts: list[str],
        speed: float,
        output_paths: list[Path],
        cancel_event: threading.Event,
        timeout_seconds: float,
    ) -> AudioFormat:
        """Synthesize related units in one request and cut the audio back into units (11.D).

        Kokoro sees the whole group, so short dialogue lines and list items
        are spoken as one stretch of text rather than as separate recordings;
        the voice style it picks also depends on the length of the input.
        Each unit is phonemized on its own and the phonemes are joined, so
        the model's phoneme timings show where each unit ends; the cut is
        made in the silence between units (``_group_cut_samples``). Raises
        GroupSynthesisUnavailable when that cannot be done.
        """
        if not self.supports_grouped_synthesis or len(texts) != len(output_paths) or len(texts) < 2:
            raise GroupSynthesisUnavailable("Kokoro grouped synthesis needs phoneme timings and at least two units.")
        self._start_request(cancel_event)
        tokenizer = self._kokoro.tokenizer
        phonemes = [" ".join(tokenizer.phonemize(text, self.lang).split()) for text in texts]
        counts = [sum(1 for character in tokenizer.known(item) if not character.isspace()) for item in phonemes]
        if not all(counts):
            raise GroupSynthesisUnavailable("A unit of the group has no phonemes.")
        try:
            audio, sample_rate, timings = self._create(" ".join(phonemes), speed, is_phonemes=True)
        except Exception as exc:
            if cancel_event.is_set():
                raise SynthesisCancelled("Synthesis was cancelled.") from exc
            raise GroupSynthesisUnavailable(f"Kokoro could not synthesize the group: {exc}") from exc
        if cancel_event.is_set():
            raise SynthesisCancelled("Synthesis was cancelled.")
        cuts = _group_cut_samples(timings, counts, audio, sample_rate)
        if cuts is None:
            raise GroupSynthesisUnavailable("Kokoro's timings did not line up with the group's units.")
        bounds = [0, *cuts, len(audio)]
        for index, path in enumerate(output_paths):
            self._write(path, audio[bounds[index]:bounds[index + 1]], sample_rate)
        return AudioFormat(int(sample_rate), 1, 2)


_MARK_PAUSE_QUIET_DB = -40.0
_MARK_PAUSE_FRAME_S = 0.01
_MARK_PAUSE_REACH_S = 0.15


def top_up_mark_pauses(audio, timings: list, sample_rate: int, wanted: dict[str, float]):
    """Lengthen the silence after each sentence mark to ``wanted[mark]`` seconds.

    ``timings`` are kokoro-onnx phoneme timings (phoneme, start, end in
    seconds). The silence a mark causes lies around the end of its timing;
    the quiet run (frames 40 dB below the loudest) touching that point is
    measured and padded in its middle, where the signal is already silent,
    and later timings move along. Returns the new audio and timings.
    """
    import numpy as np
    from dataclasses import replace

    frame = max(1, round(sample_rate * _MARK_PAUSE_FRAME_S))
    usable = len(audio) // frame * frame
    if usable == 0 or not timings:
        return audio, timings
    loudness = np.sqrt((audio[:usable].reshape(-1, frame).astype(np.float64) ** 2).mean(axis=1))
    quiet = loudness <= float(loudness.max()) * 10 ** (_MARK_PAUSE_QUIET_DB / 20)
    reach = round(_MARK_PAUSE_REACH_S / _MARK_PAUSE_FRAME_S)
    insertions: list[tuple[int, int]] = []  # (sample, length), in original samples
    for timing in timings:
        if timing.phoneme not in wanted:
            continue
        at = min(len(quiet) - 1, int(timing.end * sample_rate) // frame)
        inside = next((i for i in sorted(range(at - reach, at + reach + 1), key=lambda i: abs(i - at))
                       if 0 <= i < len(quiet) and quiet[i]), None)
        if inside is None:
            start = length = 0
            middle = int(timing.end * sample_rate)
        else:
            start = end = inside
            while start > 0 and quiet[start - 1]:
                start -= 1
            while end + 1 < len(quiet) and quiet[end + 1]:
                end += 1
            length = end - start + 1
            middle = (start + length // 2) * frame
        missing = round(wanted[timing.phoneme] * sample_rate) - length * frame
        if missing > 0 and not any(abs(middle - sample) < frame for sample, _ in insertions):
            insertions.append((middle, missing))
    if not insertions:
        return audio, timings
    insertions.sort()
    pieces, cursor = [], 0
    for sample, length in insertions:
        pieces += [audio[cursor:sample], np.zeros(length, dtype=audio.dtype)]
        cursor = sample
    pieces.append(audio[cursor:])

    def shifted(seconds: float) -> float:
        sample = seconds * sample_rate
        return seconds + sum(length for at, length in insertions if at <= sample) / sample_rate

    moved = [replace(timing, start=shifted(timing.start), end=shifted(timing.end)) for timing in timings]
    return np.concatenate(pieces), moved


_GROUP_CUT_QUIET_DB = -40.0
_GROUP_CUT_MIN_GAP_S = 0.03
_GROUP_CUT_PUNCTUATION = frozenset(".,;:!?…—\"“”'()")


def _group_cut_samples(timings: list, counts: list[int], audio, sample_rate: int) -> list[int] | None:
    """Sample offsets between grouped units: the middle of the silence between them.

    ``counts`` is how many non-space phonemes each unit has; spaces are
    skipped because kokoro-onnx may drop one where it splits long input.
    The timings only locate the boundary: measured on the v1.0 model, the
    audio runs up to about 70 ms ahead of them, so the cut is placed in the
    longest quiet run (40 dB under the loudest frame) between the last
    sounded phoneme of one unit and the first phoneme of the next. Returns
    None if the timings do not match the units or there is no such silence.
    """
    import numpy as np

    spoken = [timing for timing in timings if not timing.phoneme.isspace()]
    if len(spoken) != sum(counts):
        return None
    frame = max(1, sample_rate // 100)
    usable = len(audio) // frame * frame
    if usable == 0:
        return None
    loudness = np.sqrt((np.asarray(audio[:usable], dtype=np.float64).reshape(-1, frame) ** 2).mean(axis=1))
    quiet = loudness <= float(loudness.max()) * 10 ** (_GROUP_CUT_QUIET_DB / 20)
    cuts: list[int] = []
    index = 0
    for count in counts[:-1]:
        index += count
        last = index - 1
        while last > index - count and spoken[last].phoneme in _GROUP_CUT_PUNCTUATION:
            last -= 1
        window_start = int(spoken[last].start * sample_rate) // frame
        window_end = min(len(quiet), int(spoken[index].start * sample_rate) // frame + 3)
        best: tuple[int, int] | None = None  # (length, start frame)
        run_start = None
        for position in range(window_start, window_end + 1):
            if position < window_end and quiet[position]:
                run_start = position if run_start is None else run_start
            elif run_start is not None:
                if best is None or position - run_start > best[0]:
                    best = (position - run_start, run_start)
                run_start = None
        if best is None or best[0] * frame < _GROUP_CUT_MIN_GAP_S * sample_rate:
            return None
        cut = (best[1] + best[0] // 2) * frame
        if cuts and cut <= cuts[-1]:
            return None
        cuts.append(cut)
    return cuts


def kokoro_controls() -> tuple[EngineControl, ...]:
    defaults = KokoroSettings()
    return (
        EngineControl("sentence_pause", "Pause after a sentence", "number", defaults.sentence_pause_s, 0.0, 1.5,
                      description="Seconds of silence after a sentence inside a passage, placed with Kokoro's timings."),
        EngineControl("clause_pause", "Pause after a comma", "number", defaults.clause_pause_s, 0.0, 1.0,
                      description="Seconds of silence after a comma, semicolon or colon."),
        EngineControl("sentence_pauses", "Sentence pause style", "choice", defaults.sentence_pauses, choices=("fixed", "punctuation"),
                      description="punctuation: longer after a question or an exclamation (experimental)."),
        EngineControl("joins", "Long passages", "choice", defaults.joins, choices=KOKORO_JOINS,
                      description="continuous carries intonation across Kokoro's 510-phoneme pieces, at about 1.4x the work."),
        EngineControl("grouping", "Short passages", "choice", "off", choices=("off", "on"),
                      description="on: speak short neighbouring passages in one request, so they sound connected (experimental)."),
    )


def piper_controls(voice_config: dict) -> tuple[EngineControl, ...]:
    """Piper controls for one voice; defaults come from its configuration."""
    inference = voice_config.get("inference", {}) if isinstance(voice_config, dict) else {}
    controls = [
        EngineControl("length_scale", "Tempo (length scale)", "number", inference.get("length_scale", 1.0), 0.5, 2.0,
                      description="Phoneme length before the reading speed is applied; higher is slower."),
        EngineControl("noise_scale", "Voice variation (noise scale)", "number", inference.get("noise_scale", 0.667), 0.0, 1.0,
                      description="How much the waveform varies. More is not more natural: it can sound less consistent."),
        EngineControl("noise_w", "Rhythm variation (noise width)", "number", inference.get("noise_w", 0.8), 0.0, 1.0,
                      description="How much phoneme timing varies from take to take."),
        EngineControl("sentence_pauses", "Sentence pause style", "choice", "fixed", choices=("fixed", "punctuation"),
                      description="punctuation: longer after a question or an exclamation (experimental)."),
    ]
    speakers = voice_config.get("speaker_id_map") or {}
    if int(voice_config.get("num_speakers", 1) or 1) > 1:
        controls.append(EngineControl("speaker", "Speaker", "choice", next(iter(speakers), "0"),
                                      choices=tuple(speakers) or tuple(str(i) for i in range(int(voice_config["num_speakers"]))),
                                      description="This voice was trained on several speakers."))
    return tuple(controls)


def resolve_piper_speaker(voice_config: dict, speaker: str | None) -> int | None:
    """The speaker id for a speaker name or number, or None for a single-speaker voice."""
    if speaker is None or speaker == "":
        return None
    count = int(voice_config.get("num_speakers", 1) or 1)
    if count <= 1:
        raise TtsError("This Piper voice has a single speaker; remove the speaker setting.")
    speakers = voice_config.get("speaker_id_map") or {}
    if speaker in speakers:
        return int(speakers[speaker])
    if speaker.isdigit() and int(speaker) < count:
        return int(speaker)
    raise TtsError(f"Piper speaker {speaker!r} is not one of this voice's {count} speakers.")


class _PiperWorkerClient:
    def __init__(self, model_path: Path, config_path: Path) -> None:
        worker_script = Path(__file__).with_name("piper_worker.py")
        try:
            self.process = subprocess.Popen(
                [sys.executable, str(worker_script), str(model_path), str(config_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            raise TtsError(f"Could not start the local Piper worker: {exc}") from exc
        self._messages: queue.Queue[dict | None] = queue.Queue(maxsize=8)
        self._stop_lock = threading.Lock()
        self._ready = False
        self._reader = threading.Thread(target=self._read_stdout, name="sonara-piper-protocol", daemon=True)
        self._reader.start()

    def wait_ready(self, load_timeout_seconds: float, cancel_event: threading.Event) -> None:
        if self._ready:
            return
        ready = self._next_message(load_timeout_seconds, cancel_event)
        if ready.get("type") != "ready":
            self.stop()
            raise TtsError(ready.get("error", "Piper worker failed to load the voice."))
        self._ready = True

    @property
    def is_alive(self) -> bool:
        return self.process.poll() is None

    def synthesize(
        self,
        request_id: str,
        text: str,
        speed: float,
        variation: str,
        output_path: Path,
        *,
        timeout: float,
        cancel_event: threading.Event,
        noise_scale: float | None = None,
        noise_w: float | None = None,
        sentence_pause_ms: int | None = None,
        sentence_pauses_ms: dict[str, int] | None = None,
        length_scale: float | None = None,
        speaker_id: int | None = None,
    ) -> dict:
        if not self.is_alive or self.process.stdin is None:
            raise TtsError("Piper worker is not running.")
        request = {
            "id": request_id,
            "text": text,
            "speed": speed,
            "variation": variation,
            "output_path": str(output_path),
            # Word boundaries, for voices exported with phoneme alignments.
            "alignments": True,
        }
        if noise_scale is not None:
            request["noise_scale"] = noise_scale
        if noise_w is not None:
            request["noise_w_scale"] = noise_w
        if length_scale is not None:
            request["length_scale"] = length_scale
        if speaker_id is not None:
            request["speaker_id"] = speaker_id
        if sentence_pause_ms is not None:
            request["sentence_pause_ms"] = sentence_pause_ms
        if sentence_pauses_ms is not None:
            request["sentence_pauses_ms"] = sentence_pauses_ms
        try:
            self.process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise TtsError("Could not send a synthesis request to the Piper worker.") from exc
        response = self._next_message(timeout, cancel_event)
        if response.get("id") != request_id:
            raise TtsError("Piper worker returned a response for the wrong narration unit.")
        if not response.get("ok"):
            output_path.unlink(missing_ok=True)
            raise TtsError(f"Piper synthesis failed: {response.get('error', 'unknown worker error')}")
        return response

    def _next_message(self, timeout: float, cancel_event: threading.Event) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            if cancel_event.is_set():
                raise SynthesisCancelled("Synthesis was cancelled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.stop()
                raise TtsError(f"Piper worker did not respond within {timeout:g} seconds.")
            try:
                message = self._messages.get(timeout=min(0.1, remaining))
            except queue.Empty:
                if not self.is_alive:
                    raise TtsError(f"Piper worker exited with status {self.process.returncode}.")
                continue
            if message is None:
                raise TtsError(f"Piper worker exited with status {self.process.poll()}.")
            return message

    def _read_stdout(self) -> None:
        try:
            assert self.process.stdout is not None
            for line in self.process.stdout:
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    message = {"type": "fatal", "error": "Piper worker returned invalid protocol JSON."}
                self._messages.put(message)
        finally:
            if self.process.stdout is not None:
                self.process.stdout.close()
            try:
                self._messages.put(None, timeout=1)
            except queue.Full:
                pass

    def stop(self) -> None:
        with self._stop_lock:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            if self.process.stdin is not None:
                try:
                    self.process.stdin.close()
                except OSError:
                    pass
            if self._reader is not threading.current_thread():
                self._reader.join(timeout=2)


def _verify_pinned_voice(model_path: Path, model_sha256: str, config_sha256: str) -> None:
    voice = model_path.name.removesuffix(".onnx")
    pinned = PINNED_PIPER_VOICES.get(voice)
    if pinned is None:
        return
    for kind, expected, actual in (("model", pinned[0], model_sha256), ("configuration", pinned[1], config_sha256)):
        if actual != expected:
            raise TtsError(
                f"The {voice} voice {kind} file does not match its published checksum "
                f"(expected {expected[:12]}…, found {actual[:12]}…). It may be corrupt or replaced; "
                "reinstall the voice from rhasspy/piper-voices."
            )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
