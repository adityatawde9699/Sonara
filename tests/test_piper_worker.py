import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from piper_worker import (
    PIPER_SENTENCE_PAUSE_MS,
    _sentence_end,
    _sentence_pause_ms,
    _sentence_pauses,
    _write_sentences_with_pauses,
)

RATE = 22050


def sentence(speech_ms: int, lead_ms: int = 0, trail_ms: int = 0) -> bytes:
    """A tone burst with optional built-in silence, like a Piper sentence chunk."""
    tone = 0.3 * np.sin(2 * np.pi * 220 * np.arange(RATE * speech_ms // 1000) / RATE)
    samples = np.concatenate([np.zeros(RATE * lead_ms // 1000), tone, np.zeros(RATE * trail_ms // 1000)])
    return (samples * 32767).astype("<i2").tobytes()


class PiperAlignmentTests(unittest.TestCase):
    def test_word_samples_account_for_trimming_and_pauses(self):
        lead = RATE * 100 // 1000
        speech = RATE * 300 // 1000
        half = speech // 2
        align = lambda: [SimpleNamespace(phoneme="^", num_samples=lead), SimpleNamespace(phoneme="a", num_samples=half),
                         SimpleNamespace(phoneme=" ", num_samples=0), SimpleNamespace(phoneme="b", num_samples=speech - half),
                         SimpleNamespace(phoneme="$", num_samples=0)]

        class AlignedVoice:
            config = SimpleNamespace(sample_rate=RATE)

            def synthesize(self, text, *, syn_config, include_alignments=False):
                assert include_alignments
                for _ in range(2):
                    yield SimpleNamespace(audio_int16_bytes=sentence(300, 100, 0), phoneme_alignments=align())

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "speech.wav"
            with wave.open(str(path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(RATE)
                words = _write_sentences_with_pauses(AlignedVoice(), "a b. a b.", wav_file, object(), 200, alignments=True)
                frames = wav_file.tell()
        self.assertEqual(len(words), 4)
        # The 100 ms lead is trimmed to the 15 ms pad.
        self.assertAlmostEqual(words[0][0] / RATE, 0.015, delta=0.011)
        self.assertEqual(words[1][0] - words[0][0], half)
        # The second sentence starts after the first and the 200 ms pause.
        self.assertGreater(words[2][0], words[1][1] + RATE * 200 // 1000)
        self.assertLessEqual(words[3][1], frames)

    def test_voices_without_alignments_report_none(self):
        class PlainVoice:
            config = SimpleNamespace(sample_rate=RATE)

            def synthesize(self, text, *, syn_config, include_alignments=False):
                yield SimpleNamespace(audio_int16_bytes=sentence(300), phoneme_alignments=None)

        with tempfile.TemporaryDirectory() as directory, wave.open(str(Path(directory) / "s.wav"), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(RATE)
            self.assertIsNone(_write_sentences_with_pauses(PlainVoice(), "a", wav_file, object(), alignments=True))


class PiperSentencePauseTests(unittest.TestCase):
    def _voice(self, chunks):
        class FakeVoice:
            config = SimpleNamespace(sample_rate=RATE)

            def synthesize(self, text, *, syn_config):
                yield from (SimpleNamespace(audio_int16_bytes=chunk) for chunk in chunks)

        return FakeVoice()

    def _render(self, chunks, **kwargs) -> np.ndarray:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "speech.wav"
            with wave.open(str(path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(RATE)
                _write_sentences_with_pauses(self._voice(chunks), "First. Second.", wav_file, object(), **kwargs)
            with wave.open(str(path), "rb") as wav_file:
                return np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")

    @staticmethod
    def _silent_runs_ms(samples: np.ndarray) -> list[float]:
        quiet = np.abs(samples) < 30
        runs, length = [], 0
        for value in quiet:
            if value:
                length += 1
            elif length:
                runs.append(length)
                length = 0
        if length:
            runs.append(length)
        return [1000 * run / RATE for run in runs]

    def test_built_in_silence_is_trimmed_so_the_planned_pause_is_the_gap(self):
        # Voices differ: one leaves 200 ms of trailing silence, one leaves none.
        padded = self._render([sentence(300, 40, 200), sentence(300, 60, 150)])
        tight = self._render([sentence(300), sentence(300)])
        gap = max(self._silent_runs_ms(padded))
        # Pause plus the trailing and leading pads (40 + 15 ms) and up to one
        # 10 ms analysis frame each; untrimmed it would be about 460 ms.
        self.assertGreaterEqual(gap, PIPER_SENTENCE_PAUSE_MS)
        self.assertLessEqual(gap, PIPER_SENTENCE_PAUSE_MS + 80)
        # Without trimming the two voices would differ by about 260 ms here.
        self.assertLess(abs(gap - max(self._silent_runs_ms(tight))), 80)

    def test_no_pause_after_the_last_sentence_and_custom_pause_length(self):
        single = self._render([sentence(200, 0, 300)])
        # Trailing built-in silence is cut to the trail pad, not kept at 300 ms.
        self.assertLess(len(single), RATE * 0.26)
        two = self._render([sentence(200), sentence(200)], pause_ms=500)
        self.assertGreaterEqual(max(self._silent_runs_ms(two)), 500)
        self.assertEqual(two[0], 0)  # faded in, no click at the chunk edge

    def test_sentence_pause_is_validated(self):
        self.assertEqual(_sentence_pause_ms(None), PIPER_SENTENCE_PAUSE_MS)
        self.assertEqual(_sentence_pause_ms(230), 230)
        for value in (-1, 5000, True, "200", float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _sentence_pause_ms(value)


if __name__ == "__main__":
    unittest.main()


MODEL = Path(__file__).resolve().parents[1] / "models" / "piper" / "en_US-ryan-medium.onnx"


@unittest.skipUnless(MODEL.is_file(), "the bundled Piper voice is not downloaded")
class VoiceLoadingTests(unittest.TestCase):
    def test_the_voice_is_loaded_without_the_memory_pattern(self):
        from piper_worker import _load_voice

        voice = _load_voice(MODEL, None)
        self.assertFalse(voice.session.get_session_options().enable_mem_pattern)
        self.assertEqual(voice.config.sample_rate, 22050)
        audio = b"".join(chunk.audio_int16_bytes for chunk in voice.synthesize("A short test."))
        self.assertGreater(len(audio), 22050 // 2)


class PunctuationPauseTests(unittest.TestCase):
    _render = PiperSentencePauseTests._render
    _silent_runs_ms = staticmethod(PiperSentencePauseTests._silent_runs_ms)

    def _voice(self, chunks):
        class FakeVoice:
            config = SimpleNamespace(sample_rate=RATE)

            def synthesize(self, text, *, syn_config):
                yield from (SimpleNamespace(audio_int16_bytes=audio, phonemes=list(phonemes)) for audio, phonemes in chunks)

        return FakeVoice()

    def test_each_gap_follows_the_previous_sentence_end(self):
        table = {"": 150, ".": 200, "?": 600, "!": 400}
        chunks = [(sentence(300), "wˈaɪ?"), (sentence(300), "jˈɛs!"), (sentence(300), "ɔːl ɹˈaɪt."), (sentence(300), "fˈaɪn")]
        gaps = [gap for gap in self._silent_runs_ms(self._render(chunks, pause_ms=table)) if gap > 100]
        # Each gap is its pause plus the trailing and leading pads (about 55 ms).
        self.assertEqual(len(gaps), 3)
        for gap, pause in zip(gaps, (600, 400, 200)):
            self.assertGreaterEqual(gap, pause)
            self.assertLessEqual(gap, pause + 80)

    def test_sentence_end_reads_the_final_phoneme(self):
        chunk = lambda phonemes: SimpleNamespace(phonemes=list(phonemes))
        self.assertEqual(_sentence_end(chunk("wˈaɪ?")), "?")
        self.assertEqual(_sentence_end(chunk("stˈɑːp! ")), "!")
        self.assertEqual(_sentence_end(chunk("fˈaɪn")), "")
        self.assertEqual(_sentence_end(SimpleNamespace()), "")

    def test_pause_table_is_validated(self):
        self.assertIsNone(_sentence_pauses(None))
        self.assertEqual(_sentence_pauses({"": 200, "?": 280}), {"": 200, "?": 280})
        for value in ({}, {"?": 280}, {"": 200, ",": 100}, {"": 5000}, [200], {"": "200"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _sentence_pauses(value)


class WorkerSettingsTests(unittest.TestCase):
    def test_length_scale_defaults_to_the_voice_and_is_bounded(self):
        from piper_worker import _length_scale

        self.assertEqual(_length_scale(SimpleNamespace(length_scale=1.2), None), 1.2)
        self.assertEqual(_length_scale(SimpleNamespace(length_scale=1.2), 0.9), 0.9)
        for bad in (0.1, 3, "1", True, float("nan")):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                _length_scale(SimpleNamespace(length_scale=1.0), bad)

    def test_speaker_must_belong_to_a_multi_speaker_voice(self):
        from piper_worker import _speaker_id

        self.assertIsNone(_speaker_id(SimpleNamespace(num_speakers=1), None))
        self.assertEqual(_speaker_id(SimpleNamespace(num_speakers=4), 3), 3)
        for config, value in ((SimpleNamespace(num_speakers=1), 0), (SimpleNamespace(num_speakers=4), 4), (SimpleNamespace(num_speakers=4), "1")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _speaker_id(config, value)

    def test_a_malformed_request_line_is_answered_and_the_worker_keeps_serving(self):
        import io
        import json
        import sys
        from unittest.mock import patch

        import piper_worker

        class FakeVoice:
            config = SimpleNamespace(sample_rate=RATE, speaker_id_map={}, length_scale=1.0, num_speakers=1,
                                     noise_scale=0.667, noise_w_scale=0.8)

            def synthesize(self, text, *, syn_config, include_alignments=False):
                yield SimpleNamespace(audio_int16_bytes=sentence(200), phonemes=list("hˈɛloʊ."))

        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "voice.onnx.json"
            config.write_text("{}", encoding="utf-8")
            output = Path(temp) / "out.wav"
            lines = "not json\n[1, 2]\n" + json.dumps({"id": "ok", "text": "Hello.", "speed": 1.0, "output_path": str(output)}) + "\n"
            sent = []
            with patch.object(piper_worker, "_load_voice", return_value=FakeVoice()), \
                    patch.object(piper_worker, "_send", side_effect=sent.append), \
                    patch.object(sys, "argv", ["piper_worker.py", str(Path(temp) / "voice.onnx"), str(config)]), \
                    patch.object(sys, "stdin", io.StringIO(lines)):
                self.assertEqual(piper_worker.main(), 0)
        self.assertEqual(sent[0]["type"], "ready")
        self.assertEqual([message.get("ok") for message in sent[1:]], [False, False, True])
