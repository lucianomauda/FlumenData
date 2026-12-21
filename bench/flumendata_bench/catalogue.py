"""The query catalogue: the 22 queries derived from TPC-H.

The SQL files in `bench/queries/sql/qNN.sql` are written from the query texts of the TPC-H specification with the
validation substitution parameters (the ones whose answers the official answer sets contain). They differ from the
specification only where every engine needs the same portable form: dates are literals (no `interval` arithmetic),
`substr` replaces `substring ... from ... for`, Q15 uses a CTE instead of a view, Q13 names its columns inside the
subquery, and Q18 names its last column `sum_l_quantity`. An engine whose dialect cannot run a query gets a variant in
`bench/queries/sql/<dialect>/qNN.sql`, so that every difference is visible in the repository (a variant starts with `--`
comment lines that say what differs and why; they are not sent to the engine). Q11's FRACTION is the placeholder
`{q11_fraction}`, filled from the scale factor (`q11_fraction`).

The queries are DERIVED FROM the TPC-H benchmark and their results are not comparable with published TPC-H results.
The answers used for validation are never stored here: they are computed at test time by DuckDB's `tpch` extension
(see `reference.py`).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

QUERIES_DIR = Path(__file__).resolve().parents[1] / "queries"
QUERY_IDS = tuple(range(1, 23))

# Queries whose ORDER BY does not determine the rows of the LIMIT cut: the columns (by output name) that the order is
# by. Two engines may return different rows of a tie at the cut, and any order inside a tie group; the validation
# accepts both (see `validate.py`).
ORDER_KEYS: dict[int, tuple[str, ...]] = {
    2: ("s_acctbal", "n_name", "s_name", "p_partkey"),
    3: ("revenue", "o_orderdate"),
    5: ("revenue",),
    10: ("revenue",),
    11: ("value",),
    18: ("o_totalprice", "o_orderdate"),
    21: ("numwait", "s_name"),
}
# The LIMIT of the queries that have one (the group of equal keys that the cut falls in may differ between engines).
LIMITS: dict[int, int] = {2: 100, 3: 10, 10: 20, 18: 100, 21: 100}


def q11_fraction(scale: float) -> float:
    """Q11's FRACTION: 0.0001 / SF of the specification for SF >= 1 (the scales of the lab). Below SF 1 the official
    answers (DuckDB's `tpch_answers()`) were made with 0.0001, so that is used there."""
    return 0.0001 / max(1.0, scale)


@cache
def _read(n: int, dialect: str | None) -> tuple[str, str | None]:
    """(text, variant) of query `n`: the variant file of `dialect` if it exists, else the common one."""
    if n not in QUERY_IDS:
        raise ValueError(f"there is no query {n}: the queries are 1 to 22")
    if dialect and has_variant(n, dialect):
        path = QUERIES_DIR / "sql" / dialect / f"q{n:02d}.sql"
        return _strip_header(path.read_text(encoding="utf-8")), f"{dialect}/q{n:02d}.sql"
    path = QUERIES_DIR / "sql" / f"q{n:02d}.sql"
    if not path.is_file():
        raise FileNotFoundError(f"no SQL file for query {n} under {QUERIES_DIR / 'sql'}")
    return _strip_header(path.read_text(encoding="utf-8")), None


def _strip_header(text: str) -> str:
    """The query text without the `--` comment lines at the top of the file (they say why a variant exists)."""
    lines = text.strip().splitlines()
    while lines and lines[0].lstrip().startswith("--"):
        lines.pop(0)
    return "\n".join(lines).strip()


def sql_text(n: int, dialect: str | None = None, scale: float = 1.0) -> str:
    """The SQL of query `n` for `scale` (the only parameter that depends on it is Q11's fraction)."""
    text = _read(n, dialect)[0]
    return text.replace("{q11_fraction}", f"{q11_fraction(scale):.10f}".rstrip("0"))


def variant_of(n: int, dialect: str | None) -> str | None:
    """`daft/q21.sql` when the engine runs a variant of query `n`, else None (the common SQL)."""
    return _read(n, dialect)[1]


def has_variant(n: int, dialect: str) -> bool:
    return (QUERIES_DIR / "sql" / dialect / f"q{n:02d}.sql").is_file()


def parse_query_list(spec: str) -> list[int]:
    """`1-22`, `1,3,5-7`, `all` -> sorted unique query numbers."""
    if spec.strip().lower() == "all":
        return list(QUERY_IDS)
    selected: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        low, dash, high = part.partition("-")
        first, last = int(low), int(high) if dash else int(low)
        selected.update(range(first, last + 1))
    unknown = sorted(selected - set(QUERY_IDS))
    if unknown or not selected:
        raise ValueError(f"bad query list {spec!r}: queries are 1 to 22 (got {unknown or 'nothing'})")
    return sorted(selected)
