#!/usr/bin/env python3
"""Generate the Trivy ignore file from the accepted-risk table (plan task 1.8).

Source of truth: the table under "Accepted Trivy findings in the built images" in
docs/reference/compatibility.md. Every CVE and GHSA identifier in the IDs column
becomes one entry of .trivyignore.yaml.

* One entry per identifier. An identifier that appears in several rows gets the union
  of the rows and of their conditions (H1, H2, ...).
* Scope: when the table has a fifth column "Paths" (image-relative globs in backticks,
  e.g. `opt/spark/jars/*`), the entry is limited to those paths; an identifier that has
  a row without paths stays unscoped. Without the column every entry is unscoped.
* Expiry: every entry expires at the recheck trigger of that section ("90 days from
  <date>"); afterwards the findings fail the scan again until the table is reviewed.
  A row can carry its own, earlier date in its decision cell, as "[expires YYYY-MM-DD]"
  (PT: "[expira em YYYY-MM-DD]"): the Caddy rows (no fixed upstream release) use it.
  An identifier whose rows have different dates becomes one entry per date, each with
  the paths of its own rows.
* Inputs: the header records the versions.env keys the table was written against
  (images, JAR versions and checksums). `--check` fails when they differ from the
  committed file, which is the automatic form of "the next Spark or Hive version
  bump" half of the recheck trigger: whoever regenerates the file must review the table.

Usage:
  gen-trivyignore.py            print the YAML on stdout
  gen-trivyignore.py --check F  exit 1 when file F differs from the generated text
  gen-trivyignore.py --ids      print the identifiers, one per line
  gen-trivyignore.py --selftest unit tests of the parser (no files needed)
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/reference/compatibility.md"
ID_RE = re.compile(r"\b(CVE-[0-9]{4}-[0-9]{4,}|GHSA(?:-[a-z0-9]{4}){3})\b")
SECTION_RE = re.compile(r"^###\s+(?:Accepted Trivy findings|Achados do Trivy aceitos)", re.M | re.I)
RECHECK_RE = re.compile(r"(?:90 days from|90 dias a partir de)\s+(\d{4}-\d{2}-\d{2})")
PATHS_HEADER_RE = re.compile(r"paths|caminhos", re.I)
ROW_EXPIRY_RE = re.compile(r"\[(?:expires|expira em)\s+(\d{4}-\d{2}-\d{2})\]", re.I)
# versions.env keys the table depends on: the scanned images, their jars and their OS packages.
INPUT_KEY_RE = re.compile(
    r"^(SPARK_IMAGE|SPARK_VERSION|HIVE_IMAGE|HIVE_VERSION|HIVE_RUNTIME_BASE_IMAGE|UBUNTU_SNAPSHOT|DEBIAN_SNAPSHOT|PYTHON_SLIM_IMAGE"
    r"|HADOOP_[A-Z_0-9]+|HIVE_HADOOP_[A-Z_0-9]+|HIVE_AWS_SDK_[A-Z_0-9]+|AWS_SDK_[A-Z_0-9]+"
    r"|ANALYTICS_ACCELERATOR_[A-Z_0-9]+|DELTA_[A-Z_0-9]+|JACKSON_[A-Z_0-9]+|POSTGRES_JDBC_[A-Z_0-9]+"
    r"|PYTHON_STANDALONE_[A-Z_0-9]+|SUPERSET_IMAGE|SUPERSET_VERSION|AIRFLOW_IMAGE|AIRFLOW_VERSION|UNITYCATALOG_[A-Z_0-9]+"
    r"|CADDY_IMAGE)$"
)


def section(text: str) -> str:
    m = SECTION_RE.search(text)
    if not m:
        raise SystemExit("gen-trivyignore: accepted-findings section not found")
    rest = text[m.end() :]
    nxt = re.search(r"^##\s", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def split_row(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def rows(body: str) -> list[dict]:
    """Rows of the findings table: finding, ids, conditions and optional paths."""
    out: list[dict] = []
    has_paths = False
    for line in body.splitlines():
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = split_row(line)
        if len(cells) in (4, 5) and cells[0].lower().startswith(("finding", "achado")):
            has_paths = len(cells) == 5 and bool(PATHS_HEADER_RE.search(cells[4]))
            continue
        if len(cells) not in (4, 5) or not ID_RE.search(cells[1]):
            continue
        paths = re.findall(r"`([^`]+)`", cells[4]) if has_paths and len(cells) == 5 else []
        m = ROW_EXPIRY_RE.search(cells[2])
        if not m and re.search(r"expire|expira", cells[2], re.I):
            raise SystemExit(
                f"gen-trivyignore: a decision cell mentions an expiry but not as '[expires YYYY-MM-DD]' "
                f"(PT '[expira em YYYY-MM-DD]'): {cells[0][:60]}"
            )
        until = dt.date.fromisoformat(m.group(1)) if m else None
        out.append({"finding": cells[0], "ids": cells[1], "conditions": cells[3], "paths": paths, "until": until})
    return out


def expiry(body: str) -> dt.date:
    m = RECHECK_RE.search(body)
    if not m:
        raise SystemExit("gen-trivyignore: recheck trigger ('90 days from <date>') not found")
    return dt.date.fromisoformat(m.group(1)) + dt.timedelta(days=90)


def short(text: str, limit: int = 70) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def validate(table_rows: list[dict], section_until: dt.date) -> None:
    """Refuse a row date later than the section's expiry, and a dated ID with an unscoped row."""
    dated: dict[str, list[int]] = {}
    unscoped: dict[str, list[int]] = {}
    for n, row in enumerate(table_rows, start=1):
        if row["until"] and row["until"] > section_until:
            raise SystemExit(
                f"gen-trivyignore: row {n} expires {row['until']}, later than the section's {section_until}"
            )
        for ident in ID_RE.findall(row["ids"]):
            if row["until"]:
                dated.setdefault(ident, []).append(n)
            if not row["paths"]:
                unscoped.setdefault(ident, []).append(n)
    both = sorted(set(dated) & set(unscoped))
    if both:
        raise SystemExit(
            f"gen-trivyignore: {both} have a dated row and a row without paths: an early expiry "
            "needs every row of the ID to be scoped"
        )


