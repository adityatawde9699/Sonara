import json
import tempfile
import threading
import os
import unittest
import wave
from pathlib import Path

import numpy as np
from unittest.mock import patch

from audio_processing import speech_loudness_lufs, spoken_word_count
from document import Document, DocumentBlock, SourceBox
from narration import build_narration_plan
import tts_engine
from tts_engine import (
    AudioFormat,
    EngineCapabilities,
    SynthesisCancelled,
    SynthesisSettings,
    SynthesisStream,
    PiperEngine,
    TtsError,
    prune_audio_cache,
    validate_voice_name,
)


FORMAT = AudioFormat(22050, 1, 2)


def make_plan(text="First sentence. Second sentence. Third sentence.", *, separate_paragraphs=False):
    paragraphs = text.split("\n\n") if separate_paragraphs else [text]
    document = Document(
        schema_version=1,
        source_name="tts-test.pdf",
        source_sha256="f" * 64,
        extractor="unit-test",
        extractor_version="1",
        page_count=1,
        blocks=tuple(DocumentBlock(
            id=f"block-{index}",
            kind="paragraph",
            kind_source="unit-test",
            order=index,
            text=paragraph,
            source=SourceBox(1, 612, 792, 72, 72 + index * 20, 540, 90 + index * 20),
        ) for index, paragraph in enumerate(paragraphs)),
        notes=(),
    )
    return build_narration_plan(document)


def fake_speech(text: str) -> bytes:
    """A steady tone 0.4 s per spoken word: audio that passes validation and has no edge silence to trim."""
    words = max(1, spoken_word_count(text))
    tone = 0.3 * np.sin(2 * np.pi * 220 * np.arange(int(FORMAT.sample_rate * 0.4 * words)) / FORMAT.sample_rate)
    return (tone * 32767).astype("<i2").tobytes()


class FakeEngine:
    def __init__(self):
        self.calls = []
        self.cancelled = threading.Event()
        self.blocked_started = threading.Event()
        self.block_on = None
        self.fail_on = None

    @property
    def capabilities(self):
        return EngineCapabilities(
            engine="Fake",
            engine_version="1",
            voice="fake-voice",
            language="en",
            model_available=True,
            audio_format=FORMAT,
            minimum_speed=0.5,
            maximum_speed=2.0,
            supported_controls=("speed",),
            unsupported_controls=("emotion",),
            supports_inflight_cancellation=True,
            device="CPU",
        )

    @property
    def cache_identity(self):
        return "fake-model-v1"

    def begin_stream(self):
        return object()

    def end_stream(self, token):
        return None

    def synthesize_to_wav(self, text, speed, output_path, cancel_event, timeout_seconds):
        self.calls.append((text, speed))
        if self.fail_on == text:
            raise TtsError("injected synthesis failure")
        if self.block_on == text:
            self.blocked_started.set()
            while not cancel_event.wait(0.01):
                pass
            raise SynthesisCancelled("cancelled fake inference")
        with wave.open(str(output_path), "wb") as output:
            output.setnchannels(FORMAT.channels)
            output.setsampwidth(FORMAT.sample_width_bytes)
            output.setframerate(FORMAT.sample_rate)
            output.writeframes(fake_speech(text))
        return FORMAT

    def cancel_active(self):
        self.cancelled.set()


def read_all(stream):
    with stream:
        return list(stream)


