"""The Polars and pandas implementations of the 22 TPC-H-derived queries against the official answers (task 4.2b).

What it does, with no network and no stack:

1. generates TPC-H Parquet at the scales in `FD_TPCH_TEST_SF` (comma separated, default `0.01`) with `tpchgen-cli`
   into a temporary directory (the generator is deterministic, byte-identical to dbgen);
2. runs `bench/queries/polars_q.py` (lazy) and `bench/queries/pandas_q.py` over those files;
3. compares each result with the expected answer from DuckDB's `tpch_answers()`. The answers are computed at test
   time by the DuckDB `tpch` extension and are never committed (they carry the TPC EULA).

The answers come from the `answers` fixture of `conftest.py` (the harness's own `OfficialAnswers`: `LOAD tpch` from
the extension directory the image bakes, `FD_DUCKDB_EXTENSION_DIR`, no download). When the extension is missing the
tests FAIL: a skipped check would let the DataFrame code "pass" without being compared with anything.
Polars runs twice: with its default money type, `Decimal(38, 6)` (the `polars` engine of the harness), and with
Float64 passed explicitly (the experimental `polars_float64` engine).

Comparison rules (TPC-H specification, clause 2.1.3.5 and 2.2: answers are compared as printed, money to the cent):

* a result must have the column names of the answer (case-insensitive) and the same number of rows;
* rows are compared in the order of the result, because every TPC-H query that returns more than one row has an
  ORDER BY (Q6, Q14, Q17 and Q19 return one row, so their order is irrelevant);
* text is compared exactly; dates as ISO `YYYY-MM-DD`; NULL equals an empty answer cell;
* a number is compared with the precision of the printed answer: with `d` decimals printed, it must lie within half
  a unit of the last printed decimal (money, `d = 2`: half a cent) when `d <= 6`, and always within a relative
  `1e-9` (floating point noise of `float64` sums and averages). Integers must match exactly.
"""

from __future__ import annotations

import csv
import datetime as dt
import importlib.util
import math
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pandas as pd
import polars as pl
import pyarrow.parquet as pq
import pytest
from flumendata_bench import validate

QUERIES_DIR = Path(__file__).resolve().parents[1] / "queries"
TABLES = ("customer", "lineitem", "nation", "orders", "part", "partsupp", "region", "supplier")
SCALE_FACTORS = [s.strip() for s in os.environ.get("FD_TPCH_TEST_SF", "0.01").split(",") if s.strip()]
RELATIVE_TOLERANCE = 1e-9


