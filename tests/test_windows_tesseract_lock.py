import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import windows_tesseract_lock as lock_tool  # noqa: E402

PREFIX = lock_tool.PREFIX


def package_archive(directory: Path, name: str, files: dict[str, bytes]) -> tuple[str, str]:
    file_name = f"{name}-1.0-1-any.pkg.tar.zst"
    path = directory / file_name
    with tarfile.open(path, "w:zst") as archive:
        for member, data in files.items():
            info = tarfile.TarInfo(member)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return file_name, hashlib.sha256(path.read_bytes()).hexdigest()


class LockTests(unittest.TestCase):
    def test_closure_follows_dependencies_and_provides(self):
        packages = {
            "a": {"NAME": ["a"], "DEPENDS": ["virtual>=2"]},
            "b": {"NAME": ["b"], "DEPENDS": ["a"], "PROVIDES": ["virtual=2"]},
            "unused": {"NAME": ["unused"]},
        }
        packages["virtual"] = packages["b"]
        self.assertEqual(sorted(lock_tool.package_closure(packages, "a")), ["a", "b"])

    def test_desc_fields_are_parsed(self):
        fields = lock_tool.parse_desc("%NAME%\nzlib\n\n%DEPENDS%\nlibc\nlibgcc\n\n")
        self.assertEqual(fields, {"NAME": ["zlib"], "DEPENDS": ["libc", "libgcc"]})

    def test_versions_below_the_floor_are_detected(self):
        self.assertLess(lock_tool.version_tuple("5.5.3-1"), lock_tool.MINIMUM_VERSION)
        self.assertGreaterEqual(lock_tool.version_tuple("5.5.5-1"), lock_tool.MINIMUM_VERSION)

    def test_the_checked_in_lock_is_at_or_above_the_floor(self):
        lock = json.loads(lock_tool.LOCK.read_text(encoding="utf-8"))
        self.assertGreaterEqual(lock_tool.version_tuple(lock["tesseract_version"]), lock_tool.MINIMUM_VERSION)
        names = {package["name"] for package in lock["packages"]}
        self.assertLessEqual(set(lock["dlls"].values()), names)
        self.assertTrue(all(len(package["sha256"]) == 64 for package in lock["packages"]))


@unittest.skipUnless(sys.version_info >= (3, 14), "tarfile reads zstd from Python 3.14")
class StageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.work, self.output = root / "work", root / "tools"
        self.work.mkdir()
        tesseract = PREFIX + "tesseract-ocr"
        data = PREFIX + "tesseract-data-eng"
        zlib = PREFIX + "zlib"
        archives = {
            tesseract: package_archive(self.work, tesseract, {
                "ucrt64/bin/tesseract.exe": b"exe",
                "ucrt64/bin/libtesseract-5.dll": b"lib",
                "ucrt64/bin/tesseract-unused-tool.exe": b"not staged",
                "ucrt64/share/tessdata/configs/alto": b"alto",
                "ucrt64/share/licenses/tesseract-ocr/LICENSE": b"apache",
            }),
            data: package_archive(self.work, data, {"ucrt64/share/tessdata/eng.traineddata": b"eng"}),
            zlib: package_archive(self.work, zlib, {"ucrt64/bin/zlib1.dll": b"zlib", "ucrt64/include/zlib.h": b"h"}),
        }
        self.lock = {
            "tesseract_version": "5.5.5-1",
            "packages": [
                {"name": name, "version": "1.0-1", "file": file_name, "sha256": digest, "licenses": []}
                for name, (file_name, digest) in archives.items()
            ],
            "dlls": {"libtesseract-5.dll": tesseract, "zlib1.dll": zlib},
            "tessdata": {"eng.traineddata": data, "configs": tesseract},
        }

    def tearDown(self):
        self.temporary.cleanup()

    def stage(self):
        lock_path = Path(self.temporary.name) / "lock.json"
        lock_path.write_text(json.dumps(self.lock), encoding="utf-8")
        with mock.patch.object(lock_tool, "LOCK", lock_path), mock.patch("urllib.request.urlretrieve") as fetch:
            lock_tool.stage(self.output, self.work)
        fetch.assert_not_called()

    def test_stages_only_what_the_lock_names(self):
        self.stage()
        self.assertEqual(sorted(p.name for p in (self.output / "bin").iterdir()), ["libtesseract-5.dll", "tesseract.exe", "zlib1.dll"])
        self.assertEqual((self.output / "tessdata" / "eng.traineddata").read_bytes(), b"eng")
        self.assertEqual((self.output / "tessdata" / "configs" / "alto").read_bytes(), b"alto")
        self.assertEqual((self.output / "licenses" / "tesseract-tesseract-ocr-LICENSE").read_bytes(), b"apache")

    def test_a_package_whose_hash_differs_is_refused(self):
        self.lock["packages"][2]["sha256"] = "0" * 64
        with self.assertRaises(SystemExit) as refusal:
            self.stage()
        self.assertIn("SHA-256", str(refusal.exception))
        self.assertFalse((self.output / "bin" / "zlib1.dll").exists())

    def test_a_lock_below_the_security_floor_is_refused(self):
        self.lock["tesseract_version"] = "5.5.3-1"
        with self.assertRaises(SystemExit):
            self.stage()

    def test_an_unexpected_clash_with_poppler_is_refused(self):
        (self.output / "bin").mkdir(parents=True)
        (self.output / "bin" / "zlib1.dll").write_bytes(b"poppler's zlib")
        with self.assertRaises(SystemExit) as refusal:
            self.stage()
        self.assertIn("zlib1.dll", str(refusal.exception))

    def test_libzstd_from_poppler_is_replaced(self):
        zstd = PREFIX + "zstd"
        file_name, digest = package_archive(self.work, zstd, {"ucrt64/bin/libzstd.dll": b"msys2 zstd"})
        self.lock["packages"].append({"name": zstd, "version": "1.0-1", "file": file_name, "sha256": digest, "licenses": []})
        self.lock["dlls"]["libzstd.dll"] = zstd
        (self.output / "bin").mkdir(parents=True)
        (self.output / "bin" / "libzstd.dll").write_bytes(b"poppler zstd")
        self.stage()
        self.assertEqual((self.output / "bin" / "libzstd.dll").read_bytes(), b"msys2 zstd")


if __name__ == "__main__":
    unittest.main()
