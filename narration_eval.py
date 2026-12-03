#!/usr/bin/env python3
"""Objective narration measurements on the fixed corpus (ROADMAP Phase 11 baseline).

Synthesizes every passage of ``narration_corpus.py`` through the real
pipeline (narration plan, ``SynthesisStream`` with validation, finishing,
planned pauses between passages) for each condition, and measures the
result: speaking rate, pauses, level and BS.1770 loudness, clipping,
validation retries and, with
``--takes``, how much repeated takes of the same text differ.

These numbers describe the audio; they do not say which version sounds
better. That needs the blind listening study (``listening_eval.py``). Use
them to record a baseline, to catch regressions, and to check that a change
does what it claims (for example, longer pauses after questions).

Example::

    .venv/bin/python narration_eval.py --voices en_US-john-medium,en_US-lessac-medium \\
        --sentence-pauses fixed,punctuation --takes 3 --output-dir /tmp/narration-eval
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from audio_processing import analyze_speech, integrated_loudness_lufs, pcm16_to_float, spoken_word_count
from narration import SENTENCE_PAUSE_STYLES, build_narration_plan
from narration_corpus import CORPUS_VERSION, NARRATION_CORPUS, corpus_document
from sonara import _voice_language
from tts_engine import (
    PINNED_PIPER_VOICES,
    KokoroEngine,
    KokoroSettings,
    PiperEngine,
    PiperSettings,
    SpeechEngine,
    SynthesisStream,
    TtsError,
    kokoro_language,
    validate_voice_name,
)


@dataclass(frozen=True)
class EvalCondition:
    name: str
    engine: str
    voice: str
    language: str
    open: Callable[[], SpeechEngine]
    # Which engine's text preparation to plan with. Planning Piper with
    # "kokoro" text measures Piper without its punctuation respelling.
    text_engine: str = ""


def parse_piper_variant(spec: str) -> PiperSettings:
    """'noise_scale=0.5,noise_w=0.4' -> PiperSettings; '' is the voice's own values."""
    values: dict[str, float] = {}
    for item in filter(None, (part.strip() for part in spec.split(","))):
        key, _, value = item.partition("=")
        if key not in {"length_scale", "noise_scale", "noise_w"}:
            raise ValueError(f"unknown Piper setting {key!r} (use length_scale, noise_scale, noise_w)")
        values[key] = float(value)
    return PiperSettings(**values)


def piper_condition(
    voice: str, models_dir: Path, sentence_pauses: str, *, variant: str = "", punctuation: bool = True,
) -> EvalCondition:
    model_path = models_dir / f"{validate_voice_name(voice)}.onnx"
    if not model_path.is_file():
        raise FileNotFoundError(f"Piper voice {voice!r} is not installed in {models_dir}")
    settings = parse_piper_variant(variant)
    name = f"piper:{voice}:{sentence_pauses}" + (f":{variant}" if variant else "") + ("" if punctuation else ":no-respelling")
    return EvalCondition(
        name, "piper", voice, _voice_language(voice),
        lambda: PiperEngine(model_path, sentence_pauses=sentence_pauses, settings=settings),
        text_engine="piper" if punctuation else "kokoro",
    )


def kokoro_condition(model_dir: Path, voice: str, *, sentence_pauses: str = "fixed", grouping: bool = False) -> EvalCondition:
    language = kokoro_language(voice)[1]

    def open_engine() -> KokoroEngine:
        return KokoroEngine(model_dir, voice, KokoroSettings(sentence_pauses=sentence_pauses, grouping=grouping))

    name = f"kokoro:{voice}" + ("" if sentence_pauses == "fixed" else f":{sentence_pauses}") + (":grouped" if grouping else "")
    return EvalCondition(name, "kokoro", voice, language, open_engine)


def _render(engine: SpeechEngine, plan, destination: Path | None) -> tuple[np.ndarray, int, list[dict]]:
    """Synthesize a plan with its planned pauses; returns samples, rate and per-unit records."""
    sample_rate = engine.capabilities.audio_format.sample_rate
    pieces: list[np.ndarray] = []
    units: list[dict] = []
    with SynthesisStream(engine, plan, prefetch_chunks=1) as stream:
        for index, chunk in enumerate(stream):
            with wave.open(str(chunk.wav_path), "rb") as audio:
                pieces.append(pcm16_to_float(audio.readframes(audio.getnframes())))
            units.append({
                "content_type": plan.units[index].content_type,
                "attempts": chunk.synthesis_attempts,
                "issues": list(chunk.audio_issues),
            })
            if index + 1 < len(plan.units):
                pieces.append(np.zeros(round(sample_rate * plan.units[index].pause_after_ms / 1000), dtype=np.float32))
    samples = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(destination), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(sample_rate)
            output.writeframes((np.clip(np.round(samples * 32767), -32768, 32767)).astype("<i2").tobytes())
    return samples, sample_rate, units