def expiries_of(path: Path) -> dict[str, list[str]]:
    """Per identifier, the sorted expiry dates its entries get (the section's date as 'section')."""
    out: dict[str, set[str]] = {}
    for (ident, until), _ in aggregate(rows(section(path.read_text(encoding="utf-8")))).items():
        out.setdefault(ident, set()).add(until.isoformat() if until else "section")
    return {k: sorted(v) for k, v in out.items()}


def ids_of(path: Path) -> list[str]:
    seen: dict[str, None] = {}
    for row in rows(section(path.read_text(encoding="utf-8"))):
        for i in ID_RE.findall(row["ids"]):
            seen.setdefault(i)
    return sorted(seen)


def aggregate(table_rows: list[dict]) -> dict[tuple[str, dt.date | None], dict]:
    """Union per identifier and row expiry (None = the section's date): row numbers,
    conditions, findings, paths (unscoped = a row without paths)."""
    agg: dict[tuple[str, dt.date | None], dict] = {}
    for n, row in enumerate(table_rows, start=1):
        conds = [c.strip() for c in re.split(r"[,;]", row["conditions"]) if c.strip().lower() not in ("", "none", "-")]
        for ident in ID_RE.findall(row["ids"]):
            blank = {"rows": [], "conditions": set(), "findings": [], "paths": set(), "unscoped": False}
            e = agg.setdefault((ident, row.get("until")), blank)
            e["rows"].append(n)
            e["conditions"].update(conds)
            e["findings"].append(short(row["finding"]))
            if row["paths"]:
                e["paths"].update(row["paths"])
            else:
                e["unscoped"] = True
    return agg


