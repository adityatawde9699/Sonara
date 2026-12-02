"""Pin the Windows Tesseract that Sonara bundles, from MSYS2's UCRT64 packages.

Neither upstream Tesseract nor UB-Mannheim publishes a Windows installer at
or above the 5.5.4 security floor; MSYS2 builds current releases. This script
resolves the packages `tesseract.exe` needs and, from their PE import
tables, exactly which DLLs it loads, then writes
`packaging/windows-tesseract.lock.json`: each package's file name, SHA-256
and licence, the DLLs to copy and the data files.
`stage_windows_tools.ps1` downloads only what the lock names and refuses
any file whose hash differs.

The hashes come from MSYS2's package database, fetched over HTTPS. Review
the lock's diff (versions and licences) when it changes.

    python packaging/windows_tesseract_lock.py            # rewrite the lock
    python packaging/windows_tesseract_lock.py --check    # fail if it is stale
    python packaging/windows_tesseract_lock.py --stage packaging/staging/sonara/tools

Writing or checking the lock needs `objdump` (binutils reads PE files) and
`tar` with zstd support. Staging needs only Python 3.14 (its `tarfile` reads
zstd), so it runs on the Windows build runner.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

REPOSITORY = "https://repo.msys2.org/mingw/ucrt64"
PREFIX = "mingw-w64-ucrt-x86_64-"
ROOT_PACKAGE = PREFIX + "tesseract-ocr"
DATA_PACKAGE = PREFIX + "tesseract-data-eng"
MINIMUM_VERSION = (5, 5, 4)
LOCK = Path(__file__).with_name("windows-tesseract.lock.json")
# Files beside tesseract.exe that the app does not load but Tesseract reads.
TESSDATA_DIRECTORIES = ("configs", "tessconfigs")
# DLLs Poppler (staged first) also ships, which Tesseract's copy replaces.
# Poppler's executables and DLLs do not import libzstd.dll; MSYS2's exports
# every function Poppler's does but the deprecated ZSTD_copyCCtx/ZSTD_copyDCtx.
REPLACES = frozenset({"libzstd.dll"})


def parse_database(archive: Path) -> dict[str, dict[str, list[str]]]:
    """Package name (and each name it provides) → its `desc` fields."""
    packages: dict[str, dict[str, list[str]]] = {}
    with tarfile.open(archive) as database:
        for member in database.getmembers():
            if not member.name.endswith("/desc"):
                continue
            handle = database.extractfile(member)
            if handle is None:
                continue
            fields = parse_desc(handle.read().decode("utf-8"))
            packages[fields["NAME"][0]] = fields
            for provided in fields.get("PROVIDES", []):
                packages.setdefault(_bare(provided), fields)
    return packages


def parse_desc(text: str) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    key = None
    for line in text.splitlines():
        if line.startswith("%") and line.endswith("%") and len(line) > 2:
            key = line.strip("%")
            fields[key] = []
        elif line and key:
            fields[key].append(line)
    return fields


def _bare(dependency: str) -> str:
    return re.split(r"[<>=]", dependency, maxsplit=1)[0]


def package_closure(packages: dict[str, dict[str, list[str]]], root: str) -> dict[str, dict[str, list[str]]]:
    """Every package `root` depends on, directly or not, by real name."""
    closure: dict[str, dict[str, list[str]]] = {}
    pending = [root]
    while pending:
        name = pending.pop()
        if name not in packages:
            raise SystemExit(f"{name} is not in the MSYS2 database")
        fields = packages[name]
        real = fields["NAME"][0]
        if real in closure:
            continue
        closure[real] = fields
        pending.extend(_bare(dependency) for dependency in fields.get("DEPENDS", []))
    return closure


def pe_imports(path: Path) -> list[str]:
    output = subprocess.run(["objdump", "-p", str(path)], capture_output=True, text=True, check=True).stdout
    return [name.lower() for name in re.findall(r"DLL Name: (\S+)", output)]


def dll_closure(executable: Path, available: dict[str, tuple[str, Path]]) -> tuple[dict[str, str], list[str]]:
    """DLLs `executable` loads that the packages provide (name → package),
    and the ones it expects from Windows."""
    needed: dict[str, str] = {}
    system: set[str] = set()
    pending = [executable]
    while pending:
        for dll in pe_imports(pending.pop()):
            if dll in needed or dll in system:
                continue
            if dll in available:
                needed[dll] = available[dll][0]
                pending.append(available[dll][1])
            else:
                system.add(dll)
    return dict(sorted(needed.items())), sorted(system)


def version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version.split("-")[0])[:3])


def download(file_name: str, sha256: str, directory: Path) -> Path:
    target = directory / file_name
    if not target.exists():
        urllib.request.urlretrieve(f"{REPOSITORY}/{file_name}", target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if digest != sha256:
        raise SystemExit(f"{file_name}: SHA-256 {digest} does not match the database's {sha256}")
    return target


def build_lock(work: Path) -> dict:
    database = work / "ucrt64.db"
    urllib.request.urlretrieve(f"{REPOSITORY}/ucrt64.db", database)
    packages = parse_database(database)
    closure = package_closure(packages, ROOT_PACKAGE)
    closure[DATA_PACKAGE] = packages[DATA_PACKAGE]
    version = closure[ROOT_PACKAGE]["VERSION"][0]
    if version_tuple(version) < MINIMUM_VERSION:
        raise SystemExit(f"MSYS2 Tesseract {version} is below the security floor {MINIMUM_VERSION}")

    extracted = work / "extract"
    available: dict[str, tuple[str, Path]] = {}
    for name, fields in sorted(closure.items()):
        archive = download(fields["FILENAME"][0], fields["SHA256SUM"][0], work)
        destination = extracted / name
        destination.mkdir(parents=True, exist_ok=True)
        subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(destination)], check=True)
        for dll in destination.glob("ucrt64/bin/*.dll"):
            available[dll.name.lower()] = (name, dll)
    executable = extracted / ROOT_PACKAGE / "ucrt64/bin/tesseract.exe"
    dlls, system = dll_closure(executable, available)
    used = sorted(set(dlls.values()) | {ROOT_PACKAGE, DATA_PACKAGE})
    return {
        "comment": "Generated by packaging/windows_tesseract_lock.py; review version and licence changes.",
        "repository": REPOSITORY,
        "tesseract_version": version,
        "packages": [
            {
                "name": name,
                "version": closure[name]["VERSION"][0],
                "file": closure[name]["FILENAME"][0],
                "sha256": closure[name]["SHA256SUM"][0],
                "licenses": closure[name].get("LICENSE", []),
            }
            for name in used
        ],
        "dlls": dlls,
        "windows_dlls": system,
        "tessdata": {
            "eng.traineddata": DATA_PACKAGE,
            **{directory: ROOT_PACKAGE for directory in TESSDATA_DIRECTORIES},
        },
    }


def stage(output: Path, work: Path) -> None:
    """Copy tesseract.exe, its DLLs, English data and licences into `output`
    (bin/, tessdata/, licenses/), from package files whose SHA-256 matches the lock."""
    if sys.version_info < (3, 14):
        raise SystemExit("Staging needs Python 3.14 or later, whose tarfile reads zstd archives.")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if version_tuple(lock["tesseract_version"]) < MINIMUM_VERSION:
        raise SystemExit(f"Locked Tesseract {lock['tesseract_version']} is below the security floor {MINIMUM_VERSION}")
    bin_directory, tessdata, licenses = output / "bin", output / "tessdata", output / "licenses"
    for directory in (bin_directory, tessdata, licenses):
        directory.mkdir(parents=True, exist_ok=True)
    wanted_dlls = dict(lock["dlls"])
    for package in lock["packages"]:
        archive = download(package["file"], package["sha256"], work)
        name = package["name"]
        short = name.removeprefix(PREFIX)
        with tarfile.open(archive, "r:zst") as contents:
            for member in contents.getmembers():
                if not member.isfile():
                    continue
                path = member.name
                target = None
                base = path.rsplit("/", 1)[-1]
                if path.startswith("ucrt64/bin/") and wanted_dlls.get(base.lower()) == name:
                    target = bin_directory / base
                elif name == lock["tessdata"].get("eng.traineddata") and path == "ucrt64/share/tessdata/eng.traineddata":
                    target = tessdata / "eng.traineddata"
                elif name == ROOT_PACKAGE and path == "ucrt64/bin/tesseract.exe":
                    target = bin_directory / "tesseract.exe"
                elif name == ROOT_PACKAGE and any(path.startswith(f"ucrt64/share/tessdata/{d}/") for d in TESSDATA_DIRECTORIES):
                    relative = path.removeprefix("ucrt64/share/tessdata/")
                    if ".." in relative.split("/"):
                        raise SystemExit(f"{name}: refusing {path}")
                    target = tessdata / relative
                elif path.startswith("ucrt64/share/licenses/") and path.count("/") == 4:
                    target = licenses / f"tesseract-{short}-{base}"
                if target is None:
                    continue
                handle = contents.extractfile(member)
                if handle is None:
                    continue
                data = handle.read()
                if target.exists() and target.read_bytes() != data and target.name.lower() not in REPLACES:
                    raise SystemExit(f"{target.name} from {name} would replace a different file already staged")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    staged = {path.name.lower() for path in bin_directory.iterdir()}
    missing = [name for name in ["tesseract.exe", *wanted_dlls] if name not in staged]
    if missing or not (tessdata / "eng.traineddata").exists():
        raise SystemExit(f"Staging is incomplete: {missing or ['eng.traineddata']}")
    print(f"Staged Tesseract {lock['tesseract_version']}: {len(wanted_dlls)} DLLs, English data and licences.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if the lock differs from MSYS2's current packages")
    parser.add_argument("--stage", type=Path, metavar="TOOLS", help="stage the locked Tesseract into this tools directory")
    arguments = parser.parse_args()
    if arguments.stage:
        with tempfile.TemporaryDirectory(prefix="sonara-tesseract-") as temporary:
            stage(arguments.stage, Path(temporary))
        return 0
    with tempfile.TemporaryDirectory(prefix="sonara-tesseract-lock-") as temporary:
        lock = build_lock(Path(temporary))
    text = json.dumps(lock, indent=2) + "\n"
    if arguments.check:
        if not LOCK.exists() or LOCK.read_text(encoding="utf-8") != text:
            print(f"{LOCK.name} is out of date with MSYS2; run {Path(__file__).name} and review the diff.")
            return 1
        print(f"{LOCK.name} matches MSYS2 (Tesseract {lock['tesseract_version']}).")
        return 0
    LOCK.write_text(text, encoding="utf-8")
    print(f"Wrote {LOCK.name}: Tesseract {lock['tesseract_version']}, {len(lock['dlls'])} DLLs from {len(lock['packages'])} packages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
