"""Fixed evaluation corpus for the narration quality pipeline (ROADMAP Phase 11).

Every Phase 11 change is compared against a baseline made from these
passages, so they must not change silently: ``CORPUS_VERSION`` is a hash of
the texts and is recorded with every measurement. Add a passage rather than
editing one, and record a new baseline when you do.

The passages are written for Sonara and may be redistributed with it. Each
targets something the plan names: headings, lists, dialogue, hesitation,
numbers, names, sentence types and long narration. They are Markdown, read by
the same extractor as a user's ``.md`` file, so headings and list items
become real blocks.
"""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path

from document import Document, extract_txt_document


@dataclass(frozen=True)
class CorpusPassage:
    name: str
    category: str
    markdown: str


NARRATION_CORPUS: tuple[CorpusPassage, ...] = (
    CorpusPassage(
        "heading-and-paragraph",
        "headings",
        "# Chapter Four: The Northern Survey\n\n"
        "The survey team left the coast in early spring. They carried enough food for six weeks, "
        "a radio that rarely worked, and maps drawn by people who had never seen the valley.\n",
    ),
    CorpusPassage(
        "list",
        "lists",
        "Before the first field day, each volunteer needs three things:\n\n"
        "- a signed safety form;\n"
        "- waterproof boots that have been worn in;\n"
        "- the emergency number, saved in their phone.\n",
    ),
    CorpusPassage(
        "dialogue",
        "dialogue",
        "\"Are the samples labelled?\" Mara asked.\n\n"
        "\"Most of them,\" said Theo. \"The last crate is still in the truck.\"\n\n"
        "She looked at the sky. \"Then we bring it in before the rain does.\"\n",
    ),
    CorpusPassage(
        "hesitation",
        "hesitation",
        "\"I... I didn't know you were here,\" she said quietly. "
        "He waited — one breath, then another — before he answered. "
        "\"Well, I suppose... I suppose I should have knocked.\"\n",
    ),
    CorpusPassage(
        "numbers-and-units",
        "numbers",
        "The trial enrolled 412 patients between 2019 and 2023. Median follow-up was 18.5 months, "
        "and the dose was 40 mg twice a day. Costs rose from $1,250 to $3,400 per patient, see Fig. 3 on pp. 10–12.\n",
    ),
    CorpusPassage(
        "names",
        "names",
        "Siobhan Nguyen met Joaquín Okonkwo at the Reykjavík workshop. "
        "Later that year, Aoife Kowalczyk and Dr. Ishaan Chaudhary joined them in Wrocław.\n",
    ),
    CorpusPassage(
        "questions-and-exclamations",
        "sentence types",
        "Why did the response rate fall in the second year? Nobody expected it. "
        "Was it the new dosing schedule? Was it the weather? The answer, when it came, was simple! "
        "Half the reminder letters had never been sent.\n",
    ),
    CorpusPassage(
        "long-narration",
        "narration",
        "The station had been empty for eleven years when the first lights came back on. "
        "Nobody in the village could say who had paid for the repairs. "
        "Some said a mining company wanted the old rail line; others said the government had simply forgotten to cancel a contract. "
        "Either way, every morning at seven, a single carriage stopped at the platform, waited for exactly one minute, "
        "and left again with its doors still open. For a long time, nobody got on.\n",
    ),
)

CORPUS_VERSION = hashlib.sha256(
    "\0".join(f"{passage.name}\0{passage.markdown}" for passage in NARRATION_CORPUS).encode("utf-8")
).hexdigest()[:16]


def corpus_document(passage: CorpusPassage) -> Document:
    """Extract one passage exactly as a user's Markdown file would be."""
    with tempfile.TemporaryDirectory(prefix="sonara-corpus-") as directory:
        path = Path(directory) / f"{passage.name}.md"
        path.write_text(passage.markdown, encoding="utf-8")
        return extract_txt_document(path)