def yaml_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render(table_rows: list[dict], until: dt.date, inputs: dict[str, str]) -> str:
    lines = [
        "# GENERATED by scripts/ci/gen-trivyignore.py from the table 'Accepted Trivy findings in",
        "# the built images' in docs/reference/compatibility.md. Do not edit by hand: change the",
        "# table and regenerate. Every entry expires at the recheck trigger of that section",
        "# (90 days from its date), after which the findings fail the scan again; a row marked",
        "# '[expires YYYY-MM-DD]' (the caddy image) expires on its own, earlier date.",
        "# The versions.env inputs the table was written against follow; when one changes the",
        "# check fails: review the table (the 'next Spark or Hive bump' recheck trigger, which also",
        "# covers a PYTHON_SLIM_IMAGE or DEBIAN_SNAPSHOT bump: the tests and jupyter images; a",
        "# SUPERSET_IMAGE bump: the superset image; an AIRFLOW_IMAGE bump: the airflow image;",
        "# a UNITYCATALOG_IMAGE or HIVE_RUNTIME_BASE_IMAGE bump: the unitycatalog image; a CADDY_IMAGE bump:",
        "# the caddy rows, which go when the new release is fixed), then regenerate",
        "# with scripts/ci/gen-trivyignore.sh.",
    ]
    lines += [f"# input {k}={v}" for k, v in sorted(inputs.items())]
    lines.append("vulnerabilities:")
    # By identifier; for one identifier the entry of the section's date first, then the dated ones.
    def order(item: tuple) -> tuple:
        ident, until_row = item[0]
        return (ident, until_row is not None, until_row or dt.date.min)

    ordered = sorted(aggregate(table_rows).items(), key=order)
    for (ident, row_until), e in ordered:
        where = f"rows {', '.join(map(str, e['rows']))}; conditions {', '.join(sorted(e['conditions'])) or 'none'}"
        what = " | ".join(dict.fromkeys(e["findings"]))
        statement = f"Accepted (docs/reference/compatibility.md, accepted findings, {where}): {what}"
        lines.append(f"  - id: {ident}")
        if e["paths"] and not e["unscoped"]:
            lines.append("    paths:")
            lines += [f"      - {yaml_str(p)}" for p in sorted(e["paths"])]
        lines += [f"    statement: {yaml_str(statement)}", f"    expired_at: {(row_until or until).isoformat()}"]
    return "\n".join(lines) + "\n"


def load_inputs() -> dict[str, str]:
    inputs = {}
    for line in (ROOT / "versions.env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(\S*)$", line)
        if m and INPUT_KEY_RE.match(m.group(1)):
            inputs[m.group(1)] = m.group(2)
    return inputs


def generate() -> str:
    body = section(DOC.read_text(encoding="utf-8"))
    table_rows, until = rows(body), expiry(body)
    validate(table_rows, until)
    return render(table_rows, until, load_inputs())


def inputs_of(text: str) -> dict[str, str]:
    return dict(m.groups() for m in re.finditer(r"^# input ([A-Z0-9_]+)=(.*)$", text, re.M))


