"""Validation of an answer against the official answer of the same query and scale factor (or against another engine).

Nothing counts as a timing until its answer passes. The rules are those of the TPC-H specification for comparing an
answer, with one addition for LIMIT queries:

* the result must have the columns of the answer (names compared case-insensitively; the part of a name from `(` on is
  ignored, and Q18's last column is `sum` in the answer and `sum_l_quantity` here) and the same number of rows;
* rows are compared in result order, because every query that returns more than one row has an ORDER BY;
* text is compared exactly, dates as `YYYY-MM-DD`, NULL equals an empty cell;
* a number must lie within half a unit of the last printed decimal of the answer (half a cent for money, up to 6
  decimals) or within a relative 1e-9, whichever is larger (floating point noise of `float64` sums); an exact decimal
  with fewer decimals than the answer prints (an average to 6 decimals) is accepted to one unit of its own last digit;
  a number printed without decimals must match exactly. The largest relative error seen is part of the verdict, so a
  reader can see how close an engine is, not only that it passed;
* ties: for the queries in `catalogue.ORDER_KEYS` (ORDER BY with LIMIT) the sort keys must match row by row; rows with
  equal keys may come in any order, and in the group of equal keys that the LIMIT cuts the engine may return any of its
  members (the verdict says `ties_relaxed`).
"""

from __future__ import annotations

import csv
import datetime as dt
import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from flumendata_bench import catalogue

RELATIVE_TOLERANCE = Decimal("1e-9")
NAME_ALIASES = {(18, "sum_l_quantity"): "sum"}


@dataclass
class Verdict:
    status: str  # "pass" or "fail"
    detail: str = ""
    max_rel_error: float = 0.0
    ties_relaxed: bool = False

    @property
    def passed(self) -> bool:
        return self.status == "pass"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "detail": self.detail,
            "max_rel_error": self.max_rel_error,
            "ties_relaxed": self.ties_relaxed,
        }


def parse_answer(text: str) -> tuple[list[str], list[list[str]]]:
    """Header and rows of an answer in the official format (`|` separated, a header line first)."""
    # an empty line is a row too: a one-column answer that is NULL prints as an empty line
    table = [next(csv.reader([line], delimiter="|", quoting=csv.QUOTE_NONE), []) or [""] for line in text.splitlines()]
    return [h.strip() for h in table[0]], table[1:]


def plain(value: Any) -> Any:
    """A result value as None, int, float, Decimal or str (dates become `YYYY-MM-DD`)."""
    if value is None or type(value).__name__ in ("NaTType", "NAType"):
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, Decimal, str)):
        return value
    if hasattr(value, "item"):  # numpy scalars
        return plain(value.item())
    return str(value)


def compare_cell(got: Any, want: str) -> tuple[bool, float, str]:
    """(matches, relative error, reason) of one result value against one printed answer cell."""
    got = plain(got)
    if got is None:
        return want in ("", "NULL"), 0.0, "got NULL"
    if isinstance(got, (int, float, Decimal)):
        if isinstance(got, float) and not math.isfinite(got):
            return False, math.inf, f"{got!r} is not finite"
        try:
            expected = Decimal(want)
        except InvalidOperation:
            return False, math.inf, f"{got!r} is a number, the answer has {want!r}"
        difference = abs(Decimal(got) - expected)
        relative = float(difference / abs(expected)) if expected else float(difference)
        decimals = len(want.partition(".")[2])
        if "." not in want:
            return difference == 0, relative, f"{got!r} != {want}"
        absolute = Decimal("0.5") * Decimal(10) ** -decimals if decimals <= 6 else Decimal(0)
        if isinstance(got, Decimal) and got.is_finite():
            # An exact decimal result with fewer decimals than the answer prints (Spark and Trino average to 6
            # decimals, DataFusion truncates where others round) is right to one unit of its own last digit.
            own_scale = -got.as_tuple().exponent
            if 0 < own_scale < decimals:
                absolute = max(absolute, Decimal(10) ** -own_scale)
        tolerance = max(RELATIVE_TOLERANCE * abs(expected), absolute) + Decimal("1e-12")
        return difference <= tolerance, relative, f"{got!r} != {want} (tolerance {tolerance:.3g})"
    return str(got) == want, 0.0, f"{got!r} != {want!r}"


