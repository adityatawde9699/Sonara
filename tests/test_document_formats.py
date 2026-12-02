"""Unit tests for native TXT, DOCX, and EPUB document format extractors."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from document import (
    extract_txt_document,
    extract_docx_document,
    extract_epub_document,
    MAX_DOCUMENT_BYTES,
)


def create_minimal_docx(paragraphs: list[tuple[str, str | None]] = None, tables: list[list[list[str]]] = None) -> bytes:
    """Helper to generate a structurally valid in-memory DOCX file."""
    if paragraphs is None:
        paragraphs = [("Introduction", "Heading1"), ("This is the body paragraph.", None)]
    
    body_xml_parts = []
    for text, style in paragraphs:
        style_xml = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body_xml_parts.append(
            f'<w:p>{style_xml}<w:r><w:t>{text}</w:t></w:r></w:p>'
        )
    
    if tables:
        for table in tables:
            rows_xml = []
            for row in table:
                cells_xml = []
                for cell_text in row:
                    cells_xml.append(
                        f'<w:tc><w:p><w:r><w:t>{cell_text}</w:t></w:r></w:p></w:tc>'
                    )
                rows_xml.append(f'<w:tr>{"".join(cells_xml)}</w:tr>')
            body_xml_parts.append(f'<w:tbl>{"".join(rows_xml)}</w:tbl>')

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">\n'
        f'<w:body>{"".join(body_xml_parts)}</w:body>\n'
        '</w:document>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
    return buf.getvalue()


def create_minimal_epub(chapters: list[tuple[str, str]] = None) -> bytes:
    """Helper to generate a structurally valid in-memory EPUB file."""
    if chapters is None:
        chapters = [
            ("ch1.xhtml", "<h1>Chapter 1</h1><p>Welcome to Sonara.</p>"),
            ("ch2.xhtml", "<h2>Chapter 2</h2><p>Here is another passage.</p>"),
        ]

    container_xml = (
        '<?xml version="1.0"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '  <rootfiles>\n'
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        '  </rootfiles>\n'
        '</container>'
    )

    manifest_items = []
    spine_items = []
    for i, (filename, _) in enumerate(chapters):
        item_id = f"item_{i}"
        manifest_items.append(f'<item id="{item_id}" href="{filename}" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="{item_id}"/>')

    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">\n'
        '  <manifest>\n'
        f'    {"".join(manifest_items)}\n'
        '  </manifest>\n'
        '  <spine>\n'
        f'    {"".join(spine_items)}\n'
        '  </spine>\n'
        '</package>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", opf_xml)
        for filename, content in chapters:
            html = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml">\n'
                f'<body>{content}</body>\n'
                '</html>'
            )
            zf.writestr(f"OEBPS/{filename}", html)
    return buf.getvalue()


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx_from_xml(body: str, **parts: str) -> bytes:
    """A DOCX whose document body (and optional word/<part>.xml files) are given as raw XML."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", f'<w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>')
        for name, xml in parts.items():
            zf.writestr(f"word/{name}.xml", xml)
    return buf.getvalue()


def para(text: str, run_props: str = "") -> str:
    return f"<w:p><w:r>{run_props}<w:t>{text}</w:t></w:r></w:p>"


