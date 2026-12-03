import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from audio_processing import (
    DEFAULT_FINISH,
    analyze_speech,
    apply_fades,
    finish_wav,
    integrated_loudness_lufs,
    k_weight,
    match_level,
    speech_level_dbfs,
    speech_loudness_lufs,
    trim_silence,
    validate_speech,
)

RATE = 22050


def tone(ms: int, amplitude: float = 0.3) -> np.ndarray:
    return (amplitude * np.sin(2 * np.pi * 200 * np.arange(RATE * ms // 1000) / RATE)).astype(np.float32)


def silence(ms: int) -> np.ndarray:
    return np.zeros(RATE * ms // 1000, dtype=np.float32)


class TrimTests(unittest.TestCase):
    def test_edges_are_cut_to_the_configured_pads(self):
        samples = np.concatenate([silence(250), tone(400), silence(300)])
        trimmed = trim_silence(samples, RATE)
        expected_ms = 400 + DEFAULT_FINISH.lead_pad_ms + DEFAULT_FINISH.trail_pad_ms
        self.assertAlmostEqual(1000 * len(trimmed) / RATE, expected_ms, delta=12)

    def test_quiet_tail_within_range_of_the_peak_is_kept(self):
        # A soft word ending 30 dB under the peak is speech, not silence.
        samples = np.concatenate([tone(300), tone(200, 0.3 * 10 ** (-30 / 20)), silence(300)])
        self.assertGreater(1000 * len(trim_silence(samples, RATE)) / RATE, 500)

    def test_silent_and_empty_chunks_are_left_alone(self):
        quiet = silence(100)
        self.assertIs(trim_silence(quiet, RATE), quiet)
        self.assertEqual(len(trim_silence(np.zeros(0, dtype=np.float32), RATE)), 0)


class LevelTests(unittest.TestCase):
    def test_gated_level_ignores_silence(self):
        speech = tone(500)
        with_gaps = np.concatenate([silence(1000), speech, silence(1000)])
        self.assertAlmostEqual(speech_level_dbfs(with_gaps, RATE), speech_level_dbfs(speech, RATE), delta=0.5)
        self.assertIsNone(speech_level_dbfs(silence(200), RATE))

    def test_voices_at_different_levels_end_at_the_same_level(self):
        loud, _ = match_level(tone(500, 0.4), RATE)
        soft, gain = match_level(tone(500, 0.1), RATE)
        self.assertGreater(gain, 0)
        self.assertAlmostEqual(speech_loudness_lufs(loud, RATE), DEFAULT_FINISH.target_loudness_lufs, delta=0.2)
        self.assertAlmostEqual(speech_loudness_lufs(soft, RATE), DEFAULT_FINISH.target_loudness_lufs, delta=0.2)

    def test_matching_is_by_loudness_not_rms(self):
        # Equal RMS, but the ear (and K-weighting) hears 3 kHz as louder
        # than 200 Hz, so the bright tone ends up at a lower RMS.
        bright = (0.1 * np.sin(2 * np.pi * 3000 * np.arange(RATE // 2) / RATE)).astype(np.float32)
        dull, _ = match_level(tone(500, 0.1), RATE)
        bright, _ = match_level(bright, RATE)
        self.assertAlmostEqual(speech_loudness_lufs(dull, RATE), speech_loudness_lufs(bright, RATE), delta=0.1)
        self.assertGreater(speech_level_dbfs(dull, RATE) - speech_level_dbfs(bright, RATE), 2.5)

    def test_gain_respects_the_peak_ceiling_and_the_gain_limit(self):
        # A sparse click train has a low RMS but high peaks.
        clicks = silence(500)
        clicks[::2000] = 0.9
        boosted, _ = match_level(clicks, RATE)
        self.assertLessEqual(float(np.max(np.abs(boosted))), 10 ** (DEFAULT_FINISH.peak_ceiling_dbfs / 20) + 1e-4)
        _, gain = match_level(tone(500, 0.001), RATE)
        self.assertLessEqual(gain, DEFAULT_FINISH.max_gain_db)


class LoudnessTests(unittest.TestCase):
    def sine(self, frequency: float, rate: int, seconds: float = 5.0, amplitude: float = 1.0) -> np.ndarray:
        return amplitude * np.sin(2 * np.pi * frequency * np.arange(round(rate * seconds)) / rate)

    def test_reference_tone_reads_as_bs1770_requires(self):
        # BS.1770-4: a 997 Hz sine at 0 dBFS in one channel reads -3.01 LUFS.
        self.assertAlmostEqual(integrated_loudness_lufs(self.sine(997, 48000), 48000), -3.01, delta=0.01)
        # -20 dBFS reads 20 LU lower, at the sample rates the engines use.
        for rate in (22050, 24000):
            reading = integrated_loudness_lufs(self.sine(997, rate, amplitude=0.1), rate)
            self.assertAlmostEqual(reading, -23.01, delta=0.1, msg=rate)

    def test_k_weighting_shapes_the_spectrum(self):
        def gain_db(frequency: float) -> float:
            x = self.sine(frequency, 48000, 1.0)
            y = k_weight(x, 48000)[4800:-4800]
            return 10 * np.log10(np.mean(y**2) / np.mean(x[4800:-4800] ** 2))

        self.assertAlmostEqual(gain_db(1000), 0.7, delta=0.2)
        self.assertAlmostEqual(gain_db(10000), 4.0, delta=0.2)
        self.assertLess(gain_db(20), -8.0)

    def test_gates_ignore_silence_and_short_or_silent_input(self):
        speech = self.sine(500, RATE, 10.0, 0.1)
        padded = np.concatenate([np.zeros(RATE * 5), speech, np.zeros(RATE * 5)])
        # Silent blocks are gated out; the few 400 ms blocks that straddle
        # the tone's edges are not, as the standard specifies.
        self.assertAlmostEqual(integrated_loudness_lufs(padded, RATE), integrated_loudness_lufs(speech, RATE), delta=0.3)
        self.assertAlmostEqual(speech_loudness_lufs(padded, RATE), speech_loudness_lufs(speech, RATE), delta=0.1)
        self.assertIsNone(integrated_loudness_lufs(speech[: RATE // 4], RATE))
        self.assertIsNotNone(speech_loudness_lufs(speech[: RATE // 4], RATE))
        self.assertIsNone(integrated_loudness_lufs(np.zeros(RATE), RATE))
        self.assertIsNone(speech_loudness_lufs(np.zeros(RATE), RATE))
        self.assertIsNone(speech_loudness_lufs(np.zeros(0), RATE))


class FadeAndFileTests(unittest.TestCase):
    def test_fades_start_and_end_at_zero(self):
        faded = apply_fades(np.full(RATE // 10, 0.5, dtype=np.float32), RATE)
        self.assertEqual(faded[0], 0)
        self.assertLess(abs(faded[-1]), 1e-3)
        self.assertAlmostEqual(float(faded[len(faded) // 2]), 0.5)

    def test_finish_wav_rewrites_the_file_in_place(self):
        samples = np.concatenate([silence(300), tone(400, 0.1), silence(300)])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chunk.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(RATE)
                output.writeframes((samples * 32767).astype("<i2").tobytes())
            gain = finish_wav(path)
            with wave.open(str(path), "rb") as finished:
                frames = finished.getnframes()
                result = np.frombuffer(finished.readframes(frames), dtype="<i2").astype(np.float32) / 32768
            self.assertEqual(sorted(item.name for item in Path(directory).iterdir()), ["chunk.wav"])
        self.assertGreater(gain, 0)
        self.assertLess(frames / RATE, 0.5)
        self.assertAlmostEqual(speech_loudness_lufs(result, RATE), DEFAULT_FINISH.target_loudness_lufs, delta=0.3)

    def test_finish_wav_rejects_stereo(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stereo.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(RATE)
                output.writeframes(b"\0\0\0\0" * 10)
            with self.assertRaises(ValueError):
                finish_wav(path)


if __name__ == "__main__":
    unittest.main()


class AnalysisAndValidationTests(unittest.TestCase):
    def codes(self, samples, text, speed=1.0):
        return [issue.code for issue in validate_speech(analyze_speech(samples, RATE), text, speed)]

    def test_pauses_between_speech_are_measured_and_short_dips_are_not(self):
        samples = np.concatenate([silence(100), tone(600), silence(50), tone(400), silence(300), tone(500), silence(200)])
        stats = analyze_speech(samples, RATE)
        # The 50 ms dip is a closure inside a word; edge silence is not a pause.
        self.assertEqual(len(stats.pauses_ms), 1)
        self.assertAlmostEqual(stats.pauses_ms[0], 300, delta=20)
        self.assertAlmostEqual(stats.speech_seconds, 1.55, delta=0.03)
        self.assertAlmostEqual(stats.duration_seconds, 2.15, delta=0.001)

    def test_normal_speech_has_no_issues(self):
        samples = np.concatenate([tone(1500), silence(250), tone(1500)])
        self.assertEqual(self.codes(samples, "The trial enrolled four hundred twelve patients in total."), [])

    def test_missing_speech_is_fatal_unless_the_text_has_nothing_to_say(self):
        issues = validate_speech(analyze_speech(silence(500), RATE), "Three words here.")
        self.assertEqual([(issue.code, issue.fatal) for issue in issues], [("silent", True)])
        # A table separator row has no phonemes and is meant to be silent.
        self.assertEqual(self.codes(silence(100), "| --- | --- |"), [])
        self.assertEqual(self.codes(np.zeros(0, dtype=np.float32), "..."), [])

    def test_audio_far_too_short_for_its_words_is_truncated(self):
        text = "one two three four five six seven eight nine ten eleven twelve"
        self.assertEqual(self.codes(tone(500), text), ["truncated"])
        # The same audio is plausible for a sentence a quarter as long, and
        # the limit scales with the speed setting.
        self.assertEqual(self.codes(tone(500), "one two three four"), [])
        self.assertEqual(self.codes(tone(1200), text, speed=2.0), [])

    def test_stalls_and_clipping_are_reported_as_non_fatal(self):
        stalled = np.concatenate([tone(1000), silence(3500), tone(1000)])
        clipped = np.clip(tone(2000, amplitude=1.5), -1.0, 1.0)
        for samples, code in ((stalled, "long_silence"), (clipped, "clipped")):
            with self.subTest(code=code):
                issues = validate_speech(analyze_speech(samples, RATE), "A short sentence of speech.")
                self.assertEqual([(issue.code, issue.fatal) for issue in issues], [(code, False)])