def _row(got: tuple[Any, ...], want: list[str], names: list[str]) -> tuple[bool, float, str]:
    worst = 0.0
    for name, value, cell in zip(names, got, want, strict=True):
        ok, relative, why = compare_cell(value, cell)
        if not ok:
            return False, relative, f"column {name}: {why}"
        worst = max(worst, relative)
    return True, worst, ""


def _names(query: int, columns: list[str]) -> list[str]:
    result = []
    for column in columns:
        name = column.lower().partition("(")[0].strip()
        result.append(NAME_ALIASES.get((query, name), name))
    return result


def compare(query: int, columns: list[str], rows: list[tuple[Any, ...]], answer: str) -> Verdict:
    """Compare an engine's answer with the printed official answer of the same query and scale factor."""
    header, expected = parse_answer(answer)
    want_names = _names(query, header)
    if _names(query, columns) != want_names:
        return Verdict("fail", f"columns {columns} != {header}")
    if len(rows) != len(expected):
        return Verdict("fail", f"{len(rows)} rows, expected {len(expected)}")
    worst = 0.0
    relaxed = False
    keys = catalogue.ORDER_KEYS.get(query)
    key_index = [want_names.index(k) for k in keys] if keys else []

    def check(i: int, j: int) -> tuple[bool, str]:
        nonlocal worst
        ok, relative, why = _row(rows[j], expected[i], want_names)
        if math.isfinite(relative):
            worst = max(worst, relative)
        return ok, f"row {j}: {why}"

    if not keys:
        for i in range(len(rows)):
            ok, why = check(i, i)
            if not ok:
                return Verdict("fail", why, worst)
        return Verdict("pass", "", worst)

    # ORDER BY + LIMIT: split the expected rows into groups of equal sort keys.
    start = 0
    limit = catalogue.LIMITS.get(query)
    while start < len(expected):
        key = tuple(expected[start][k] for k in key_index)
        end = start
        while end < len(expected) and tuple(expected[end][k] for k in key_index) == key:
            end += 1
        for i in range(start, end):  # the keys themselves must match position by position
            for k in key_index:
                ok, relative, why = compare_cell(rows[i][k], expected[i][k])
                if not ok:
                    return Verdict("fail", f"row {i}: sort key {want_names[k]}: {why}", worst)
                if math.isfinite(relative):
                    worst = max(worst, relative)
        if end == len(expected) == limit:
            # The group the LIMIT may cut, whatever its size (a group of one can have members beyond the cut):
            # the keys matched above, any member of the group is a correct answer.
            relaxed = True
        elif end - start == 1:
            ok, why = check(start, start)
            if not ok:
                return Verdict("fail", why, worst)
        else:
            remaining = list(range(start, end))
            for i in range(start, end):
                match = next((j for j in remaining if _row(rows[j], expected[i], want_names)[0]), None)
                if match is None:
                    return Verdict("fail", f"expected row {i} (tie group of {end - start}) is not in the result", worst)
                remaining.remove(match)
        start = end
    return Verdict("pass", "", worst, relaxed)


def compare_results(
    query: int,
    columns: list[str],
    rows: list[tuple[Any, ...]],
    other_columns: list[str],
    other_rows: list[tuple[Any, ...]],
) -> Verdict:
    """Compare two engines' answers: the second is printed in the answer format and used as the expected one."""
    lines = ["|".join(other_columns)]
    for row in other_rows:
        cells = []
        for value in row:
            value = plain(value)
            if value is None:
                cells.append("")
            elif isinstance(value, float):
                # a float reference is compared with a relative tolerance only: print it with 7 decimals at least,
                # so that `compare_cell` does not take 100.5 for a number known to a tenth
                text = format(Decimal(repr(value)), "f") if math.isfinite(value) else repr(value)
                whole, dot, decimals = text.partition(".")
                cells.append(text if len(decimals) >= 7 else f"{whole}.{decimals.ljust(7, '0')}")
            else:
                cells.append(str(value))
        lines.append("|".join(cells))
    return compare(query, columns, rows, "\n".join(lines))