class SynthesisStreamTests(unittest.TestCase):
    def test_invalid_piper_variation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "variation must be"):
            PiperEngine(Path("missing.onnx"), variation="dramatic")

    def test_missing_model_and_invalid_configuration_are_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(TtsError, "model is missing"):
                PiperEngine(root / "missing.onnx")
            model = root / "model.onnx"
            model.write_bytes(b"model placeholder")
            config = root / "model.onnx.json"
            config.write_text("not json", encoding="utf-8")
            with self.assertRaisesRegex(TtsError, "Could not read Piper model configuration"):
                PiperEngine(model, config)

    def test_cache_pruning_is_lru_and_preserves_protected_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = []
            for index in range(3):
                path = root / (f"{index + 1:064x}.wav")
                with wave.open(str(path), "wb") as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(22050)
                    audio.writeframes(b"\0\0" * 100)
                os.utime(path, (index + 1, index + 1))
                files.append(path)
            total_size = sum(path.stat().st_size for path in files)
            removed, remaining = prune_audio_cache(root, total_size - files[0].stat().st_size, protected={files[0]})
            self.assertEqual(removed, 1)
            self.assertLessEqual(remaining, total_size - files[0].stat().st_size)
            self.assertTrue(files[0].exists())
            self.assertFalse(files[1].exists())
            self.assertTrue(files[2].exists())

    def test_chunks_keep_unit_mapping_and_audio_format(self):
        plan = make_plan()
        engine = FakeEngine()
        chunks = read_all(SynthesisStream(engine, plan, prefetch_chunks=1))
        self.assertEqual([chunk.unit_id for chunk in chunks], [unit.id for unit in plan.units])
        self.assertEqual([chunk.source_text for chunk in chunks], [unit.source_text for unit in plan.units])
        self.assertTrue(all(chunk.audio_format == FORMAT for chunk in chunks))
        self.assertEqual(
            [round(chunk.duration_seconds, 3) for chunk in chunks],
            [round(len(fake_speech(unit.spoken_text)) / 2 / FORMAT.sample_rate, 3) for unit in plan.units],
        )
        self.assertTrue(all(not chunk.wav_path.exists() for chunk in chunks))

    def test_first_chunk_is_available_while_later_unit_is_still_synthesizing(self):
        plan = make_plan("First sentence.\n\nSecond sentence.\n\nThird sentence.", separate_paragraphs=True)
        engine = FakeEngine()
        engine.block_on = plan.units[1].spoken_text
        stream = SynthesisStream(engine, plan, prefetch_chunks=1)
        first = next(stream)
        self.assertEqual(first.unit_id, plan.units[0].id)
        self.assertTrue(engine.blocked_started.wait(timeout=1))
        self.assertTrue(engine.cancelled.is_set() is False)
        self.assertEqual(len(engine.calls), 2)
        stream.cancel()
        self.assertTrue(engine.cancelled.is_set())

    def test_engine_errors_reach_consumer(self):
        plan = make_plan()
        engine = FakeEngine()
        engine.fail_on = plan.units[0].spoken_text
        stream = SynthesisStream(engine, plan)
        with self.assertRaisesRegex(TtsError, "injected synthesis failure"):
            next(stream)

    def test_cache_hits_and_speed_changes_invalidate_entries(self):
        plan = make_plan("One sentence.")
        engine = FakeEngine()
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            first = read_all(SynthesisStream(engine, plan, cache_dir=cache))
            self.assertFalse(first[0].cached)
            first_call_count = len(engine.calls)
            second = read_all(SynthesisStream(engine, plan, cache_dir=cache))
            self.assertTrue(second[0].cached)
            self.assertEqual(len(engine.calls), first_call_count)
            changed_speed = read_all(SynthesisStream(
                engine,
                plan,
                cache_dir=cache,
                settings=SynthesisSettings(speed=1.2),
            ))
            self.assertFalse(changed_speed[0].cached)
            self.assertEqual(len(engine.calls), first_call_count + 1)
            self.assertEqual(engine.calls[-1][1], 1.2)
            self.assertGreaterEqual(len(list(cache.glob("*.wav"))), 2)

    def test_engine_word_times_survive_finishing_and_the_cache(self):
        class WordEngine(FakeEngine):
            def synthesize_to_wav(self, text, speed, output_path, cancel_event, timeout_seconds):
                self.calls.append((text, speed))
                # 0.5 s of silence, then 1 s of tone: finishing trims the
                # lead, so the word times move back with it.
                tone = 0.3 * np.sin(2 * np.pi * 220 * np.arange(22050) / 22050)
                audio = np.concatenate([np.zeros(11025), tone])
                with wave.open(str(output_path), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2)
                    output.setframerate(22050)
                    output.writeframes((audio * 32767).astype("<i2").tobytes())
                tts_engine.write_word_sidecar(output_path, [[11025, 22050], [22050, 33075]])
                return FORMAT

        plan = make_plan("Two words.")
        engine = WordEngine()
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            first = read_all(SynthesisStream(engine, plan, cache_dir=cache))
            (start, _), (second_start, end) = first[0].word_times
            # Finishing keeps a 15 ms lead pad before the speech.
            self.assertAlmostEqual(start, 0.015, delta=0.011)
            self.assertAlmostEqual(second_start - start, 0.5, places=3)
            self.assertLessEqual(end, first[0].duration_seconds + 0.001)
            self.assertEqual(len(list(cache.glob("*.words.json"))), 1)
            again = read_all(SynthesisStream(engine, plan, cache_dir=cache))
            self.assertTrue(again[0].cached)
            self.assertEqual(again[0].word_times, first[0].word_times)
            self.assertEqual(tts_engine.prune_audio_cache(cache, 1), (1, 0))
            self.assertEqual(list(cache.glob("*.words.json")), [])

    def test_chunks_without_engine_word_times_have_none(self):
        chunks = read_all(SynthesisStream(FakeEngine(), make_plan("One sentence.")))
        self.assertIsNone(chunks[0].word_times)

    def test_cache_is_pruned_at_start_and_end_not_after_every_chunk(self):
        text = "\n\n".join(f"Paragraph number {index}." for index in range(12))
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(tts_engine, "prune_audio_cache", wraps=tts_engine.prune_audio_cache) as prune:
            chunks = read_all(SynthesisStream(FakeEngine(), make_plan(text, separate_paragraphs=True),
                                              cache_dir=Path(temp)))
        self.assertEqual(len(chunks), 12)
        self.assertEqual(prune.call_count, 2)

    def test_corrupt_cache_is_removed_and_regenerated(self):
        plan = make_plan("One sentence.")
        engine = FakeEngine()
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            stream = SynthesisStream(engine, plan, cache_dir=cache)
            first = read_all(stream)
            first[0].wav_path.write_bytes(b"bad")
            second = read_all(SynthesisStream(engine, plan, cache_dir=cache))
            self.assertFalse(second[0].cached)
            self.assertEqual(len(engine.calls), 2)

    def test_bad_speed_and_queue_configuration_fail_early(self):
        with self.assertRaises(ValueError):
            SynthesisSettings(speed=2.1)
        with self.assertRaises(ValueError):
            SynthesisStream(FakeEngine(), make_plan(), prefetch_chunks=0)


