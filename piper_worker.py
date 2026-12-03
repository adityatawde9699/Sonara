"""Persistent Piper model worker; newline JSON on stdin/stdout, audio stays in WAV files."""

from __future__ import annotations

import json
import math
import sys
import wave
from pathlib import Path

from audio_processing import apply_fades, float_to_pcm16, pcm16_to_float, trim_bounds
from word_timing import piper_word_samples


PIPER_SENTENCE_PAUSE_MS = 200
MAX_SENTENCE_PAUSE_MS = 2000
_SENTENCE_ENDS = (".", "?", "!")


def _load_voice(model_path: Path, config_path: Path | None):
    """Load a Piper voice with ONNX Runtime's memory pattern turned off.

    Piper's own loader uses the default session options. The memory pattern
    plans and keeps an allocation for each input shape it sees, and every
    passage has a different length, so the worker grew from 630 to 850 MiB
    over 300 passages and kept growing. Without it the worker stays at about
    590 MiB at the same speed (docs/BENCHMARKS.md, "Speech worker memory").
    """
    import onnxruntime
    from piper import PiperVoice
    from piper.config import PiperConfig

    effective_config = config_path or model_path.with_suffix(model_path.suffix + ".json")
    config = PiperConfig.from_dict(json.loads(effective_config.read_text(encoding="utf-8")))
    options = onnxruntime.SessionOptions()
    options.enable_mem_pattern = False
    try:
        session = onnxruntime.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        return PiperVoice(config=config, session=session, download_dir=Path.cwd())
    except TypeError:
        # A Piper release with a different constructor: its own loader still works.
        return PiperVoice.load(model_path, config_path=config_path, use_cuda=False, download_dir=None)