def selftest() -> int:
    table = (
        "| Finding | IDs | Decision | Conditions |\n|---|---|---|---|\n"
        "| netty in `bundle` | CVE-2026-1111 / GHSA-aaaa-bbbb-cccc | accept | H1, H5 |\n"
        "| netty own | CVE-2026-1111 / GHSA-aaaa-bbbb-cccc, CVE-2026-2222 | accept | H1, H2 |\n"
    )
    r = rows(table)
    agg = aggregate(r)
    assert sorted(i for i, _ in agg) == ["CVE-2026-1111", "CVE-2026-2222", "GHSA-aaaa-bbbb-cccc"], agg
    assert agg["CVE-2026-1111", None]["rows"] == [1, 2]
    assert agg["CVE-2026-1111", None]["conditions"] == {"H1", "H2", "H5"}
    assert agg["CVE-2026-2222", None]["conditions"] == {"H1", "H2"}
    scoped = (
        "| Finding | IDs | Decision | Conditions | Paths |\n|---|---|---|---|---|\n"
        "| a | CVE-2026-3333 | accept | H1 | `opt/spark/jars/*`, `opt/hive/lib/*` |\n"
        "| b | CVE-2026-4444 | accept | H1 | `opt/spark/jars/*` |\n"
        "| c | CVE-2026-4444 | accept | H1 | |\n"
    )
    out = render(rows(scoped), dt.date(2027, 3, 11), {"SPARK_IMAGE": "x"})
    assert '      - "opt/hive/lib/*"' in out and '      - "opt/spark/jars/*"' in out
    block4444 = out.split("CVE-2026-4444")[1]
    assert "paths:" not in block4444, "an identifier with an unscoped row must stay unscoped"
    assert inputs_of(out) == {"SPARK_IMAGE": "x"}
    dated = (
        "| Finding | IDs | Decision | Conditions | Paths |\n|---|---|---|---|---|\n"
        "| a | CVE-2026-5555 | accept | H1 | `x/a` |\n"
        "| b | CVE-2026-5555 | accept [expires 2027-02-04] | H14 | `y/b` |\n"
        "| c | CVE-2026-6666 | accept [expira em 2027-02-04] | H14 | `y/c` |\n"
    )
    out = render(rows(dated), dt.date(2027, 3, 11), {})
    first, second = out.split("CVE-2026-5555")[1:3]
    assert "x/a" in first and "y/b" not in first and "expired_at: 2027-03-11" in first.split("- id:")[0]
    assert "y/b" in second and "x/a" not in second and "expired_at: 2027-02-04" in second.split("- id:")[0]
    assert "expired_at: 2027-02-04" in out.split("CVE-2026-6666")[1], "the PT marker must work too"

    def refused(table: str, until: dt.date = dt.date(2027, 3, 11)) -> bool:
        try:
            validate(rows(table), until)
        except SystemExit:
            return True
        return False

    head = "| Finding | IDs | Decision | Conditions | Paths |\n|---|---|---|---|---|\n"
    assert not refused(dated), "the valid dated table must pass"
    assert refused(head + "| a | CVE-2026-7777 | accept [expires 2027-04-01] | H14 | `x` |\n"), "date after the section"
    assert refused(dated, dt.date(2027, 1, 1)), "a row date later than a short section"
    assert refused(head + "| a | CVE-2026-7777 | accept [expires 2027-02-04] | H14 | |\n"), "dated and unscoped"
    assert refused(
        head
        + "| a | CVE-2026-7777 | accept [expires 2027-02-04] | H14 | `x` |\n"
        + "| b | CVE-2026-7777 | accept | H1 | |\n"
    ), "a dated row and an unscoped row of one ID"
    try:
        rows(head + "| a | CVE-2026-7777 | accept, expires 2027-02-04 | H14 | `x` |\n")
        raise AssertionError("a malformed expiry must be refused")
    except SystemExit:
        pass
    pt = dated.replace("[expires", "[expira em")
    tmp = Path("/tmp/gen-trivyignore-selftest.md")
    tmp.write_text("### Accepted Trivy findings in x\n\n" + dated + "\n90 days from 2026-12-11\n", encoding="utf-8")
    assert expiries_of(tmp)["CVE-2026-5555"] == ["2027-02-04", "section"]
    tmp.write_text("### Accepted Trivy findings in x\n\n" + pt + "\n90 days from 2026-12-11\n", encoding="utf-8")
    assert expiries_of(tmp)["CVE-2026-6666"] == ["2027-02-04"]
    tmp.unlink()
    print("gen-trivyignore: selftest ok")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "--ids":
        print("\n".join(ids_of(DOC)))
        return 0
    if len(argv) == 2 and argv[1] == "--selftest":
        return selftest()
    text = generate()
    if len(argv) == 3 and argv[1] == "--check":
        current = Path(argv[2])
        old = current.read_text(encoding="utf-8") if current.is_file() else None
        if old != text:
            print(f"gen-trivyignore: {argv[2]} is not up to date; regenerate it", file=sys.stderr)
            if old is not None:
                before, after = inputs_of(old), inputs_of(text)
                for k in sorted(set(before) | set(after)):
                    if before.get(k) != after.get(k):
                        print(
                            f"gen-trivyignore: input {k} changed ({before.get(k)} -> {after.get(k)}): "
                            "recheck trigger, review the accepted-findings table first",
                            file=sys.stderr,
                        )
            return 1
        print(f"gen-trivyignore: {argv[2]} is up to date")
        return 0
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