def measure_condition(condition: EvalCondition, *, takes: int = 1, audio_dir: Path | None = None) -> dict:
    """Measure every corpus passage ``takes`` times under one condition."""
    engine = condition.open()
    passages: list[dict] = []
    try:
        for passage in NARRATION_CORPUS:
            plan = build_narration_plan(
                corpus_document(passage), language=condition.language, voice=condition.voice,
                engine=condition.text_engine or condition.engine,
            )
            words = sum(spoken_word_count(unit.spoken_text) for unit in plan.units)
            records = []
            for take in range(1, takes + 1):
                destination = (
                    audio_dir / condition.name.replace(":", "_") / f"{passage.name}-take{take}.wav"
                    if audio_dir is not None else None
                )
                try:
                    samples, sample_rate, units = _render(engine, plan, destination)
                except TtsError as exc:
                    records.append({"take": take, "failed": str(exc)})
                    continue
                stats = analyze_speech(samples, sample_rate)
                loudness = integrated_loudness_lufs(samples, sample_rate)
                records.append({
                    "take": take,
                    "duration_seconds": round(stats.duration_seconds, 3),
                    "speech_seconds": round(stats.speech_seconds, 3),
                    "words_per_speech_second": round(words / stats.speech_seconds, 3) if stats.speech_seconds else None,
                    "pauses_ms": list(stats.pauses_ms),
                    "level_dbfs": round(stats.level_dbfs, 2) if stats.level_dbfs is not None else None,
                    "loudness_lufs": round(loudness, 2) if loudness is not None else None,
                    "peak_dbfs": round(stats.peak_dbfs, 2),
                    "clipped_fraction": stats.clipped_fraction,
                    "retried_units": sum(unit["attempts"] > 1 for unit in units),
                    "unit_issues": sorted({issue for unit in units for issue in unit["issues"]}),
                })
            passages.append({
                "passage": passage.name,
                "category": passage.category,
                "units": len(plan.units),
                "spoken_words": words,
                "takes": records,
            })
    finally:
        close = getattr(engine, "close", None)
        if close is not None:
            close()
    return {"condition": condition.name, "engine": condition.engine, "voice": condition.voice,
            "summary": summarize(passages), "passages": passages}


def summarize(passages: Sequence[dict]) -> dict:
    takes = [take for passage in passages for take in passage["takes"] if "failed" not in take]
    failed = sum(1 for passage in passages for take in passage["takes"] if "failed" in take)
    pauses = [pause for take in takes for pause in take["pauses_ms"]]
    rates = [take["words_per_speech_second"] for take in takes if take["words_per_speech_second"]]
    # Take-to-take spread: how much the same passage's duration varies.
    spreads = []
    for passage in passages:
        durations = [take["duration_seconds"] for take in passage["takes"] if "failed" not in take]
        if len(durations) > 1:
            spreads.append(max(durations) - min(durations))
    return {
        "clips": len(takes),
        "failed_clips": failed,
        "retried_units": sum(take["retried_units"] for take in takes),
        "units_with_kept_issues": sorted({issue for take in takes for issue in take["unit_issues"]}),
        "words_per_speech_second": {
            "mean": round(statistics.mean(rates), 2) if rates else None,
            "min": round(min(rates), 2) if rates else None,
            "max": round(max(rates), 2) if rates else None,
        },
        "pauses_ms": {
            "count": len(pauses),
            "median": statistics.median(pauses) if pauses else None,
            "p10": round(float(np.percentile(pauses, 10))) if pauses else None,
            "p90": round(float(np.percentile(pauses, 90))) if pauses else None,
            "longest": max(pauses, default=0),
        },
        "level_dbfs_range": [
            min((take["level_dbfs"] for take in takes if take["level_dbfs"] is not None), default=None),
            max((take["level_dbfs"] for take in takes if take["level_dbfs"] is not None), default=None),
        ],
        "loudness_lufs_range": [
            min((take["loudness_lufs"] for take in takes if take.get("loudness_lufs") is not None), default=None),
            max((take["loudness_lufs"] for take in takes if take.get("loudness_lufs") is not None), default=None),
        ],
        "max_peak_dbfs": max((take["peak_dbfs"] for take in takes), default=None),
        "max_clipped_fraction": max((take["clipped_fraction"] for take in takes), default=0.0),
        "max_take_duration_spread_seconds": round(max(spreads), 3) if spreads else None,
    }