def _load_module(name: str) -> ModuleType:
    """Import `bench/queries/<name>.py` by path, so the test does not depend on how the package is installed."""
    spec = importlib.util.spec_from_file_location(name, QUERIES_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


polars_q = _load_module("polars_q")
pandas_q = _load_module("pandas_q")


def _tpchgen() -> str:
    found = shutil.which("tpchgen-cli") or str(Path(sys.executable).parent / "tpchgen-cli")
    if not Path(found).exists():
        pytest.fail("tpchgen-cli not found (it is a dependency of the bench image)")
    return found


@pytest.fixture(scope="session", params=SCALE_FACTORS, ids=lambda sf: f"sf{sf}")
def scale(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(scope="session")
def data_dir(scale: str, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp(f"tpch-sf{scale}")
    subprocess.run([_tpchgen(), "parquet", "-s", scale, "--output-dir", str(out)], check=True, capture_output=True)
    missing = [t for t in TABLES if not (out / f"{t}.parquet").exists()]
    assert not missing, f"tpchgen-cli did not write {missing}"
    return out


@pytest.fixture(scope="session")
def polars_tables(data_dir: Path) -> dict[str, pl.LazyFrame]:
    return {t: pl.scan_parquet(data_dir / f"{t}.parquet") for t in TABLES}


@pytest.fixture(scope="session")
def pandas_tables(data_dir: Path) -> dict[str, pd.DataFrame]:
    return {t: pandas_q.from_arrow(pq.read_table(data_dir / f"{t}.parquet")) for t in TABLES}


def _params(n: int, scale: str) -> dict[str, float]:
    """Q11 takes the scale factor (its FRACTION)."""
    return {"scale": float(scale)} if n == 11 else {}


def _cell(value: object) -> object:
    """A result value as a plain Python value: None, str, int or float (dates become ISO strings)."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (dt.datetime, dt.date)):  # pd.Timestamp is a datetime
        return value.strftime("%Y-%m-%d")
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "item"):  # numpy scalars
        return _cell(value.item())
    return value


def _rows_polars(frame: pl.LazyFrame) -> tuple[list[str], list[list[object]]]:
    df = frame.collect()
    return df.columns, [[_cell(v) for v in row] for row in df.iter_rows()]


def _rows_pandas(frame: pd.DataFrame) -> tuple[list[str], list[list[object]]]:
    return list(frame.columns), [[_cell(v) for v in row] for row in frame.itertuples(index=False, name=None)]


def _check_cell(got: object, expected: str, where: str) -> None:
    if got is None:
        assert expected in ("", "NULL"), f"{where}: got NULL, expected {expected!r}"
    elif isinstance(got, (int, float)) and not isinstance(got, bool):
        want = float(expected)
        decimals = len(expected.partition(".")[2])
        absolute = 0.5 * 10**-decimals if decimals <= 6 else 0.0
        tolerance = max(RELATIVE_TOLERANCE * abs(want), absolute) + 1e-12
        if isinstance(got, int) or "." not in expected:
            assert float(got) == want, f"{where}: got {got!r}, expected {expected}"
        else:
            assert abs(got - want) <= tolerance, f"{where}: got {got!r}, expected {expected} (tolerance {tolerance})"
    else:
        assert str(got) == expected, f"{where}: got {got!r}, expected {expected!r}"


def _compare(columns: list[str], rows: list[list[object]], answer: str, label: str) -> None:
    # an empty line is a row too: a one-column answer that is NULL (Q17 at SF 0.01) prints as an empty line
    table = [
        next(csv.reader([line], delimiter="|", quoting=csv.QUOTE_NONE), []) or [""] for line in answer.splitlines()
    ]
    header, expected = table[0], table[1:]
    # the answer files print an unaliased aggregate as `sum`, the query text names it `sum(l_quantity)` (Q18)
    got_names = [c.lower().partition("(")[0] for c in columns]
    assert got_names == [c.lower() for c in header], f"{label}: columns {columns} != {header}"
    assert len(rows) == len(expected), f"{label}: {len(rows)} rows, expected {len(expected)}"
    for i, (got_row, want_row) in enumerate(zip(rows, expected, strict=True)):
        for name, got, want in zip(header, got_row, want_row, strict=True):
            _check_cell(got, want, f"{label} row {i} column {name}")


@pytest.mark.parametrize("n", range(1, 23), ids=lambda n: f"q{n:02d}")
def test_polars(n: int, scale: str, polars_tables: dict[str, pl.LazyFrame], answers) -> None:
    columns, rows = _rows_polars(polars_q.QUERIES[n](polars_tables, money=pl.Float64, **_params(n, scale)))
    _compare(columns, rows, answers.answer(float(scale), n), f"polars q{n:02d} sf{scale}")


@pytest.mark.parametrize("n", range(1, 23), ids=lambda n: f"q{n:02d}")
def test_polars_decimal(n: int, scale: str, polars_tables: dict[str, pl.LazyFrame], answers) -> None:
    # Decimal(38, 6) computes a ratio (Q8's mkt_share) to six decimals, fewer than the answer prints: the harness's own
    # rule accepts that to one unit of the result's own last digit (`validate`), the strict `_compare` above does not.
    frame = polars_q.QUERIES[n](polars_tables, **_params(n, scale)).collect()  # the default money type
    verdict = validate.compare(n, list(frame.columns), list(frame.iter_rows()), answers.answer(float(scale), n))
    assert verdict.passed, f"polars decimal q{n:02d} sf{scale}: {verdict.detail}"


@pytest.mark.parametrize("n", range(1, 23), ids=lambda n: f"q{n:02d}")
def test_pandas(n: int, scale: str, pandas_tables: dict[str, pd.DataFrame], answers) -> None:
    columns, rows = _rows_pandas(pandas_q.QUERIES[n](pandas_tables, **_params(n, scale)))
    _compare(columns, rows, answers.answer(float(scale), n), f"pandas q{n:02d} sf{scale}")


def test_every_query_is_defined() -> None:
    for module in (polars_q, pandas_q):
        assert sorted(module.QUERIES) == list(range(1, 23))
