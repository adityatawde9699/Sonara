#!/usr/bin/env python3
"""Licence inventory of the Rust crates the desktop app ships.

Reads ``cargo metadata`` for each release target, keeps the crates the
``sonara-desktop`` binary links (normal and build dependencies, not
dev-dependencies), and groups them by licence.

* With no options, prints the inventory as Markdown.
* ``--write`` updates docs/THIRD_PARTY_RUST.md.
* ``--check`` fails when a crate's licence is not one Sonara can ship
  under GPL-3.0-only (see ``ALLOWED``), has none, or the committed
  inventory is out of date.

Needs cargo; no network when the crates are already fetched.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "src-tauri" / "Cargo.toml"
INVENTORY = ROOT / "docs" / "THIRD_PARTY_RUST.md"
ROOT_CRATE = "sonara-desktop"
# The release targets (packaging/release_matrix.py), plus Windows, which is
# built in CI.
TARGETS = ("x86_64-unknown-linux-gnu", "aarch64-apple-darwin", "x86_64-pc-windows-msvc")

# Licences compatible with distributing the app under GPL-3.0-only.
ALLOWED = frozenset({
    "0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSL-1.0", "CC0-1.0",
    "CDLA-Permissive-2.0", "ISC", "MIT", "MIT-0", "MPL-2.0", "Unicode-3.0",
    "Unicode-DFS-2016", "Unlicense", "Zlib", "LGPL-2.1-or-later", "LGPL-3.0-or-later",
    "GPL-3.0-only", "GPL-3.0-or-later",
})
ALLOWED_EXCEPTIONS = frozenset({"LLVM-exception"})


def satisfiable(expression: str) -> bool:
    """Whether an SPDX expression can be met using only ``ALLOWED`` licences.

    Handles AND, OR, WITH and parentheses, and the old "MIT/Apache-2.0".
    """
    tokens = re.findall(r"\(|\)|[A-Za-z0-9.+-]+", expression.replace("/", " OR "))
    position = 0

    def peek() -> str | None:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        if position >= len(tokens):
            raise ValueError(f"licence expression {expression!r} ends early")
        position += 1
        return tokens[position - 1]

    def term() -> bool:
        token = take()
        if token == "(":
            value = either()
            if take() != ")":
                raise ValueError(f"unbalanced licence expression {expression!r}")
            return value
        allowed = token in ALLOWED
        if peek() == "WITH":
            take()
            allowed = allowed and take() in ALLOWED_EXCEPTIONS
        return allowed

    def both() -> bool:
        value = term()
        while peek() == "AND":
            take()
            value = term() and value
        return value

    def either() -> bool:
        value = both()
        while peek() == "OR":
            take()
            value = both() or value
        return value

    if not tokens:
        return False
    result = either()
    if position != len(tokens):
        raise ValueError(f"could not read licence expression {expression!r}")
    return result


def shipped_crates(metadata: dict) -> set[str]:
    """Package ids the root crate reaches without dev-dependencies."""
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    root = next(package["id"] for package in metadata["packages"] if package["name"] == ROOT_CRATE)
    seen, stack = set(), [root]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for dep in nodes[current]["deps"]:
            if any(kind.get("kind") != "dev" for kind in dep["dep_kinds"]):
                stack.append(dep["pkg"])
    seen.discard(root)
    return seen


def inventory(targets: tuple[str, ...] = TARGETS) -> dict[str, list[tuple[str, str]]]:
    """Licence expression → sorted (name, version) of the crates under it."""
    crates: dict[str, tuple[str, str, str]] = {}
    for target in targets:
        output = subprocess.run(
            ["cargo", "metadata", "--format-version", "1", "--locked", "--manifest-path", str(MANIFEST),
             "--filter-platform", target],
            capture_output=True, text=True, check=True,
        ).stdout
        metadata = json.loads(output)
        packages = {package["id"]: package for package in metadata["packages"]}
        for package_id in shipped_crates(metadata):
            package = packages[package_id]
            crates[package_id] = (package["name"], package["version"], (package.get("license") or "").strip())
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for name, version, licence in crates.values():
        groups[licence].append((name, version))
    return {licence: sorted(names) for licence, names in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))}


def render(groups: dict[str, list[tuple[str, str]]]) -> str:
    total = sum(len(names) for names in groups.values())
    lines = [
        "# Third-party Rust crates",
        "",
        "Generated by `packaging/rust_licenses.py --write`; do not edit by hand.",
        "",
        f"The desktop app links {total} crates on its release targets "
        f"({', '.join(f'`{target}`' for target in TARGETS)}), not counting",
        "dev-dependencies. Each licence below allows distributing them with",
        "Sonara under GPL-3.0-only; `rust_licenses.py --check` fails on any other.",
        "Python and npm components are listed in each release's SBOM.",
        "",
        "| Licence | Crates |",
        "| --- | ---: |",
    ]
    lines += [f"| {licence or '(none)'} | {len(names)} |" for licence, names in groups.items()]
    for licence, names in groups.items():
        lines += ["", f"## {licence or '(none)'}", "", ", ".join(f"{name} {version}" for name, version in names)]
    return "\n".join(lines) + "\n"


def problems(groups: dict[str, list[tuple[str, str]]]) -> list[str]:
    found = []
    for licence, names in groups.items():
        listed = ", ".join(f"{name} {version}" for name, version in names)
        if not licence:
            found.append(f"no licence recorded: {listed}")
        elif not satisfiable(licence):
            found.append(f"licence {licence!r} is not allowed: {listed}")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help=f"update {INVENTORY.relative_to(ROOT)}")
    mode.add_argument("--check", action="store_true", help="fail on a disallowed licence or a stale inventory")
    args = parser.parse_args(argv)
    groups = inventory()
    text = render(groups)
    if args.write:
        INVENTORY.write_text(text, encoding="utf-8")
        print(f"Wrote {INVENTORY.relative_to(ROOT)}: {sum(map(len, groups.values()))} crates.")
    elif not args.check:
        print(text, end="")
    issues = problems(groups)
    if args.check and (not INVENTORY.is_file() or INVENTORY.read_text(encoding="utf-8") != text):
        issues.append(f"{INVENTORY.relative_to(ROOT)} is out of date; run packaging/rust_licenses.py --write")
    for issue in issues:
        print(f"rust_licenses: {issue}", file=sys.stderr)
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
