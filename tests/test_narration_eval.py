import tempfile
import unittest
from pathlib import Path

from listening_eval import Condition, create_listening_pack, punctuation_pause_condition
from narration import build_narration_plan
from narration_corpus import CORPUS_VERSION, NARRATION_CORPUS, corpus_document
from narration_eval import EvalCondition, format_summary, measure_condition

try:
    from test_listening_eval import ToneEngine
except ModuleNotFoundError:  # pragma: no cover - module path when run from repo root
    from tests.test_listening_eval import ToneEngine


class CorpusTests(unittest.TestCase):
    def test_corpus_covers_the_phase_11_categories(self):
        categories = {passage.category for passage in NARRATION_CORPUS}
        for required in ("dialogue", "hesitation", "lists", "headings", "numbers", "names"):
            self.assertIn(required, categories)
        self.assertEqual(len({passage.name for passage in NARRATION_CORPUS}), len(NARRATION_CORPUS))

    def test_passages_are_read_like_user_markdown(self):
        kinds = {
            passage.name: {block.kind for block in corpus_document(passage).blocks}
            for passage in NARRATION_CORPUS
        }
        self.assertIn("heading", kinds["heading-and-paragraph"])
        self.assertIn("list_item", kinds["list"])
        for passage in NARRATION_CORPUS:
            plan = build_narration_plan(corpus_document(passage), voice="en_US-john-medium")
            self.assertTrue(plan.units, passage.name)

    def test_the_version_names_the_texts(self):
        # Changing a passage changes the version, so baselines cannot be mixed up.
        self.assertRegex(CORPUS_VERSION, r"^[0-9a-f]{16}$")


class MeasurementTests(unittest.TestCase):
    def test_every_passage_is_measured_without_failures(self):
        condition = EvalCondition("tone", "tone", "tone", "en_US", lambda: ToneEngine(22050, 3000), text_engine="piper")
        result = measure_condition(condition, takes=2)
        summary = result["summary"]
        self.assertEqual(summary["clips"], 2 * len(NARRATION_CORPUS))
        self.assertEqual((summary["failed_clips"], summary["retried_units"]), (0, 0))
        # A steady tone at 0.4 s per word speaks 2.5 words per second.
        self.assertAlmostEqual(summary["words_per_speech_second"]["mean"], 2.5, delta=0.3)
        # Planned pauses between passages show up as pauses.
        self.assertGreater(summary["pauses_ms"]["count"], 0)
        # Identical takes do not differ.
        self.assertEqual(summary["max_take_duration_spread_seconds"], 0.0)
        self.assertIn("| tone |", format_summary([result]))


class ListeningPackOptionTests(unittest.TestCase):
    def test_pack_can_use_the_narration_corpus(self):
        conditions = [
            Condition("piper:voice_default", "piper", "en_US-ryan-medium", "voice_default", "en_US",
                      lambda: ToneEngine(22050, 900)),
            Condition("piper:punctuation_pauses", "piper", "en_US-ryan-medium", "voice_default", "en_US",
                      lambda: ToneEngine(22050, 1800)),
        ]
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            metadata = create_listening_pack(
                "en_US-ryan-medium", output, output, conditions=conditions, seed=3, corpus="narration",
            )
        self.assertEqual(metadata["rating_count"], 2 * len(NARRATION_CORPUS))
        self.assertEqual(metadata["corpus"], f"narration:{CORPUS_VERSION}")
        with self.assertRaises(ValueError):
            create_listening_pack("en_US-ryan-medium", output, output, conditions=conditions, corpus="poems")

    def test_pause_arm_needs_an_installed_voice(self):
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(FileNotFoundError):
            punctuation_pause_condition("en_US-ryan-medium", Path(temp))


if __name__ == "__main__":
    unittest.main()
