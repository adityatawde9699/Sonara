import contextlib
import io
import json
from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sonara
from document import ExtractionNote, parse_bbox_layout


BBOX_LAYOUT = '''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><body><doc><page width="612" height="792"><flow>
<block xMin="72" yMin="43" xMax="220" yMax="55"><line xMin="72" yMin="43" xMax="220" yMax="55"><word xMin="72" yMin="43" xMax="110" yMax="55">A</word><word xMin="114" yMin="43" xMax="220" yMax="55">paragraph.</word></line></block>
</flow></page></doc></body></html>'''


class FakeProcess:
    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self):
        return self.returncode

    def kill(self):
        self.returncode = -9


class ExtractTests(unittest.TestCase):
    def test_missing_pdf_is_reported(self):
        with self.assertRaisesRegex(sonara.SonaraError, "does not exist"):
            sonara.extract_pdf(Path("missing.pdf"))

    @patch("sonara._pdftotext_version", return_value="test")
    @patch("sonara.subprocess.Popen")
    @patch("sonara.shutil.which", return_value="/usr/bin/pdftotext")
    def test_extracts_text_with_source_layout(self, _which, popen, _version):
        popen.return_value = FakeProcess(stdout=BBOX_LAYOUT.encode("utf-8"))
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "book.pdf"
            pdf.write_bytes(b"test pdf")
            document = sonara.extract_pdf_document(pdf)
            self.assertEqual(document.text, "A paragraph.")
            self.assertEqual(document.blocks[0].source.page, 1)
            self.assertEqual(document.blocks[0].source.x_min, 72)
            self.assertEqual(document.extractor_version, "test")
        self.assertIn("-bbox-layout", popen.call_args.args[0])

    @patch("sonara._pdftotext_version", return_value="test")
    @patch("sonara.subprocess.Popen")
    @patch("sonara.shutil.which", return_value="/usr/bin/pdftotext")
    def test_empty_pdf_reports_ocr_limit(self, _which, popen, _version):
        popen.return_value = FakeProcess(stdout=b'<html xmlns="http://www.w3.org/1999/xhtml"><body><doc><page width="612" height="792"/></doc></body></html>')
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "scan.pdf"
            pdf.write_bytes(b"test pdf")
            with patch("ocr.is_tesseract_available", return_value=False):
                with self.assertRaisesRegex(sonara.SonaraError, "No selectable text was found.*Tesseract OCR is not installed"):
                    sonara.extract_pdf(pdf)

    @patch("sonara._pdftotext_version", return_value="test")
    @patch("sonara.subprocess.Popen")
    @patch("sonara.shutil.which", return_value="/usr/bin/pdftotext")
    def test_poppler_failure_reports_stderr(self, _which, popen, _version):
        popen.return_value = FakeProcess(stderr=b"Syntax Error: damaged PDF", returncode=1)
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "damaged.pdf"
            pdf.write_bytes(b"not a PDF")
            with self.assertRaisesRegex(sonara.SonaraError, "damaged PDF"):
                sonara.extract_pdf(pdf)

    @patch("sonara.extract_pdf_document", side_effect=sonara.SonaraError("No selectable text was found"))
    def test_empty_extraction_does_not_create_output(self, _extract):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = type("Args", (), {
                "pdf": root / "empty.pdf",
                "output_dir": root / "output",
                "voice": "en_US-john-medium",
                "data_dir": root / "models",
                "piper": "piper",
                "pdftotext": "pdftotext",
            })()
            with self.assertRaisesRegex(sonara.SonaraError, "No selectable text"):
                sonara.read_document(args)
            self.assertFalse(args.output_dir.exists())

    def test_document_schema_serializes_stable_blocks(self):
        kwargs = dict(source_name="sample.pdf", source_sha256="a" * 64, extractor_version="test")
        first = parse_bbox_layout(BBOX_LAYOUT, **kwargs)
        second = parse_bbox_layout(BBOX_LAYOUT, **kwargs)
        self.assertEqual(first.schema_version, 1)
        self.assertEqual(first.blocks[0].id, second.blocks[0].id)
        self.assertEqual(first.to_dict()["blocks"][0]["source"]["page"], 1)
        self.assertIn('"schema_version": 1', first.to_json())

    def test_extraction_warnings_are_shown_by_cli_path(self):
        document = replace(
            parse_bbox_layout(
                BBOX_LAYOUT,
                source_name="sample.pdf",
                source_sha256="a" * 64,
                extractor_version="test",
            ),
            notes=(ExtractionNote("review", "Please review this page order.", page=1),),
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = type("Args", (), {
                "pdf": root / "sample.pdf",
                "output_dir": root / "output",
                "voice": "voice",
                "data_dir": root,
                "piper": "piper",
                "pdftotext": "pdftotext",
            })()
            stderr = StringIO()
            with patch("sonara.extract_pdf_document", return_value=document), patch(
                "sonara._piper_python_api_available", return_value=True
            ), patch(
                "sonara._synthesize_plan",
                return_value={"schema_version": 1, "document_source_sha256": document.source_sha256, "chunks": []},
            ) as synthesize_plan, redirect_stderr(stderr):
                sonara.read_document(args)
            self.assertIn("sonara: review: Please review this page order. (page 1)", stderr.getvalue())
            synthesize_plan.assert_called_once()

    @patch("sonara.PDF_EXTRACTION_TIMEOUT_SECONDS", 0)
    @patch("sonara._pdftotext_version", return_value="test")
    @patch("sonara.subprocess.Popen")
    @patch("sonara.shutil.which", return_value="/usr/bin/pdftotext")
    def test_extraction_timeout_is_actionable(self, _which, popen, _version):
        process = FakeProcess()
        process.returncode = None
        popen.return_value = process
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "slow.pdf"
            pdf.write_bytes(b"test pdf")
            with self.assertRaisesRegex(sonara.SonaraError, "exceeded 0 seconds"):
                sonara.extract_pdf_document(pdf)
        self.assertEqual(process.returncode, -9)

    @patch("sonara.MAX_BBOX_OUTPUT_BYTES", 8)
    @patch("sonara._pdftotext_version", return_value="test")
    @patch("sonara.subprocess.Popen")
    @patch("sonara.shutil.which", return_value="/usr/bin/pdftotext")
    def test_extraction_output_limit_is_actionable(self, _which, popen, _version):
        popen.return_value = FakeProcess(stdout=b"x" * 9)
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "large-output.pdf"
            pdf.write_bytes(b"test pdf")
            with self.assertRaisesRegex(sonara.SonaraError, "output exceeded the 0 MiB limit"):
                sonara.extract_pdf_document(pdf)

    def test_pdf_size_limit_prevents_external_processing(self):
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "large.pdf"
            with pdf.open("wb") as file:
                file.truncate(sonara.MAX_PDF_BYTES + 1)
            with patch("sonara.subprocess.Popen") as popen:
                with self.assertRaisesRegex(sonara.SonaraError, "100 MiB"):
                    sonara.extract_pdf_document(pdf)
            popen.assert_not_called()


class CliTests(unittest.TestCase):
    def test_cli_rejects_a_voice_name_that_is_a_path(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
            sonara.build_parser().parse_args(["read", "doc.pdf", "--voice", "../../etc/x", "--data-dir", "models"])
        self.assertIn("Invalid voice name", stderr.getvalue())
        with self.assertRaisesRegex(sonara.SonaraError, "Invalid voice name"):
            sonara.synthesize("Hello.", "../x", Path("models"), Path("out.wav"), "piper")

    def test_stale_chunk_cleanup_only_removes_manifest_owned_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_chunk = root / "chunks" / "old-doc" / "run" / "chunk-000000.wav"
            old_chunk.parent.mkdir(parents=True)
            old_chunk.write_bytes(b"generated")
            unrelated = root / "chunks" / "user-file.wav"
            unrelated.write_bytes(b"keep")
            outside = root.parent / f"{root.name}-outside.wav"
            outside.write_bytes(b"keep outside")
            try:
                sonara._cleanup_old_chunks(
                    root,
                    {"chunks": [
                        {"audio_file": "chunks/old-doc/run/chunk-000000.wav"},
                        {"audio_file": f"../../{outside.name}"},
                    ]},
                    {"chunks": []},
                )
                self.assertFalse(old_chunk.exists())
                self.assertTrue(unrelated.exists())
                self.assertTrue(outside.exists())
            finally:
                outside.unlink(missing_ok=True)

    def test_piper_help_describes_module_and_executable_fallback(self):
        parser = sonara.build_parser()
        read_parser = parser._subparsers._group_actions[0].choices["read"]
        help_text = read_parser.format_help()
        self.assertIn("persistent active-Python worker", help_text)
        self.assertIn("executable", help_text)

    def test_spoken_text_preview_is_bounded_and_does_not_synthesize(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            document = root / "sample.txt"
            document.write_text("e.g. 5 km/h. Published 2026-10-27; see [12, 14].", encoding="utf-8")
            args = sonara.build_parser().parse_args([
                "read", str(document), "--voice", "en_US-ryan-medium", "--data-dir", str(root),
                "--preview", "--expand-dates", "--expand-citations",
            ])
            preview = sonara.preview_document(args)

        self.assertEqual(preview["sourceName"], "sample.txt")
        self.assertEqual(preview["totalUnits"], 1)
        self.assertIn("five kilometers per hour", preview["units"][0]["spokenText"])
        self.assertIn("October twenty-seventh", preview["units"][0]["spokenText"])
        self.assertIn("2026-10-27", [change["matchedSourceText"] for change in preview["units"][0]["changes"]])

    def test_preview_shows_dictionary_entries_and_engine_specific_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            document = root / "sample.txt"
            document.write_text("Siobhan waited—one breath.", encoding="utf-8")
            dictionary = root / "pronunciations.json"
            dictionary.write_text(json.dumps({"version": 1, "entries": [
                {"id": "siobhan", "source": "Siobhan", "spoken": "shiv-AWN", "language": "en"},
                {"id": "unused", "source": "Okonkwo", "spoken": "oh-KONK-woh", "language": ""},
            ]}), encoding="utf-8")
            common = ["read", str(document), "--data-dir", str(root), "--preview", "--pronunciations", str(dictionary)]
            piper = sonara.preview_document(sonara.build_parser().parse_args([*common, "--voice", "en_US-ryan-medium"]))
            kokoro = sonara.preview_document(sonara.build_parser().parse_args([*common, "--voice", "af_heart", "--engine", "kokoro"]))
            dictionary.write_text("[]", encoding="utf-8")
            with self.assertRaises(sonara.SonaraError):
                sonara.preview_document(sonara.build_parser().parse_args([*common, "--voice", "en_US-ryan-medium"]))

        self.assertEqual(piper["units"][0]["spokenText"], "shiv-AWN waited — one breath.")
        self.assertEqual({(c["overrideId"], c["origin"]) for c in piper["units"][0]["changes"]},
                         {("dict:siobhan", "dictionary"), ("auto:piper:dash", "automatic")})
        self.assertEqual((kokoro["engine"], kokoro["language"]), ("kokoro", "en_US"))
        self.assertEqual(kokoro["units"][0]["spokenText"], "shiv-AWN waited—one breath.")

    def test_controls_lists_engine_specific_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "en_US-test-medium.onnx.json").write_text(json.dumps({"inference": {"noise_scale": 0.5}}), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(sonara.main(["controls", "--voice", "en_US-test-medium", "--data-dir", str(root)]), 0)
            piper = json.loads(output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(sonara.main(["controls", "--engine", "kokoro", "--voice", "af_heart"]), 0)
            kokoro = json.loads(output.getvalue())
        self.assertEqual([c["name"] for c in piper["controls"]], ["length_scale", "noise_scale", "noise_w", "sentence_pauses"])
        self.assertEqual(piper["controls"][1]["default"], 0.5)
        self.assertEqual([c["name"] for c in kokoro["controls"]], ["sentence_pause", "clause_pause", "sentence_pauses", "joins", "grouping"])

    def test_engine_settings_are_validated_before_synthesis(self):
        args = sonara.build_parser().parse_args([
            "read", "x.txt", "--voice", "en_US-ryan-medium", "--data-dir", ".", "--piper-noise-w", "1.5",
        ])
        with self.assertRaises(sonara.SonaraError):
            sonara._piper_settings(args)
        args = sonara.build_parser().parse_args([
            "read", "x.txt", "--voice", "af_heart", "--engine", "kokoro", "--data-dir", ".",
            "--kokoro-sentence-pause", "0.4", "--sentence-pauses", "punctuation", "--kokoro-joins", "continuous",
            "--kokoro-grouping", "on",
        ])
        settings = sonara._kokoro_settings(args)
        self.assertEqual((settings.sentence_pause_s, settings.clause_pause_s, settings.sentence_pauses, settings.joins, settings.grouping),
                         (0.4, 0.1, "punctuation", "continuous", True))
        # Grouping changes the audio, so it stays off until listeners prefer it.
        default = sonara._kokoro_settings(sonara.build_parser().parse_args(["read", "x.txt", "--voice", "af_heart", "--engine", "kokoro", "--data-dir", "."]))
        self.assertFalse(default.grouping)

    def test_large_documents_are_rejected_until_chunking_exists(self):
        with self.assertRaisesRegex(sonara.SonaraError, "100 KB"):
            sonara.synthesize("x" * 100_001, "voice", Path("models"), Path("out.wav"), "piper")

    def test_executable_override_uses_temporary_input_file_not_text_argv(self):
        text = "Sensitive document text stays out of process arguments."
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "voices"
            data_dir.mkdir()
            output = root / "speech.wav"
            captured = {}

            def run(command, **kwargs):
                captured["command"] = command
                captured["input_text"] = Path(command[command.index("--input-file") + 1]).read_text(encoding="utf-8")
                output.write_bytes(b"placeholder wav")
                return SimpleNamespace(returncode=0, stderr="")

            with patch("sonara.shutil.which", return_value="/usr/bin/custom-piper"), patch("sonara.subprocess.run", side_effect=run):
                sonara.synthesize(text, "voice", data_dir, output, "/usr/bin/custom-piper")
            self.assertEqual(captured["input_text"], text)
            self.assertNotIn(text, captured["command"])
            self.assertFalse(Path(captured["command"][captured["command"].index("--input-file") + 1]).exists())


if __name__ == "__main__":
    unittest.main()


class ManifestContractTests(unittest.TestCase):
    """The schema-2 manifest the desktop app reads while and after synthesizing."""

    def _run(self, root: Path, **kwargs):
        try:
            from test_tts_engine import FakeEngine, make_plan
        except ImportError:
            from tests.test_tts_engine import FakeEngine, make_plan

        class ClosableEngine(FakeEngine):
            def close(self):
                return None

        plan = make_plan("One.\n\nTwo.\n\nThree.", separate_paragraphs=True)
        written: list[dict] = []
        real_write = sonara._write_json_atomic
        real_append = sonara._append_json_line

        def record(path, value):
            if path.name == "audio_chunks.json":
                written.append(value)
            real_write(path, value)

        def follow(handle, value):
            real_append(handle, value)
            # What a reader of the log sees at this moment.
            written.append([json.loads(line) for line in Path(handle.name).read_text().splitlines()])

        with (
            patch.object(sonara, "PiperEngine", return_value=ClosableEngine()),
            patch.object(sonara, "_write_json_atomic", side_effect=record),
            patch.object(sonara, "_append_json_line", side_effect=follow),
        ):
            manifest = sonara._synthesize_plan(
                plan, "en_US-test-medium", root, root / "speech.wav", page_count=3, **kwargs
            )
        return plan, manifest, written

    def test_progressive_and_final_manifests_carry_counts_and_completion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, manifest, written = self._run(root, cache_dir=root / "cache", write_combined=False)
            total = len(plan.units)
            # The header, one line per passage, then the manifest once.
            self.assertEqual(len(written), total + 2)
            header = written[0][0]
            self.assertEqual(header["schema_version"], 2)
            self.assertFalse(header["complete"])
            self.assertEqual(header["total_units"], total)
            self.assertNotIn("chunks", header)
            for ready, log in enumerate(written[1:-1], start=1):
                self.assertEqual(len(log), ready + 1)
                self.assertEqual(log[-1]["sequence"], ready - 1)
                self.assertTrue((root / log[-1]["audio_file"]).is_file())
            self.assertEqual(manifest, written[-1])
            self.assertEqual(manifest["chunks"], written[-2][1:])
            self.assertFalse((root / sonara.PROGRESS_LOG).exists())
            self.assertTrue(manifest["complete"])
            self.assertEqual(manifest["completed_units"], total)
            self.assertEqual(manifest["page_count"], 3)
            self.assertTrue(all(chunk["unit_id"] for chunk in manifest["chunks"]))
            self.assertFalse((root / "speech.wav").exists())
            self.assertFalse(list(root.glob(".sonara-speech-*")))
            self.assertTrue(any((root / "cache").iterdir()))
            self.assertFalse((root / ".sonara-audio-cache").exists())
            for chunk in manifest["chunks"]:
                self.assertTrue((root / chunk["audio_file"]).is_file())

    def test_combined_audio_is_still_written_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, manifest, _ = self._run(root)
            self.assertTrue((root / "speech.wav").is_file())
            self.assertTrue((root / ".sonara-audio-cache").is_dir())
            self.assertTrue(manifest["complete"])


class CancellationTests(unittest.TestCase):
    def test_sigterm_unwinds_instead_of_killing_the_process(self):
        import signal

        previous = signal.getsignal(signal.SIGTERM)
        try:
            sonara.install_sigterm_handler()
            with self.assertRaises(SystemExit) as raised:
                signal.raise_signal(signal.SIGTERM)
            self.assertEqual(raised.exception.code, 128 + signal.SIGTERM)
        finally:
            signal.signal(signal.SIGTERM, previous)

    def test_an_interrupted_run_removes_its_uncommitted_chunks(self):
        try:
            from test_tts_engine import FakeEngine, make_plan
        except ImportError:
            from tests.test_tts_engine import FakeEngine, make_plan

        class InterruptedEngine(FakeEngine):
            def __init__(self):
                super().__init__()
                self.count = 0

            def synthesize_to_wav(self, *args, **kwargs):
                self.count += 1
                if self.count == 2:
                    raise SystemExit(143)
                return super().synthesize_to_wav(*args, **kwargs)

            def close(self):
                return None

        plan = make_plan("One.\n\nTwo.\n\nThree.", separate_paragraphs=True)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(sonara, "PiperEngine", return_value=InterruptedEngine()):
                with self.assertRaises(BaseException):
                    sonara._synthesize_plan(
                        plan, "en_US-test-medium", root, root / "speech.wav",
                        cache_dir=root / "cache", write_combined=False,
                    )
            self.assertEqual(list((root / "chunks").rglob("*.wav")), [])
