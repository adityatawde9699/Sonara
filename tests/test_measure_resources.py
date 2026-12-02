import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import measure_resources  # noqa: E402
from measure_resources import listening, role_of  # noqa: E402


class RoleTests(unittest.TestCase):
    def test_processes_are_named_by_what_they_run(self):
        self.assertEqual(role_of("/usr/bin/llama-server --port 1 -m x.gguf"), "llama-server")
        self.assertEqual(role_of("python3 /app/piper_worker.py voice.onnx"), "piper worker")
        self.assertEqual(role_of("python3 sonara.py read doc.txt"), "synthesis worker")
        self.assertEqual(role_of("python3 llm_client.py worker"), "llm worker")
        self.assertEqual(role_of("/usr/lib/webkit2gtk-4.1/WebKitWebProcess 13 21"), "webkit")
        self.assertEqual(role_of("/usr/bin/sonara-desktop"), "desktop app")
        self.assertEqual(role_of("bash"), "other")


class ListeningTests(unittest.TestCase):
    def test_a_run_ahead_of_the_listener_never_buffers(self):
        self.assertEqual(listening([1.0, 1.5, 2.0], [3.0, 3.0, 3.0])["buffering_pauses"], 0)

    def test_waiting_for_a_passage_is_a_pause(self):
        result = listening([1.0, 2.0, 9.0], [2.0, 2.0, 2.0])
        # Passage 3 is due at 5 s and ready at 9 s.
        self.assertEqual(result, {"buffering_pauses": 1, "buffering_seconds": 4.0, "longest_pause_seconds": 4.0})


class MeasureTests(unittest.TestCase):
    def test_a_command_is_measured_to_its_end(self):
        result = measure_resources.measure([sys.executable, "-c", "import time; x = bytearray(30_000_000); time.sleep(0.5)"], interval=0.05, manifest=None)
        self.assertEqual(result["exit_code"], 0)
        self.assertGreater(result["wall_seconds"], 0)
        self.assertIn("other", result["roles"])


if __name__ == "__main__":
    unittest.main()


class ManifestReadyTests(unittest.TestCase):
    def test_a_running_synthesis_is_read_from_its_progress_log(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            manifest = Path(temp) / "audio_chunks.json"
            self.assertEqual(measure_resources._manifest_ready(manifest), (0, None, []))
            log = manifest.with_name("audio_chunks.progress.jsonl")
            lines = [{"total_units": 5}, {"duration_seconds": 1.5}, {"duration_seconds": 2.0}]
            # The last passage is still being written.
            log.write_text("".join(json.dumps(line) + "\n" for line in lines) + '{"duration_sec', encoding="utf-8")
            self.assertEqual(measure_resources._manifest_ready(manifest), (2, 5, [1.5, 2.0]))
            # Finished: the manifest is written and the log removed.
            manifest.write_text(json.dumps({"total_units": 3, "chunks": [{"duration_seconds": 1.0}] * 3}), encoding="utf-8")
            log.unlink()
            self.assertEqual(measure_resources._manifest_ready(manifest), (3, 3, [1.0, 1.0, 1.0]))