class DocumentFormatsTests(unittest.TestCase):
    def test_txt_extraction_utf8(self):
        with tempfile.TemporaryDirectory() as temp:
            txt_path = Path(temp) / "sample.txt"
            txt_path.write_text(
                "# Title of Document\n\n"
                "First paragraph describing Sonara reading system.\n\n"
                "- Item 1\n"
                "- Item 2\n\n"
                "> A memorable quote from the text.\n",
                encoding="utf-8",
            )
            doc = extract_txt_document(txt_path)
            self.assertEqual(doc.source_name, "sample.txt")
            self.assertEqual(len(doc.blocks), 4)
            self.assertEqual(doc.blocks[0].kind, "heading")
            self.assertEqual(doc.blocks[0].text, "# Title of Document")
            self.assertEqual(doc.blocks[1].kind, "paragraph")
            self.assertEqual(doc.blocks[2].kind, "list_item")
            self.assertEqual(doc.blocks[3].kind, "quote")
            self.assertEqual(doc.page_count, 1)
            self.assertGreater(len(doc.source_sha256), 0)

    def test_txt_extraction_latin1_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            txt_path = Path(temp) / "french.txt"
            txt_path.write_bytes("Bienvenue au café, c'est délicieux.\n\nDeuxième paragraphe.".encode("latin-1"))
            doc = extract_txt_document(txt_path)
            self.assertIn("café", doc.text)
            self.assertEqual(len(doc.blocks), 2)

    def test_txt_empty_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            txt_path = Path(temp) / "empty.txt"
            txt_path.write_text("   \n\n  \n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "No readable text"):
                extract_txt_document(txt_path)

    def test_docx_extraction_valid(self):
        data = create_minimal_docx(
            paragraphs=[
                ("Header Title", "Heading1"),
                ("First body paragraph with detailed speech text.", None),
            ],
            tables=[
                [["Cell A1", "Cell B1"], ["Cell A2", "Cell B2"]]
            ]
        )
        with tempfile.TemporaryDirectory() as temp:
            docx_path = Path(temp) / "test.docx"
            docx_path.write_bytes(data)
            doc = extract_docx_document(docx_path)
            self.assertEqual(doc.source_name, "test.docx")
            self.assertEqual(len(doc.blocks), 4)  # 2 paragraphs + 2 table rows
            self.assertEqual(doc.blocks[0].kind, "heading")
            self.assertEqual(doc.blocks[0].text, "Header Title")
            self.assertEqual(doc.blocks[1].kind, "paragraph")
            self.assertIn("Cell A1 | Cell B1", doc.blocks[2].text)
            self.assertIn("Cell A2 | Cell B2", doc.blocks[3].text)

    def test_docx_heading_levels_are_recorded(self):
        data = create_minimal_docx(
            paragraphs=[
                ("Report", "Title"),
                ("A subtitle", "Subtitle"),
                ("Methods", "Heading2"),
                ("Sampling", "Heading3"),
                ("Body text.", None),
            ]
        )
        with tempfile.TemporaryDirectory() as temp:
            docx_path = Path(temp) / "levels.docx"
            docx_path.write_bytes(data)
            doc = extract_docx_document(docx_path)
            self.assertEqual(
                [block.kind_source for block in doc.blocks[:4]],
                ["docx_heading_style_1", "docx_heading_style_2", "docx_heading_style_2", "docx_heading_style_3"],
            )
            self.assertEqual(doc.blocks[4].kind, "paragraph")

    def test_docx_invalid_zip_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            docx_path = Path(temp) / "corrupt.docx"
            docx_path.write_bytes(b"not a valid zip file")
            with self.assertRaisesRegex(ValueError, "not a valid DOCX zip archive"):
                extract_docx_document(docx_path)

    def test_docx_rejects_oversized_expanded_xml_member(self):
        data = create_minimal_docx([("x" * 4096, None)])
        with tempfile.TemporaryDirectory() as temp:
            docx_path = Path(temp) / "expanded.docx"
            docx_path.write_bytes(data)
            with patch("document.MAX_ARCHIVE_MEMBER_BYTES", 1024):
                with self.assertRaisesRegex(ValueError, "Archive member exceeds"):
                    extract_docx_document(docx_path)

    def test_epub_extraction_valid(self):
        data = create_minimal_epub([
            ("chapter_one.xhtml", "<h1>Introduction</h1><p>Audiobook synthesis begins here.</p>"),
            ("chapter_two.xhtml", "<h2>Controls</h2><p>Seek, pause, and adjust speed.</p>"),
        ])
        with tempfile.TemporaryDirectory() as temp:
            epub_path = Path(temp) / "book.epub"
            epub_path.write_bytes(data)
            doc = extract_epub_document(epub_path)
            self.assertEqual(doc.source_name, "book.epub")
            self.assertEqual(len(doc.blocks), 4)
            self.assertEqual(doc.blocks[0].kind, "heading")
            self.assertEqual(doc.blocks[0].text, "Introduction")
            self.assertEqual(doc.blocks[1].text, "Audiobook synthesis begins here.")
            self.assertEqual(doc.blocks[2].kind, "heading")
            self.assertEqual(doc.blocks[2].text, "Controls")
            self.assertEqual(doc.blocks[3].text, "Seek, pause, and adjust speed.")

    def test_epub_missing_container_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip")
        with tempfile.TemporaryDirectory() as temp:
            epub_path = Path(temp) / "bad.epub"
            epub_path.write_bytes(buf.getvalue())
            with self.assertRaisesRegex(ValueError, "missing META-INF/container.xml"):
                extract_epub_document(epub_path)

    def test_epub_rejects_expanded_chapter_over_member_limit(self):
        data = create_minimal_epub([("chapter.xhtml", "<p>" + ("x" * 4096) + "</p>")])
        with tempfile.TemporaryDirectory() as temp:
            epub_path = Path(temp) / "expanded.epub"
            epub_path.write_bytes(data)
            with patch("document.MAX_ARCHIVE_MEMBER_BYTES", 1024):
                with self.assertRaisesRegex(ValueError, "Archive member exceeds"):
                    extract_epub_document(epub_path)

    def test_epub_rejects_cumulative_chapter_expansion_over_limit(self):
        data = create_minimal_epub([
            ("one.xhtml", "<p>" + ("a" * 700) + "</p>"),
            ("two.xhtml", "<p>" + ("b" * 700) + "</p>"),
        ])
        with tempfile.TemporaryDirectory() as temp:
            epub_path = Path(temp) / "expanded.epub"
            epub_path.write_bytes(data)
            with patch("document.MAX_ARCHIVE_MEMBER_BYTES", 4096), patch(
                "document.MAX_ARCHIVE_TEXT_BYTES", 1500
            ):
                with self.assertRaisesRegex(ValueError, "Archive text exceeds"):
                    extract_epub_document(epub_path)

    def test_docx_rejects_archive_with_excessive_entry_count(self):
        data = create_minimal_docx()
        with tempfile.TemporaryDirectory() as temp:
            docx_path = Path(temp) / "many-entries.docx"
            docx_path.write_bytes(data)
            with patch("document.MAX_ARCHIVE_ENTRIES", 1):
                with self.assertRaisesRegex(ValueError, "more than 1 entries"):
                    extract_docx_document(docx_path)


class ParserGapTests(unittest.TestCase):
    def _docx(self, data: bytes):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "doc.docx"
            path.write_bytes(data)
            return extract_docx_document(path)

    def _epub(self, html: str):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "book.epub"
            path.write_bytes(create_minimal_epub([("ch1.xhtml", html)]))
            return extract_epub_document(path)

    def _txt(self, text: str, name: str = "notes.txt"):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / name
            path.write_text(text, encoding="utf-8")
            return extract_txt_document(path)

    def test_docx_content_controls_are_read_and_hidden_text_is_not(self):
        body = (
            para("Before.")
            + f"<w:sdt><w:sdtContent>{para('Inside a content control.')}</w:sdtContent></w:sdt>"
            + para("Secret note.", "<w:rPr><w:vanish/></w:rPr>")
            + para("Shown despite vanish off.", '<w:rPr><w:vanish w:val="0"/></w:rPr>')
        )
        doc = self._docx(docx_from_xml(body))
        self.assertEqual([block.text for block in doc.blocks],
                         ["Before.", "Inside a content control.", "Shown despite vanish off."])

    def test_docx_footnotes_follow_the_body_without_separators(self):
        footnotes = (
            f'<w:footnotes xmlns:w="{W_NS}">'
            f'<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>----</w:t></w:r></w:p></w:footnote>'
            f'<w:footnote w:id="1">{para("A cited source.")}</w:footnote>'
            "</w:footnotes>"
        )
        doc = self._docx(docx_from_xml(para("Body text."), footnotes=footnotes))
        self.assertEqual([(block.text, block.kind) for block in doc.blocks],
                         [("Body text.", "paragraph"), ("A cited source.", "footnote")])

    def test_docx_nested_table_is_read_once(self):
        inner = "<w:tbl><w:tr><w:tc>" + para("inner") + "</w:tc></w:tr></w:tbl>"
        outer = "<w:tbl><w:tr><w:tc>" + para("outer") + inner + "</w:tc><w:tc>" + para("next") + "</w:tc></w:tr></w:tbl>"
        doc = self._docx(docx_from_xml(outer))
        self.assertEqual([block.text for block in doc.blocks], ["outer inner | next"])

    def test_docx_entity_expansion_is_rejected(self):
        bomb = (
            '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa">'
            + "".join(f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">' for i in range(8))
            + f']><w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>&i;</w:t></w:r></w:p></w:body></w:document>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", bomb)
        with self.assertRaisesRegex(ValueError, "Malformed DOCX XML"):
            self._docx(buf.getvalue())

    def test_epub_skips_scripts_styles_and_head_and_marks_footnotes(self):
        html = (
            "<style>p { color: red }</style><script>var secret = 1;</script>"
            "<p>Real text.</p><p>Word<ruby>漢<rt>kan</rt></ruby>.</p>"
            '<aside epub:type="footnote"><p>A note.</p></aside><p>After.</p>'
        )
        doc = self._epub(html)
        self.assertEqual([(block.text, block.kind) for block in doc.blocks],
                         [("Real text.", "paragraph"), ("Word漢.", "paragraph"), ("A note.", "footnote"), ("After.", "paragraph")])

    def test_txt_headings_need_real_evidence(self):
        doc = self._txt(
            "INTRODUCTION\n\nRelated Work\n\n2.1 Method details\n\n"
            "- Buy milk\n\nsee you soon\n\nRegards,\n\nA closing sentence."
        )
        self.assertEqual([(block.text, block.kind) for block in doc.blocks], [
            ("INTRODUCTION", "heading"),
            ("Related Work", "heading"),
            ("2.1 Method details", "heading"),
            ("- Buy milk", "list_item"),
            ("see you soon", "paragraph"),
            ("Regards,", "paragraph"),
            ("A closing sentence.", "paragraph"),
        ])

    def test_markdown_setext_heading_and_extractor(self):
        doc = self._txt("Title\n=====\n\nBody.", name="notes.md")
        self.assertEqual(doc.blocks[0].kind, "heading")
        self.assertEqual(doc.extractor, "Native Markdown reader")
        self.assertEqual(self._txt("Body.").extractor, "Native TXT reader")

    def test_markdown_blocks_follow_markdown_structure_without_markup(self):
        doc = self._txt(
            "# The Elements of Style\n"
            "William Strunk Jr., 1918\n\n"
            "## Rules ##\n"
            "Thus write:\n"
            "- Charles's friend\n"
            "* Burns's poems\n"
            "+ the witch's **malice**\n"
            "  continued on the next line\n\n"
            "1. First [step](https://example.com)\n"
            "2) Second `step`\n\n"
            "> A quote that\n"
            "> runs on.\n\n"
            "Underlined\n"
            "----------\n\n"
            "| Name | Value |\n|---|---:|\n| a | b |\n\n"
            "***\n\n"
            "```\n# not a heading\n```\n"
            "Escaped \\*stars\\* and snake_case stay.\n",
            name="style.md",
        )
        self.assertEqual([(block.text, block.kind, block.kind_source) for block in doc.blocks], [
            ("The Elements of Style", "heading", "md_heading_1"),
            # A title-cased line is a heading only if Markdown says so.
            ("William Strunk Jr., 1918", "paragraph", "md_paragraph"),
            ("Rules", "heading", "md_heading_2"),
            ("Thus write:", "paragraph", "md_paragraph"),
            ("Charles's friend", "list_item", "md_list_marker"),
            ("Burns's poems", "list_item", "md_list_marker"),
            ("the witch's malice\ncontinued on the next line", "list_item", "md_list_marker"),
            ("1. First step", "list_item", "md_ordered_list"),
            ("2) Second step", "list_item", "md_ordered_list"),
            ("A quote that\nruns on.", "quote", "md_quote"),
            ("Underlined", "heading", "md_heading_2"),
            ("Name | Value", "paragraph", "md_table_row"),
            ("a | b", "paragraph", "md_table_row"),
            ("# not a heading", "paragraph", "md_code"),
            ("Escaped *stars* and snake_case stay.", "paragraph", "md_paragraph"),
        ])
        self.assertEqual(doc.extractor_version, "2.0")

    def test_markdown_without_text_is_rejected(self):
        with self.assertRaises(ValueError):
            self._txt("---\n\n***\n", name="empty.md")

    def test_plain_text_keeps_its_paragraph_rules(self):
        doc = self._txt("# Not markup in a text file\nstill the same paragraph")
        self.assertEqual(len(doc.blocks), 1)
        self.assertEqual(doc.blocks[0].text, "# Not markup in a text file\nstill the same paragraph")


if __name__ == "__main__":
    unittest.main()