def _send(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main() -> int:
    if len(sys.argv) not in (2, 3):
        _send({"type": "fatal", "error": "worker expects model path and optional configuration path"})
        return 2
    model_path = Path(sys.argv[1])
    config_path = Path(sys.argv[2]) if len(sys.argv) == 3 else None
    try:
        from piper.config import SynthesisConfig

        voice = _load_voice(model_path, config_path)
        effective_config = config_path or model_path.with_suffix(model_path.suffix + ".json")
        voice_metadata = json.loads(effective_config.read_text(encoding="utf-8"))
    except Exception as exc:
        _send({"type": "fatal", "error": f"Could not load Piper voice: {exc}"})
        return 2

    language = voice_metadata.get("language", {}).get("code", "unknown")
    _send({
        "type": "ready",
        "sample_rate": voice.config.sample_rate,
        "channels": 1,
        "sample_width_bytes": 2,
        "language": language,
        "speaker_count": len(voice.config.speaker_id_map),
        "piper_version": _piper_version(),
    })

    for line in sys.stdin:
        request = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            text = request["text"]
            speed = float(request["speed"])
            variation = request.get("variation", "voice_default")
            output = Path(request["output_path"])
            if not isinstance(text, str) or not text.strip():
                raise ValueError("text must be a non-empty string")
            if not 0.5 <= speed <= 2.0:
                raise ValueError("speed must be between 0.5 and 2.0")
            sentence_pause_ms = _sentence_pause_ms(request.get("sentence_pause_ms"))
            sentence_pauses = _sentence_pauses(request.get("sentence_pauses_ms"))
            noise_scale, noise_w_scale = _variation_scales(
                voice.config,
                variation,
                request.get("noise_scale"),
                request.get("noise_w_scale"),
            )
            config = SynthesisConfig(
                speaker_id=_speaker_id(voice.config, request.get("speaker_id")),
                # The voice's own tempo, or the requested one, at the reading speed.
                length_scale=_length_scale(voice.config, request.get("length_scale")) / speed,
                noise_scale=float(noise_scale) if noise_scale is not None else None,
                noise_w_scale=float(noise_w_scale) if noise_w_scale is not None else None,
            )
            with wave.open(str(output), "wb") as wav_file:
                wav_file.setframerate(voice.config.sample_rate)
                wav_file.setsampwidth(2)
                wav_file.setnchannels(1)
                words = _write_sentences_with_pauses(
                    voice, text, wav_file, config, sentence_pauses or sentence_pause_ms,
                    alignments=request.get("alignments") is True,
                )
                if wav_file.tell() == 0:
                    # Text contained only punctuation/symbols with no speakable phonemes (e.g. "...", "---", "•").
                    # Emit a brief slice of silence (0.1s) so the chunk is a valid, playable audio file.
                    silence_frames = max(1, int(voice.config.sample_rate * 0.1))
                    wav_file.writeframes(b"\x00" * (silence_frames * 2))
            with wave.open(str(output), "rb") as wav_file:
                _send({
                    "id": request_id,
                    "ok": True,
                    "frames": wav_file.getnframes(),
                    "sample_rate": wav_file.getframerate(),
                    "channels": wav_file.getnchannels(),
                    "sample_width_bytes": wav_file.getsampwidth(),
                    # Word (start, end) samples in this file, when the voice
                    # reports phoneme alignments; else absent.
                    **({"word_samples": words} if words else {}),
                })
        except Exception as exc:
            # A line that is not a JSON object has no output to remove; the
            # worker must answer it and keep serving, not crash.
            output_value = request.get("output_path") if isinstance(request, dict) else None
            if isinstance(output_value, str) and output_value:
                try:
                    Path(output_value).unlink(missing_ok=True)
                except (OSError, ValueError):
                    pass
            _send({
                "id": request.get("id") if isinstance(request, dict) else None,
                "ok": False,
                "error": str(exc),
            })
    return 0


def _sentence_pause_ms(value) -> int:
    if value is None:
        return PIPER_SENTENCE_PAUSE_MS
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("sentence_pause_ms must be a number")
    if not 0 <= value <= MAX_SENTENCE_PAUSE_MS:
        raise ValueError(f"sentence_pause_ms must be between 0 and {MAX_SENTENCE_PAUSE_MS}")
    return int(round(value))


def _sentence_pauses(value) -> dict[str, int] | None:
    """Validate a pause table keyed by final punctuation ("", ".", "?", "!")."""
    if value is None:
        return None
    if not isinstance(value, dict) or not value or set(value) - set(_SENTENCE_ENDS) - {""}:
        raise ValueError('sentence_pauses_ms must map "", ".", "?" or "!" to a pause')
    pauses = {key: _sentence_pause_ms(pause) for key, pause in value.items()}
    if "" not in pauses:
        raise ValueError('sentence_pauses_ms needs a "" entry for sentences without a final mark')
    return pauses


def _sentence_end(chunk) -> str:
    """The final punctuation of a Piper sentence chunk, or "".

    Piper's espeak phonemizer keeps a sentence's final ".", "?" or "!" as its
    last phoneme (closing quotes are dropped; "?!" becomes "?"), so the
    worker can tell sentence types apart without splitting the text again.
    """
    for phoneme in reversed(getattr(chunk, "phonemes", None) or ()):
        if phoneme.strip():
            return phoneme if phoneme in _SENTENCE_ENDS else ""
    return ""


def _trimmed_sentence(audio: bytes, sample_rate: int) -> tuple[bytes, int]:
    """Trim a sentence's built-in edge silence so the planned pause is the real gap.

    Returns the audio and how many leading samples were removed.
    """
    samples = pcm16_to_float(audio)
    start, end = trim_bounds(samples, sample_rate)
    return float_to_pcm16(apply_fades(samples[start:end], sample_rate)), start


def _write_sentences_with_pauses(
    voice, text: str, wav_file: wave.Wave_write, config, pause_ms: int | dict[str, int] = PIPER_SENTENCE_PAUSE_MS,
    *, alignments: bool = False,
) -> list[list[int]] | None:
    """Write Piper's sentence chunks with a pause between them, without a trailing gap.

    ``pause_ms`` is one pause for every sentence, or a table chosen by each
    sentence's final punctuation (see ``_sentence_end``).

    With ``alignments``, returns each word's (start, end) samples in the
    written audio and its sound count, or None if the voice does not
    report alignments.
    """
    if alignments:
        chunks = iter(voice.synthesize(text, syn_config=config, include_alignments=True))
    else:
        chunks = iter(voice.synthesize(text, syn_config=config))
    try:
        current = next(chunks)
    except StopIteration:
        return None

    sample_rate = voice.config.sample_rate
    words: list[list[int]] | None = [] if alignments else None
    offset = 0
    while True:
        audio, lead = _trimmed_sentence(current.audio_int16_bytes, sample_rate)
        length = len(audio) // 2
        phonemes = getattr(current, "phoneme_alignments", None)
        if words is not None and phonemes:
            for start, end, sounds in piper_word_samples((item.phoneme, item.num_samples) for item in phonemes):
                start = min(max(0, start - lead), length)
                end = min(max(start, end - lead), length)
                words.append([offset + start, offset + end, sounds])
        else:
            words = None
        wav_file.writeframes(audio)
        offset += length
        pause = pause_ms if isinstance(pause_ms, int) else pause_ms.get(_sentence_end(current), pause_ms[""])
        try:
            current = next(chunks)
        except StopIteration:
            return words or None
        silence_samples = round(sample_rate * pause / 1000)
        wav_file.writeframes(bytes(silence_samples * 2))
        offset += silence_samples


def _length_scale(config, value) -> float:
    if value is None:
        base = getattr(config, "length_scale", 1.0) or 1.0
        return float(base)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0.5 <= value <= 2.0:
        raise ValueError("length_scale must be between 0.5 and 2.0")
    return float(value)


def _speaker_id(config, value) -> int | None:
    if value is None:
        return None
    count = int(getattr(config, "num_speakers", 1) or 1)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < count or count <= 1:
        raise ValueError(f"speaker_id must be a speaker of this voice (it has {count})")
    return value


def _adjust_variation(value: float, factor: float) -> float:
    """Scale a voice's own setting while avoiding values beyond Piper's usual range."""
    return max(0.0, min(1.0, float(value) * factor))


def _variation_scales(config, variation: str, noise_scale=None, noise_w_scale=None):
    if variation not in {"voice_default", "less", "more"}:
        raise ValueError("variation must be voice_default, less, or more")
    if variation != "voice_default" and noise_scale is None and noise_w_scale is None:
        factor = 0.85 if variation == "less" else 1.10
        noise_scale = _adjust_variation(config.noise_scale, factor)
        noise_w_scale = _adjust_variation(config.noise_w_scale, factor)
    for value in (noise_scale, noise_w_scale):
        if value is not None and (not math.isfinite(float(value)) or float(value) < 0 or float(value) > 1):
            raise ValueError("Piper variation values must be between 0 and 1")
    return noise_scale, noise_w_scale


def _piper_version() -> str:
    try:
        from importlib.metadata import version

        return version("piper-tts")
    except Exception:
        return "unknown"


if __name__ == "__main__":
    raise SystemExit(main())
