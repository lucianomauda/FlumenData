"""Fixtures of the harness tests: TPC-H data at scale factor 0.01 generated here (no stack, no network), laid out like
the files of `bench-datagen` (`<dir>/<table>/<table>.parquet`), and the official answers of DuckDB's tpch extension."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from flumendata_bench.scenario import Scenario
from flumendata_bench.source import TABLES
from flumendata_bench.util import disable_daft_telemetry

# Thread pools of the native libraries are sized at import: set them before any engine is imported.
Scenario.parse("2x2").apply_thread_environment()
for _key in [k for k in os.environ if k.startswith("OTEL_")]:
    del os.environ[_key]
disable_daft_telemetry()

# Spill files of the engines (and the native libraries of the JVM) need a writable volume that allows executables.
os.environ.setdefault("FD_BENCH_SCRATCH", tempfile.mkdtemp(prefix="fd-bench-scratch-"))

SCALE = 0.01


def _tpchgen() -> str:
    found = shutil.which("tpchgen-cli") or str(Path(sys.executable).parent / "tpchgen-cli")
    if not Path(found).exists():
        pytest.fail("tpchgen-cli not found (it is a dependency of the bench image)")
    return found


@pytest.fixture(scope="session")
def scenario() -> Scenario:
    return Scenario.parse("2x2")


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("tpch-sf0.01")
    for table in TABLES:
        (root / table).mkdir()
        subprocess.run(
            [_tpchgen(), "parquet", "-s", str(SCALE), "-T", table, "-o", str(root / table),
             "--compression", "SNAPPY", "--row-group-bytes", "7MiB"],
            check=True,
            capture_output=True,
        )
        assert (root / table / f"{table}.parquet").is_file()
    return root


@pytest.fixture(scope="session")
def answers():
    from flumendata_bench.reference import OfficialAnswers

    try:
        return OfficialAnswers()
    except Exception as exc:  # noqa: BLE001 - the reason is the failure message
        # Never a skip: the image bakes the extension, so a missing one is a broken image, and a skipped answer check
        # would let every engine "pass" without being compared with anything.
        pytest.fail(f"DuckDB tpch extension not available (FD_DUCKDB_EXTENSION_DIR): {exc}")