class ToneEngine(FakeEngine):
    """Writes speech-like tone with 300 ms of built-in silence on each side."""

    def __init__(self, amplitude):
        super().__init__()
        self.amplitude = amplitude

    def synthesize_to_wav(self, text, speed, output_path, cancel_event, timeout_seconds):
        self.calls.append((text, speed))
        rate = FORMAT.sample_rate
        tone = self.amplitude * np.sin(2 * np.pi * 180 * np.arange(rate // 2) / rate)
        samples = np.concatenate([np.zeros(rate * 3 // 10), tone, np.zeros(rate * 3 // 10)])
        with wave.open(str(output_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes((samples * 32767).astype("<i2").tobytes())
        return FORMAT


class AudioFinishingTests(unittest.TestCase):
    def _levels(self, engine, cache_dir=None):
        chunks = read_all(SynthesisStream(engine, make_plan("Only sentence."), cache_dir=cache_dir))
        with wave.open(str(chunks[0].wav_path), "rb") as source:
            samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float32) / 32768
        return chunks[0], speech_loudness_lufs(samples, FORMAT.sample_rate)

    def test_chunks_are_trimmed_and_level_matched_across_voices(self):
        with tempfile.TemporaryDirectory() as temp:
            loud, loud_level = self._levels(ToneEngine(0.5), Path(temp) / "a")
            soft, soft_level = self._levels(ToneEngine(0.08), Path(temp) / "b")
            # 0.5 s of tone plus short pads, not the 1.1 s the engine wrote.
            self.assertLess(loud.duration_seconds, 0.6)
            self.assertAlmostEqual(loud.duration_seconds, soft.duration_seconds, delta=0.02)
            self.assertAlmostEqual(loud_level, soft_level, delta=0.3)
            # Cached chunks are already finished.
            cached, cached_level = self._levels(ToneEngine(0.5), Path(temp) / "a")
            self.assertTrue(cached.cached)
            self.assertAlmostEqual(cached_level, loud_level, delta=0.01)


class PiperProfileTests(unittest.TestCase):
    def _engine(self, root, voice, variation):
        model = root / f"{voice}.onnx"
        model.write_bytes(b"model placeholder")
        (root / f"{voice}.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}}), encoding="utf-8")
        return PiperEngine(model, variation=variation)

    def test_measured_voice_profile_reaches_the_worker_request(self):
        sent = {}

        class FakeClient:
            def synthesize(self, request_id, text, speed, variation, output_path, **kwargs):
                sent.update(kwargs, variation=variation)
                with wave.open(str(output_path), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2)
                    output.setframerate(22050)
                    output.writeframes(b"\1\0" * 100)
                return {"sample_rate": 22050, "channels": 1, "sample_width_bytes": 2}

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(tts_engine.PINNED_PIPER_VOICES, clear=True):
                engine = self._engine(root, "en_US-john-medium", "more")
                default = self._engine(root, "en_US-ryan-medium", "voice_default")
            engine._get_worker = lambda cancel_event: FakeClient()
            engine.synthesize_to_wav("Hello.", 1.0, root / "out.wav", threading.Event(), 5)
            self.assertEqual((sent["noise_scale"], sent["noise_w"]), (0.75, 0.85))
            self.assertEqual(sent["sentence_pause_ms"], 230)
            # Changing a profile value must not reuse audio made with the old one.
            self.assertIn("noise=(0.75, 0.85)", engine.cache_identity)
            self.assertEqual((default.noise_scale, default.noise_w), (None, None))
            self.assertIn("sentence_pause_ms=200", default.cache_identity)


class PiperSentencePauseStyleTests(PiperProfileTests):
    def test_punctuation_style_sends_its_table_and_changes_only_its_own_cache_key(self):
        sent = {}

        class FakeClient:
            def synthesize(self, request_id, text, speed, variation, output_path, **kwargs):
                sent.update(kwargs)
                with wave.open(str(output_path), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2)
                    output.setframerate(22050)
                    output.writeframes(b"\1\0" * 100)
                return {"sample_rate": 22050, "channels": 1, "sample_width_bytes": 2}

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(tts_engine.PINNED_PIPER_VOICES, clear=True):
                fixed = self._engine(root, "en_US-john-medium", "voice_default")
                model = root / "en_US-john-medium.onnx"
                styled = PiperEngine(model, sentence_pauses="punctuation")
                with self.assertRaises(ValueError):
                    PiperEngine(model, sentence_pauses="dramatic")
            styled._get_worker = lambda cancel_event: FakeClient()
            styled.synthesize_to_wav("Why? Yes.", 1.0, root / "out.wav", threading.Event(), 5)
            # john's 230 ms sentence pause, scaled like the passage pauses.
            self.assertEqual(sent["sentence_pauses_ms"], {"": 230, ".": 230, "?": 322, "!": 276})
            self.assertNotIn("sentence_pauses=", fixed.cache_identity)
            self.assertTrue(styled.cache_identity.startswith(fixed.cache_identity))
            self.assertNotEqual(styled.cache_identity, fixed.cache_identity)
            self.assertIsNone(fixed.sentence_pause_table)


class ValidationRetryTests(unittest.TestCase):
    class TakesEngine(FakeEngine):
        """Returns scripted takes in order: "silent", "clipped" or "ok"."""

        def __init__(self, takes):
            super().__init__()
            self.takes = list(takes)

        def synthesize_to_wav(self, text, speed, output_path, cancel_event, timeout_seconds):
            self.calls.append((text, speed))
            take = self.takes.pop(0) if self.takes else "ok"
            audio = fake_speech(text)
            if take == "silent":
                audio = bytes(len(audio))
            elif take == "clipped":
                samples = np.frombuffer(audio, dtype="<i2").astype(np.int32) * 4
                audio = np.clip(samples, -32768, 32767).astype("<i2").tobytes()
            with wave.open(str(output_path), "wb") as output:
                output.setnchannels(FORMAT.channels)
                output.setsampwidth(FORMAT.sample_width_bytes)
                output.setframerate(FORMAT.sample_rate)
                output.writeframes(audio)
            return FORMAT

    def one_unit_plan(self):
        return make_plan("The cohort was followed for twelve weeks.")

    def test_a_silent_take_is_retried_and_the_good_take_is_kept(self):
        engine = self.TakesEngine(["silent", "ok"])
        chunks = read_all(SynthesisStream(engine, self.one_unit_plan(), prefetch_chunks=1))
        self.assertEqual(len(engine.calls), 2)
        self.assertEqual((chunks[0].synthesis_attempts, chunks[0].audio_issues), (2, ()))

    def test_audio_that_stays_silent_is_an_error_not_a_skipped_passage(self):
        engine = self.TakesEngine(["silent", "silent"])
        with self.assertRaisesRegex(TtsError, "unusable audio twice.*silent"):
            read_all(SynthesisStream(engine, self.one_unit_plan(), prefetch_chunks=1))

    def test_clipping_that_persists_is_kept_and_reported(self):
        engine = self.TakesEngine(["clipped", "clipped"])
        chunks = read_all(SynthesisStream(engine, self.one_unit_plan(), prefetch_chunks=1))
        self.assertEqual((chunks[0].synthesis_attempts, chunks[0].audio_issues), (2, ("clipped",)))

    def test_good_audio_is_synthesized_once_and_validation_can_be_turned_off(self):
        engine = self.TakesEngine([])
        read_all(SynthesisStream(engine, self.one_unit_plan(), prefetch_chunks=1))
        self.assertEqual(len(engine.calls), 1)
        engine = self.TakesEngine(["silent"])
        chunks = read_all(SynthesisStream(engine, self.one_unit_plan(), prefetch_chunks=1, validate_audio=False))
        self.assertEqual((len(engine.calls), chunks[0].synthesis_attempts), (1, 1))


def _read(path):
    with wave.open(str(path), "rb") as audio:
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32) / 32768
        return samples, audio.getframerate()


class VoiceIntegrityTests(unittest.TestCase):
    def _write_voice(self, root, voice, model=b"model placeholder"):
        model_path = root / f"{voice}.onnx"
        model_path.write_bytes(model)
        (root / f"{voice}.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}}), encoding="utf-8")
        return model_path

    def test_a_bundled_voice_id_with_different_files_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            model = self._write_voice(Path(temp), "en_US-ryan-medium")
            with self.assertRaisesRegex(TtsError, "does not match its published checksum"):
                PiperEngine(model)

    def test_user_installed_voices_are_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            engine = PiperEngine(self._write_voice(Path(temp), "en_GB-custom-medium"))
            self.assertEqual(engine.capabilities.voice, "en_GB-custom-medium")

    def test_installed_bundled_voices_match_their_pins(self):
        models = Path(__file__).resolve().parents[1] / "models" / "piper"
        installed = [voice for voice in tts_engine.PINNED_PIPER_VOICES if (models / f"{voice}.onnx").is_file()]
        if not installed:
            self.skipTest("no bundled Piper voices are installed")
        for voice in installed:
            with self.subTest(voice=voice):
                PiperEngine(models / f"{voice}.onnx")

    def test_voice_names_cannot_leave_the_model_directory(self):
        for good in ("en_US-ryan-medium", "af_sarah"):
            self.assertEqual(validate_voice_name(good), good)
        for bad in ("../secret", "en_US/../../x", "voice.onnx", "", "-flag", "a" * 200, "C:\\x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_voice_name(bad)


class KokoroLanguageTests(unittest.TestCase):
    def test_voice_prefix_selects_phonemizer_and_narration_language(self):
        self.assertEqual(tts_engine.kokoro_language("af_sarah"), ("en-us", "en_US"))
        self.assertEqual(tts_engine.kokoro_language("bm_george"), ("en-gb", "en_GB"))
        self.assertEqual(tts_engine.kokoro_language("ff_siwis"), ("fr-fr", "fr_FR"))
        self.assertEqual(tts_engine.kokoro_language("zf_xiaobei"), ("cmn", "zh_CN"))

    def test_japanese_and_malformed_voices_are_refused(self):
        with self.assertRaisesRegex(tts_engine.TtsError, "misaki"):
            tts_engine.kokoro_language("jf_alpha")
        for voice in ("../af_sarah", "af-sarah", "xf_test", "AF_SARAH"):
            with self.assertRaises(tts_engine.TtsError):
                tts_engine.kokoro_language(voice)


if __name__ == "__main__":
    unittest.main()


class GroupingEngine(FakeEngine):
    """Synthesizes a group as one request, like Kokoro with timings."""

    supports_grouped_synthesis = True

    def __init__(self, *, unavailable=False, silent_member=None):
        super().__init__()
        self.groups = []
        self.unavailable = unavailable
        self.silent_member = silent_member

    def synthesize_group_to_wavs(self, texts, speed, output_paths, cancel_event, timeout_seconds):
        self.groups.append(list(texts))
        if self.unavailable:
            raise tts_engine.GroupSynthesisUnavailable("no timings")
        for text, path in zip(texts, output_paths):
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(FORMAT.sample_rate)
                output.writeframes(bytes(2000) if text == self.silent_member else fake_speech(text))
        return FORMAT


DIALOGUE = '"Ready?" Mara asked.\n\n"Nearly," said Theo.\n\n"Then go."'


class GroupedSynthesisTests(unittest.TestCase):
    def test_a_group_is_one_request_and_yields_one_chunk_per_unit(self):
        plan = make_plan(DIALOGUE, separate_paragraphs=True)
        self.assertEqual(len({unit.synthesis_group for unit in plan.units}), 1)
        engine = GroupingEngine()
        chunks = read_all(SynthesisStream(engine, plan))
        self.assertEqual(engine.groups, [[unit.spoken_text for unit in plan.units]])
        self.assertEqual(engine.calls, [])
        self.assertEqual([chunk.unit_id for chunk in chunks], [unit.id for unit in plan.units])

    def test_engines_without_grouping_and_unavailable_groups_go_unit_by_unit(self):
        plan = make_plan(DIALOGUE, separate_paragraphs=True)
        plain = FakeEngine()
        read_all(SynthesisStream(plain, plan))
        self.assertEqual(len(plain.calls), 3)
        fallback = GroupingEngine(unavailable=True)
        chunks = read_all(SynthesisStream(fallback, plan))
        self.assertEqual((len(fallback.groups), len(fallback.calls), len(chunks)), (1, 3, 3))

    def test_a_member_that_fails_validation_is_made_again_on_its_own(self):
        plan = make_plan(DIALOGUE, separate_paragraphs=True)
        engine = GroupingEngine(silent_member=plan.units[1].spoken_text)
        chunks = read_all(SynthesisStream(engine, plan))
        self.assertEqual([text for text, _ in engine.calls], [plan.units[1].spoken_text])
        self.assertEqual([chunk.synthesis_attempts for chunk in chunks], [1, 2, 1])

    def test_grouped_audio_is_cached_under_its_group(self):
        plan = make_plan(DIALOGUE, separate_paragraphs=True)
        with tempfile.TemporaryDirectory() as temp:
            read_all(SynthesisStream(GroupingEngine(), plan, cache_dir=Path(temp)))
            again = GroupingEngine()
            chunks = read_all(SynthesisStream(again, plan, cache_dir=Path(temp)))
            self.assertTrue(all(chunk.cached for chunk in chunks))
            self.assertEqual(again.groups, [])
            # The same text synthesized alone is not the grouped audio.
            alone = read_all(SynthesisStream(FakeEngine(), plan, cache_dir=Path(temp)))
            self.assertFalse(any(chunk.cached for chunk in alone))


class TimingTests(unittest.TestCase):
    Timing = __import__("collections").namedtuple("Timing", "phoneme start end")

    def setUp(self):
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class Timing:
            phoneme: str
            start: float
            end: float

        self.Timing = Timing

    def tone(self, seconds):
        return (0.3 * np.sin(2 * np.pi * 200 * np.arange(round(24000 * seconds)) / 24000)).astype(np.float32)

    def test_pauses_after_marks_are_topped_up_to_their_own_length(self):
        rate = 24000
        audio = np.concatenate([self.tone(0.5), np.zeros(rate // 10, np.float32), self.tone(0.5),
                                np.zeros(rate // 10, np.float32), self.tone(0.5)])
        T = self.Timing
        timings = [T("a", 0.0, 0.5), T("?", 0.5, 0.55), T("b", 0.6, 1.1), T(".", 1.1, 1.15), T("c", 1.2, 1.7)]
        out, moved = tts_engine.top_up_mark_pauses(audio, timings, rate, {"?": 0.35, ".": 0.25})
        from audio_processing import analyze_speech

        pauses = analyze_speech(out, rate).pauses_ms
        self.assertEqual(len(pauses), 2)
        self.assertAlmostEqual(pauses[0], 350, delta=20)
        self.assertAlmostEqual(pauses[1], 250, delta=20)
        # Later timings move with the inserted silence.
        self.assertAlmostEqual(moved[2].start - timings[2].start, 0.25, delta=0.02)
        self.assertAlmostEqual(moved[4].start - timings[4].start, 0.40, delta=0.03)
        # A pause already long enough is left alone.
        same, unmoved = tts_engine.top_up_mark_pauses(audio, timings, rate, {"?": 0.05})
        self.assertEqual(len(same), len(audio))

    def test_group_cuts_fall_in_the_silence_between_units(self):
        T = self.Timing
        rate = 24000
        # Speech 0-0.4 s, silence 0.4-0.8 s, speech 0.8-1.2 s; the timings put
        # the second unit's onset 60 ms late, as the real model does.
        audio = np.concatenate([self.tone(0.4), np.zeros(round(rate * 0.4), np.float32), self.tone(0.4)])
        timings = [T("h", 0.0, 0.2), T("i", 0.2, 0.35), T(".", 0.35, 0.5), T(" ", 0.5, 0.7), T("j", 0.86, 1.0), T(".", 1.0, 1.2)]
        cuts = tts_engine._group_cut_samples(timings, [3, 2], audio, rate)
        self.assertEqual(len(cuts), 1)
        self.assertAlmostEqual(cuts[0] / rate, 0.6, delta=0.03)
        # Timings that do not match the units, or no silence: no cut.
        self.assertIsNone(tts_engine._group_cut_samples(timings, [3, 3], audio, rate))
        self.assertIsNone(tts_engine._group_cut_samples(timings, [3, 2], self.tone(1.2), rate))


class EngineSettingsTests(unittest.TestCase):
    def test_settings_are_validated_per_engine(self):
        tts_engine.PiperSettings(length_scale=1.2, noise_scale=0.3, noise_w=0.5)
        for kwargs in ({"length_scale": 3}, {"noise_scale": -0.1}, {"noise_w": 1.5}):
            with self.assertRaises(ValueError):
                tts_engine.PiperSettings(**kwargs)
        for kwargs in ({"sentence_pause_s": 2}, {"clause_pause_s": -1}, {"sentence_pauses": "slow"}, {"joins": "stream"}, {"grouping": "on"}):
            with self.assertRaises(ValueError):
                tts_engine.KokoroSettings(**kwargs)
        table = tts_engine.KokoroSettings(sentence_pauses="punctuation").sentence_pause_table()
        self.assertAlmostEqual(table["?"], 0.35)
        self.assertAlmostEqual(table["!"], 0.30)

    def test_piper_controls_come_from_the_voice_config(self):
        controls = {c.name: c for c in tts_engine.piper_controls({"inference": {"length_scale": 1.1, "noise_scale": 0.5, "noise_w": 0.6}})}
        self.assertEqual(set(controls), {"length_scale", "noise_scale", "noise_w", "sentence_pauses"})
        self.assertEqual(controls["length_scale"].default, 1.1)
        multi = {"num_speakers": 3, "speaker_id_map": {"alice": 0, "bob": 2}}
        self.assertEqual(tts_engine.piper_controls(multi)[-1].choices, ("alice", "bob"))
        self.assertEqual(tts_engine.resolve_piper_speaker(multi, "bob"), 2)
        self.assertEqual(tts_engine.resolve_piper_speaker(multi, "1"), 1)
        self.assertIsNone(tts_engine.resolve_piper_speaker({}, None))
        for config, speaker in (({}, "0"), (multi, "carol"), (multi, "3")):
            with self.assertRaises(TtsError):
                tts_engine.resolve_piper_speaker(config, speaker)

    def test_piper_settings_reach_the_worker_and_the_cache_key(self):
        sent = {}

        class FakeClient:
            def synthesize(self, request_id, text, speed, variation, output_path, **kwargs):
                sent.update(kwargs)
                with wave.open(str(output_path), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2)
                    output.setframerate(22050)
                    output.writeframes(b"\1\0" * 100)
                return {"sample_rate": 22050, "channels": 1, "sample_width_bytes": 2}

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model = root / "en_US-john-medium.onnx"
            model.write_bytes(b"model")
            (root / "en_US-john-medium.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}}), encoding="utf-8")
            with patch.dict(tts_engine.PINNED_PIPER_VOICES, clear=True):
                default = PiperEngine(model, variation="more")
                tuned = PiperEngine(model, variation="more", settings=tts_engine.PiperSettings(length_scale=1.1, noise_w=0.3))
                with self.assertRaises(TtsError):
                    PiperEngine(model, settings=tts_engine.PiperSettings(speaker="1"))
            tuned._get_worker = lambda cancel_event: FakeClient()
            tuned.synthesize_to_wav("Hello.", 1.0, root / "out.wav", threading.Event(), 5)
        # The explicit noise_w replaces the preset's; noise_scale keeps it.
        self.assertEqual((sent["noise_scale"], sent["noise_w"], sent["length_scale"]), (0.75, 0.3, 1.1))
        self.assertNotEqual(default.cache_identity, tuned.cache_identity)
        self.assertEqual({c.name for c in tuned.capabilities.controls}, {"length_scale", "noise_scale", "noise_w", "sentence_pauses"})


class KokoroSessionTests(unittest.TestCase):
    """Kokoro's ONNX session is built with the memory pattern off (Phase 10)."""

    def test_session_is_built_without_the_memory_pattern(self):
        import onnxruntime

        made = {}

        class FakeKokoro:
            @classmethod
            def from_session(cls, session, voices_path):
                made["session"], made["voices"] = session, voices_path
                return "kokoro"

        def fake_session(path, sess_options=None, providers=None):
            made["path"], made["options"], made["providers"] = path, sess_options, providers
            return "session"

        with patch.object(onnxruntime, "InferenceSession", fake_session):
            loaded, session = tts_engine._load_kokoro(FakeKokoro, Path("/m/kokoro.onnx"), Path("/m/voices.bin"))
        self.assertEqual(loaded, "kokoro")
        self.assertIs(made["session"], session)
        self.assertEqual((made["path"], session._session, made["voices"]), ("/m/kokoro.onnx", "session", "/m/voices.bin"))
        self.assertFalse(made["options"].enable_mem_pattern)
        # The CPU arena stays on: off, Kokoro used more memory, not less.
        self.assertTrue(made["options"].enable_cpu_mem_arena)
        self.assertTrue(made["providers"])

    def test_an_older_kokoro_onnx_uses_its_own_loader(self):
        class OldKokoro:
            def __init__(self, model, voices):
                self.args = (model, voices)

        loaded, session = tts_engine._load_kokoro(OldKokoro, Path("/m/a.onnx"), Path("/m/b.bin"))
        self.assertEqual(loaded.args, ("/m/a.onnx", "/m/b.bin"))
        self.assertIsNone(session)

    def test_a_running_inference_sees_the_terminate_flag(self):
        import time

        class SlowSession:
            _model_path = "/m/kokoro.onnx"

            def run(self, output_names, inputs, run_options=None):
                # Like ONNX Runtime: stop between nodes once terminate is set.
                for _ in range(500):
                    if run_options is not None and run_options.terminate:
                        raise RuntimeError("Exiting due to terminate flag being set to true.")
                    time.sleep(0.01)
                return ["audio"]

        session = tts_engine._CancellableSession(SlowSession())
        self.assertEqual(session._model_path, "/m/kokoro.onnx")
        outcome = {}

        def infer():
            started = time.monotonic()
            try:
                session.run(None, {})
            except RuntimeError as exc:
                outcome["error"] = str(exc)
            outcome["seconds"] = time.monotonic() - started

        thread = threading.Thread(target=infer)
        thread.start()
        time.sleep(0.05)
        session.terminate()
        thread.join(2)
        self.assertIn("terminate", outcome["error"])
        self.assertLess(outcome["seconds"], 1.0)
        # The next request runs with fresh options.
        session.rearm()
        self.assertEqual(session.run(None, {}), ["audio"])
