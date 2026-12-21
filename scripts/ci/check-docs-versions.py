#!/usr/bin/env python3
"""Check that docs/reference/compatibility{,.pt}.md agree with versions.env (task 1.8).

* In every table whose second column is the version column ("Version (`versions.env`
  key)" / "Versao (...)"), each versions.env key named in a row (an exact key, or a
  wildcard such as `HADOOP_AWS_*`) must have its version written in that cell: the
  value of ``*_VERSION`` / ``*_RELEASE`` keys, or the first number of the tag of a
  ``*_IMAGE`` key.
* Every ``sha256:<64 hex>`` digest and every bare 64-hex checksum cited anywhere on
  the page is a value of versions.env (or a known documentation-only trust-anchor
  fingerprint, below).
* Every versions.env key cited in backticks exists (retired or future keys are
  listed explicitly in RETIRED_OR_FUTURE).
* The identifiers of the accepted-risk table (the source of .trivyignore.yaml) are
  the same in English and Portuguese.

Usage: check-docs-versions.py   (exit 1 on any finding)
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("gen_trivyignore", Path(__file__).with_name("gen-trivyignore.py"))
assert _spec is not None and _spec.loader is not None
gen_trivyignore = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen_trivyignore)

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "docs/reference/compatibility.md", ROOT / "docs/reference/compatibility.pt.md"]

# Keys the pages mention although versions.env does not declare them: a candidate
# replacement scanner (documented as the fallback) and a key removed in task 1.4.
RETIRED_OR_FUTURE = {"GRYPE_IMAGE", "SYFT_IMAGE"}
# Checksums that are not in versions.env on purpose: the DER encoding fingerprint of the
# socket-proxy cosign public key (the PEM file fingerprint is computed from the committed
# key). Both come from the first-party sources cited on the page.
DOC_ONLY_HASHES = {"4c35848505d94226aaf5112e69e46674434a02fd2a5b951414e9049ada0c3928"}

KEY_RE = re.compile(r"`([A-Z][A-Z0-9_]*\*?)`")
SUFFIXES = ("_IMAGE", "_VERSION", "_SHA256", "_SNAPSHOT", "_ARTIFACT", "_RELEASE")


def load_values() -> dict[str, str]:
    values = {}
    for line in (ROOT / "versions.env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
        if m:
            values[m.group(1)] = m.group(2)
    return values


def split_row(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def tables(text: str):
    block: list[str] = []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            block.append(line)
        elif block:
            yield block
            block = []


def expected_strings(key: str, values: dict[str, str]) -> list[tuple[str, str]]:
    """(key, text that must appear in the cell) for one key or wildcard of a cell."""
    if key.endswith("*"):
        prefix = key[:-1]
        return [(k, values[k]) for k in (prefix + "VERSION", prefix + "RELEASE") if k in values]
    value = values.get(key)
    if value is None:
        return []
    if key.endswith(("_VERSION", "_RELEASE")):
        return [(key, value)]
    if key.endswith("_IMAGE"):
        tag = value.split("@")[0].rsplit(":", 1)[1]
        number = re.search(r"[0-9]+(?:\.[0-9]+)*", tag)
        return [(key, number.group(0))] if number else []
    return []


def check_page(path: Path, values: dict[str, str], hashes: set[str], errors: list[str]) -> None:
    rel = path.relative_to(ROOT)
    text = path.read_text(encoding="utf-8")

    for block in tables(text):
        header = split_row(block[0])
        if len(header) < 2 or not re.match(r"vers", header[1], re.I):
            continue
        for row in block[2:]:
            cells = split_row(row)
            if len(cells) < 2:
                continue
            for key in KEY_RE.findall(cells[1]):
                for source, needle in expected_strings(key, values):
                    if needle not in cells[1]:
                        errors.append(
                            f"{rel}: row {cells[0]!r}: {source}={needle} (from `{key}`) "
                            "is not written in the version cell"
                        )

    for digest in re.findall(r"sha256:([0-9a-f]{64})", text):
        if digest not in hashes:
            errors.append(f"{rel}: digest sha256:{digest} is not in versions.env")
    for bare in re.findall(r"(?<![0-9a-f:])([0-9a-f]{64})(?![0-9a-f])", text):
        if bare not in hashes:
            errors.append(f"{rel}: checksum {bare} is not in versions.env")

    for key in sorted(set(KEY_RE.findall(text))):
        if key.endswith("*") or not key.endswith(SUFFIXES):
            continue
        if key not in values and key not in RETIRED_OR_FUTURE:
            errors.append(f"{rel}: `{key}` is not a key of versions.env")


def main() -> int:
    values = load_values()
    hashes = set(DOC_ONLY_HASHES)
    for value in values.values():
        hashes.update(re.findall(r"[0-9a-f]{64}", value))
    pem = ROOT / ".github/cosign/socket-proxy.pub"
    if pem.is_file():
        hashes.add(hashlib.sha256(pem.read_bytes()).hexdigest())

    errors: list[str] = []
    for path in DOCS:
        check_page(path, values, hashes, errors)

    en, pt = gen_trivyignore.ids_of(DOCS[0]), gen_trivyignore.ids_of(DOCS[1])
    if en != pt:
        errors.append(
            "accepted-findings identifiers differ between English and Portuguese: "
            f"only EN {sorted(set(en) - set(pt))}, only PT {sorted(set(pt) - set(en))}"
        )

    exp_en, exp_pt = gen_trivyignore.expiries_of(DOCS[0]), gen_trivyignore.expiries_of(DOCS[1])
    if exp_en != exp_pt:
        diff = sorted(i for i in set(exp_en) | set(exp_pt) if exp_en.get(i) != exp_pt.get(i))
        errors.append(f"accepted-findings expiry dates differ between English and Portuguese for {diff}")

    for e in errors:
        print(f"check-docs-versions: {e}", file=sys.stderr)
    if errors:
        print(f"check-docs-versions: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    print(f"check-docs-versions: ok ({len(DOCS)} pages, {len(en)} accepted identifiers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
