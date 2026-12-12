#!/usr/bin/env python3
"""Bilingual parity check for the documentation (CLAUDE.md rule 1, plan task 1.8).

* every ``docs/**/*.md`` has its ``.pt.md`` twin and the other way round;
  ``README.md`` has ``README_PT.md`` and the other way round;
* each pair has the same structure: the same sequence of heading levels, tables
  with the same number of rows and columns, fenced code blocks with the same
  language and number of lines, and the same links (external URLs and relative
  paths, compared without the anchor and the ``.pt`` suffix).

Text, heading wording, anchors and the comments inside code blocks may differ
(that is the translation). Standard library only.

Usage: scripts/check-bilingual.py [root]   (exit 1 on any finding)
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([^\s`]*)")
HEADING_RE = re.compile(r"^(#{1,6})\s+\S")
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def parse(text: str):
    """Return (heading levels, tables as (rows, cols), code blocks as (lang, lines), links)."""
    headings: list[int] = []
    tables: list[tuple[int, int]] = []
    blocks: list[tuple[str, int]] = []
    links: Counter[str] = Counter()
    fence: tuple[str, str] | None = None
    block_len = 0
    table: list[str] = []

    def flush_table() -> None:
        if table:
            cols = len(re.split(r"(?<!\\)\|", table[0].strip().strip("|")))
            tables.append((len(table), cols))
            table.clear()

    for line in text.splitlines():
        m = FENCE_RE.match(line)
        if fence:
            if m and m.group(2)[0] == fence[0][0] and len(m.group(2)) >= len(fence[0]) and not m.group(3):
                blocks.append((fence[1], block_len))
                fence = None
            else:
                block_len += 1
            continue
        if m:
            flush_table()
            fence, block_len = (m.group(2), m.group(3)), 0
            continue
        if line.startswith("|"):
            table.append(line)
        else:
            flush_table()
        h = HEADING_RE.match(line)
        if h:
            headings.append(len(h.group(1)))
        for target in LINK_RE.findall(line):
            links[normalise(target)] += 1
    flush_table()
    return headings, tables, blocks, links


def normalise(target: str) -> str:
    if re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):
        return target
    path = target.split("#", 1)[0]
    if not path:
        return "#"
    return re.sub(r"\.pt\.md$", ".md", path).replace("README_PT.md", "README.md")


def pairs(root: Path):
    english = sorted(p for p in (root / "docs").rglob("*.md") if not p.name.endswith(".pt.md"))
    portuguese = sorted((root / "docs").rglob("*.pt.md"))
    for p in english:
        yield p, p.with_name(p.name[:-3] + ".pt.md")
    for p in portuguese:
        en = p.with_name(p.name[: -len(".pt.md")] + ".md")
        if not en.exists():
            yield en, p
    yield root / "README.md", root / "README_PT.md"


def compare(en: Path, pt: Path, root: Path, errors: list[str]) -> None:
    rel_en, rel_pt = en.relative_to(root), pt.relative_to(root)
    if not en.is_file():
        errors.append(f"{rel_pt}: no English twin {rel_en}")
        return
    if not pt.is_file():
        errors.append(f"{rel_en}: no Portuguese twin {rel_pt}")
        return
    he, te, be, le = parse(en.read_text(encoding="utf-8"))
    hp, tp, bp, lp = parse(pt.read_text(encoding="utf-8"))
    label = f"{rel_en} <-> {rel_pt.name}"
    if he != hp:
        errors.append(f"{label}: heading structure differs (EN {len(he)} headings, PT {len(hp)}): EN {he} PT {hp}")
    if te != tp:
        errors.append(f"{label}: tables differ (rows, columns): EN {te} PT {tp}")
    if be != bp:
        errors.append(f"{label}: code blocks differ (language, lines): EN {be} PT {bp}")
    if le != lp:
        only_en, only_pt = sorted((le - lp).elements()), sorted((lp - le).elements())
        errors.append(f"{label}: links differ: only EN {only_en}, only PT {only_pt}")


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parents[1]
    errors: list[str] = []
    count = 0
    for en, pt in pairs(root):
        count += 1
        compare(en, pt, root, errors)
    for e in errors:
        print(f"check-bilingual: {e}", file=sys.stderr)
    if errors:
        print(f"check-bilingual: {len(errors)} problem(s) in {count} pair(s)", file=sys.stderr)
        return 1
    print(f"check-bilingual: ok ({count} pairs)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
