import unittest

from word_timing import ENGINE, ESTIMATE, estimate, from_engine, piper_word_samples, source_words, unit_timings


class EstimateTests(unittest.TestCase):
    def test_words_cover_the_speech_in_order(self):
        text = "Hello there, world. Next sentence"
        timings = estimate(text, 3.0)
        self.assertEqual([text[a:b] for a, b, _, _ in timings], ["Hello", "there,", "world.", "Next", "sentence"])
        starts = [t0 for _, _, t0, _ in timings]
        self.assertEqual(starts, sorted(starts))
        self.assertAlmostEqual(timings[0][2], 0.015)
        self.assertAlmostEqual(timings[-1][3], 2.96)
        for _, _, t0, t1 in timings:
            self.assertLess(t0, t1)

    def test_punctuation_adds_a_pause(self):
        plain = estimate("aaaa bbbb cccc", 3.0)
        paused = estimate("aaaa. bbbb cccc", 3.0)
        gap_plain = plain[1][2] - plain[0][3]
        gap_paused = paused[1][2] - paused[0][3]
        self.assertGreater(gap_paused, gap_plain * 3)

    def test_long_words_and_numbers_take_longer(self):
        timings = estimate("a extraordinary 2024", 3.0)
        lengths = [t1 - t0 for _, _, t0, t1 in timings]
        self.assertLess(lengths[0], lengths[1])
        self.assertGreater(lengths[2], lengths[0] * 4)

    def test_nothing_to_time(self):
        self.assertEqual(estimate("   ", 2.0), [])
        self.assertEqual(estimate("word", 0.0), [])


class EngineTests(unittest.TestCase):
    def test_engine_times_are_used_when_they_map_one_to_one(self):
        timings, kind = unit_timings("Hi there.", "Hi there.", 100, 1.0, [[0.1, 0.3], [0.35, 0.9]])
        self.assertEqual(kind, ENGINE)
        self.assertEqual(timings, [[100, 102, 0.1, 0.3], [103, 109, 0.35, 0.9]])

    def test_engine_words_run_together_are_shared_out(self):
        # espeak reads "as it is" as one word.
        text = "lights up as it is spoken."
        # Sounds as Piper counts them: lˈaɪts, ʌp, æzɪtɪz, spˈoʊkən.
        groups = [[0.0, 0.3, 5], [0.35, 0.45, 2], [0.5, 0.9, 6], [0.95, 1.3, 7]]
        timings, kind = unit_timings(text, text, 0, 1.4, groups)
        self.assertEqual(kind, ENGINE)
        by_word = {text[a:b]: (t0, t1) for a, b, t0, t1 in timings}
        self.assertEqual(by_word["up"], (0.35, 0.45))
        self.assertEqual(by_word["as"][0], 0.5)
        self.assertLess(by_word["as"][1], by_word["it"][0])
        self.assertEqual(by_word["is"][1], 0.9)
        self.assertEqual(by_word["spoken."], (0.95, 1.3))

    def test_one_source_word_read_as_several(self):
        # "two thousand twenty four"
        groups = [[0, 0.2, 2], [0.3, 0.5, 3], [0.55, 0.9, 7], [0.95, 1.2, 5], [1.25, 1.5, 3], [1.6, 1.8, 2]]
        timings, kind = unit_timings("In 2024 it", "In 2024 it", 0, 2.0, groups)
        self.assertEqual(kind, ENGINE)
        self.assertEqual([t[2:] for t in timings], [[0.0, 0.2], [0.3, 1.5], [1.6, 1.8]])

    def test_respelled_words_are_matched_as_spoken(self):
        groups = [[0.0, 0.4, 6], [0.5, 0.7, 3]]
        timings, kind = unit_timings("Dr. Rao", "Doctor Rao", 10, 1.0, groups)
        self.assertEqual(kind, ENGINE)
        self.assertEqual(timings, [[10, 13, 0.0, 0.4], [14, 17, 0.5, 0.7]])

    def test_a_respelled_run_spans_what_replaced_it(self):
        groups = [[0.0, 0.2, 2], [0.3, 0.5, 3], [0.55, 0.9, 7], [1.0, 1.3, 4]]
        timings, kind = unit_timings("See e.g. this", "See for example this", 0, 1.5, groups)
        self.assertEqual(kind, ENGINE)
        self.assertEqual([t[2:] for t in timings], [[0.0, 0.2], [0.3, 0.9], [1.0, 1.3]])

    def test_an_unread_source_word_gets_no_time(self):
        timings, _ = unit_timings("Result [12] holds", "Result holds", 0, 1.0, [[0.0, 0.4, 6], [0.5, 0.9, 5]])
        self.assertEqual(timings[1], [7, 11, 0.4, 0.4])

    def test_no_engine_times_or_no_match_falls_back_to_the_estimate(self):
        _, kind = unit_timings("Two words", "Two words", 0, 1.0, None)
        self.assertEqual(kind, ESTIMATE)
        many = " ".join(["word"] * 20)
        _, kind = unit_timings(many, many, 0, 5.0, [[0, 1, 3], [1, 2, 3]])
        self.assertEqual(kind, ESTIMATE)

    def test_unordered_engine_times_are_refused(self):
        self.assertIsNone(from_engine("a b", [[0.5, 0.6], [0.1, 0.2]], 1.0))
        self.assertEqual(from_engine("a b", [[0, 0.4], [0.5, 9.0]], 1.0)[1][3], 1.0)

    def test_piper_alignments_split_at_spaces(self):
        alignments = [("^", 100), ("h", 10), ("i", 20), (",", 30), (" ", 40), ("j", 10), ("o", 10), ("$", 50)]
        # Punctuation joins the word it follows; only letters count as sounds.
        self.assertEqual(piper_word_samples(alignments), [(100, 160, 2), (200, 220, 2)])
        self.assertEqual(len(piper_word_samples(alignments)), len(source_words("hi, jo")))


if __name__ == "__main__":
    unittest.main()
