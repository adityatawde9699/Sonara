"""Block-aware passages and the citations built from an answer."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import llm_client
from llm_client import LlmConfig, citations_for, cited_passage_numbers, rpc_handler
from retrieval import chunk_blocks


def block(block_id, text, page=1):
    return {"id": block_id, "text": text, "source": {"page": page}}


def rebuilt(passage, blocks):
    by_id = {b["id"]: b["text"] for b in blocks}
    return "\n\n".join(by_id[piece.block_id][piece.start:piece.end] for piece in passage.pieces)


class ChunkBlocksTests(unittest.TestCase):
    def test_every_passage_is_exact_slices_of_its_blocks(self):
        long = " ".join(f"Sentence {n} says something about the archive." for n in range(80))
        blocks = [block("b0", "Heading"), block("b1", "  A short paragraph.  "), block("b2", long, 2), block("b3", "Tail.", 3)]
        passages = chunk_blocks(blocks, max_chars=400)
        self.assertGreater(len(passages), 3)
        for passage in passages:
            self.assertEqual(passage.text, rebuilt(passage, blocks))
            self.assertLessEqual(len(passage.text), 400)
        # Short blocks merge; trimming drops the outer whitespace.
        self.assertEqual(passages[0].text, "Heading\n\nA short paragraph.")
        self.assertEqual(passages[0].pieces[1].start, 2)
        self.assertEqual(passages[0].page, 1)
        # A split block stays on its own page, and breaks at sentence ends.
        self.assertEqual(passages[1].page, 2)
        self.assertTrue(passages[1].text.endswith("archive."))

    def test_a_sentence_longer_than_the_limit_is_split_at_words(self):
        words = " ".join(["word"] * 300)
        passages = chunk_blocks([block("b0", words)], max_chars=100)
        self.assertTrue(all(len(p.text) <= 100 for p in passages))
        self.assertEqual(" ".join(p.text for p in passages), words)

    def test_malformed_blocks_are_skipped(self):
        passages = chunk_blocks([{"id": 3, "text": "x"}, {"id": "b1"}, block("b2", "Kept", page=0)])
        self.assertEqual([p.text for p in passages], ["Kept"])
        self.assertIsNone(passages[0].page)


class CitationTests(unittest.TestCase):
    def setUp(self):
        self.blocks = [block(f"b{n}", f"Paragraph {n} text.", page=n + 1) for n in range(3)]
        self.passages = chunk_blocks(self.blocks, max_chars=20)

    def test_labels_in_their_common_forms(self):
        answer = "Yes [Passage 2]. Also [Passages 1, 3] and [passage 2 and 1]."
        self.assertEqual(cited_passage_numbers(answer), [2, 1, 3])

    def test_only_passages_that_were_sent_are_cited(self):
        citations = citations_for("See [Passage 1] and [Passage 3] and [Passage 9].", self.passages, sent=[0, 1])
        self.assertEqual([c["passageIndex"] for c in citations], [0])
        self.assertEqual(citations[0]["page"], 1)
        self.assertEqual(citations[0]["spans"], [{"blockId": "b0", "start": 0, "end": 17}])
        self.assertEqual(citations[0]["excerpt"], "Paragraph 0 text.")

    def test_chat_with_a_session_directory_returns_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "extracted_document.json").write_text(json.dumps({"extractor": "Native DOCX reader", "blocks": self.blocks}))
            with mock.patch.object(llm_client, "chat_completion", return_value="It is in [Passage 2].") as chat:
                result = rpc_handler({"action": "chat", "config": {"provider": "ollama"}, "question": "Where?", "document": tmp})
        self.assertTrue(result["ok"])
        self.assertEqual(result["answer"], "It is in [Passage 2].")
        self.assertEqual(len(result["citations"]), 1)
        self.assertEqual(result["citations"][0]["pageLabel"], "section")
        prompt = chat.call_args.args[1][-1]["content"]
        self.assertIn("[Passage 2]\nParagraph 1 text.", prompt)

    def test_a_missing_session_document_is_an_error_not_an_empty_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = rpc_handler({"action": "chat", "config": {"provider": "ollama"}, "question": "Q", "document": tmp})
        self.assertFalse(result["ok"])
        self.assertIn("no extracted document", result["error"])


class EmbeddingCacheNameTests(unittest.TestCase):
    def test_cache_files_are_named_by_document_and_still_pruned(self):
        from retrieval import VectorIndex, is_cache_file_name, prune_cache

        sha = "d" * 64
        with tempfile.TemporaryDirectory() as tmp:
            VectorIndex.build(["one", "two"], lambda text: [1.0, 0.0], cache_dir=Path(tmp), cache_key="m", document_sha=sha)
            VectorIndex.build(["three"], lambda text: [0.0, 1.0], cache_dir=Path(tmp), cache_key="m")
            VectorIndex.build(["four"], lambda text: [0.0, 1.0], cache_dir=Path(tmp), cache_key="m", document_sha="../x")
            names = sorted(path.stem for path in Path(tmp).glob("*.json"))
            self.assertEqual(len(names), 3)
            self.assertEqual(sum(name.startswith(sha + "-") for name in names), 1)
            self.assertTrue(all(is_cache_file_name(name) for name in names))
            self.assertFalse(is_cache_file_name("notes"))
            self.assertEqual(prune_cache(Path(tmp), 1), 3)


class SummaryCitationTests(unittest.TestCase):
    def test_a_short_document_summary_cites_its_passages(self):
        blocks = [block(f"b{n}", f"Point number {n} of the report.", page=n + 1) for n in range(3)]
        passages = chunk_blocks(blocks)
        with mock.patch.object(llm_client, "chat_completion", return_value="Key point [Passage 3].") as chat:
            result = llm_client.summarize_with_citations(LlmConfig(provider="ollama"), passages, page_label="page")
        prompt = chat.call_args.args[1][-1]["content"]
        self.assertIn("[Passage 1]\nPoint number 0", prompt)
        self.assertIn("Cite the passages", prompt)
        self.assertEqual([c["page"] for c in result["citations"]], [3])

    def test_a_long_summary_keeps_labels_through_the_sections(self):
        # Pages of about 1,000 characters each, far over the 6,000 budget.
        blocks = [block(f"b{n}", ("Fact %d. " % n) * 140, page=n + 1) for n in range(40)]
        passages = chunk_blocks(blocks)
        prompts = []

        def reply(_config, messages, **_kwargs):
            prompts.append(messages[-1]["content"])
            if messages[-1]["content"].startswith("This is section"):
                first = re.search(r"\[Passage (\d+)\]", messages[-1]["content"]).group(1)
                return f"A section point [Passage {first}]."
            return "Overall [Passage 1] and [Passage 40] and [Passage 2]."

        with mock.patch.object(llm_client, "chat_completion", side_effect=reply):
            result = llm_client.summarize_with_citations(LlmConfig(provider="ollama"), passages, clock=lambda: 0.0)
        self.assertGreater(len(prompts), 2)
        self.assertIn("Keep the [Passage n] label", prompts[0])
        self.assertIn("[Passage 1]", prompts[-1])
        cited = [c["passageIndex"] for c in result["citations"]]
        # Passages 1 and 40 are in sections that were summarised; passage 2
        # sits in the first window too, so all three were sent.
        self.assertIn(0, cited)
        self.assertIn(39, cited)
        self.assertIn("Summary based on", result["summary"])

    def test_summarizing_given_text_has_no_citations(self):
        with mock.patch.object(llm_client, "chat_completion", return_value="Plain."):
            result = rpc_handler({"action": "summarize", "config": {"provider": "ollama"}, "text": "Some text.", "mode": "explain_passage"})
        self.assertEqual(result, {"ok": True, "summary": "Plain.", "citations": []})


if __name__ == "__main__":
    unittest.main()
