#!/usr/bin/env python3
"""Markdown table of the Trivy reports of the upstream runtime images (task 5.2).

Usage: upstream-summary.py <report-dir> <image-ref>...

For every image reference the report <report-dir>/<ref with / : @ replaced by _>.json
(written by scripts/ci/scan.sh) is read. The table has one row per image: the HIGH and
CRITICAL findings not covered by the ignore file, how many of them have a published fix
(rebuild or bump the image to remove them) and how many have none. A missing or
unreadable report is a row that says so, and the exit code is 1.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def counts(report: Path) -> tuple[int, int, int, int]:
    """(HIGH, CRITICAL, with a fix, without one) of the distinct findings of one report."""
    data = json.loads(report.read_text(encoding="utf-8"))
    high = critical = fixed = 0
    # One finding per entry of the report, the same count that scan.sh prints.
    for result in data.get("Results") or []:
        for v in result.get("Vulnerabilities") or []:
            high += v["Severity"] == "HIGH"
            critical += v["Severity"] == "CRITICAL"
            fixed += bool(v.get("FixedVersion"))
    return high, critical, fixed, high + critical - fixed


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    reports = Path(argv[1])
    rows = ["| Image | HIGH | CRITICAL | With a fix | Without a fix |", "|---|---|---|---|---|"]
    status = 0
    for ref in argv[2:]:
        report = reports / (re.sub(r"[/:@]", "_", ref) + ".json")
        name = ref.split("@", 1)[0]
        try:
            high, critical, fix, nofix = counts(report)
        except (OSError, ValueError, KeyError) as exc:
            rows.append(f"| `{name}` | report missing or unreadable ({type(exc).__name__}) | | | |")
            status = 1
            continue
        rows.append(f"| `{name}` | {high} | {critical} | {fix} | {nofix} |")
    print("\n".join(rows))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