def format_summary(results: Sequence[dict]) -> str:
    lines = [
        f"Corpus {CORPUS_VERSION}: {len(NARRATION_CORPUS)} passages.",
        "",
        "| Condition | Clips (failed) | Retried units | Words/s of speech (min–max) | Pauses: n, median (p10–p90), longest ms | Level dBFS | Loudness LUFS | Peak dBFS | Take spread s |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for result in results:
        s = result["summary"]
        rate, pause = s["words_per_speech_second"], s["pauses_ms"]
        low, high = s["level_dbfs_range"]
        quiet, loud = s["loudness_lufs_range"]
        lines.append(
            f"| {result['condition']} | {s['clips']} ({s['failed_clips']}) | {s['retried_units']} | "
            f"{rate['mean']} ({rate['min']}–{rate['max']}) | "
            f"{pause['count']}, {pause['median']} ({pause['p10']}–{pause['p90']}), {pause['longest']} | "
            f"{low} to {high} | {quiet} to {loud} | {s['max_peak_dbfs']} | {s['max_take_duration_spread_seconds']} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure narration on the fixed Phase 11 evaluation corpus.")
    parser.add_argument("--voices", default=",".join(sorted(PINNED_PIPER_VOICES)), help="comma-separated Piper voices")
    parser.add_argument("--models-dir", type=Path, default=Path("models/piper"))
    parser.add_argument("--sentence-pauses", default="fixed", help=f"comma-separated styles: {', '.join(SENTENCE_PAUSE_STYLES)}")
    parser.add_argument("--kokoro-dir", type=Path, help="also measure Kokoro, using the model files here")
    parser.add_argument("--kokoro-voices", default="af_heart", help="comma-separated Kokoro voices")
    parser.add_argument("--piper-variants", default="", help="semicolon-separated Piper settings to compare, e.g. 'noise_w=0.4;noise_scale=0.5,noise_w=0.5'; '' is the voice's own")
    parser.add_argument("--piper-respelling", default="on", help="comma-separated: on, off (off plans Piper without punctuation respelling)")
    parser.add_argument("--kokoro-grouping", default="off", help="comma-separated: off, on")
    parser.add_argument("--takes", type=int, default=1, help="repeat each passage to measure take-to-take variation")
    parser.add_argument("--output-dir", type=Path, default=Path("narration-evaluation"))
    parser.add_argument("--keep-audio", action="store_true", help="also write every clip as WAV")
    args = parser.parse_args(argv)
    if args.takes < 1:
        parser.error("--takes must be at least 1")
    try:
        styles = [style for style in args.sentence_pauses.split(",") if style]
        if not styles or set(styles) - set(SENTENCE_PAUSE_STYLES):
            raise ValueError(f"--sentence-pauses takes {', '.join(SENTENCE_PAUSE_STYLES)}")
        models_dir = args.models_dir.expanduser().resolve()
        variants = args.piper_variants.split(";") if args.piper_variants else [""]
        for variant in variants:
            parse_piper_variant(variant)
        switches = {"on": True, "off": False}
        respelling = [switches[value] for value in args.piper_respelling.split(",") if value]
        grouping = [switches[value] for value in args.kokoro_grouping.split(",") if value]
        conditions = [
            piper_condition(voice, models_dir, style, variant=variant, punctuation=punctuation)
            for voice in args.voices.split(",") if voice
            for style in styles
            for variant in variants
            for punctuation in respelling
        ]
        if args.kokoro_dir is not None:
            conditions += [
                kokoro_condition(args.kokoro_dir.expanduser().resolve(), voice, sentence_pauses=style, grouping=group)
                for voice in args.kokoro_voices.split(",") if voice
                for style in styles
                for group in grouping
            ]
        output = args.output_dir.expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        results = []
        for condition in conditions:
            print(f"measuring {condition.name}", file=sys.stderr)
            results.append(measure_condition(
                condition, takes=args.takes, audio_dir=output / "audio" if args.keep_audio else None,
            ))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(f"narration_eval: {exc}", file=sys.stderr)
        return 2
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "corpus_version": CORPUS_VERSION,
        "takes": args.takes,
        "runtime": {"platform": platform.platform(), "python": sys.version.split()[0]},
        "results": results,
    }
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = format_summary(results)
    (output / "summary.md").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
