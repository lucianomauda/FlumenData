"""Every engine that needs no stack answers the 22 queries on local files (scale factor 0.01) and matches the official
answer. The three engines that need the stack (Spark cluster, Trino) and the S3 paths are checked by the stack session
of task 4.2 (one validation log per engine)."""

from __future__ import annotations

import pytest
from flumendata_bench import validate
from flumendata_bench.engines import engine_class
from flumendata_bench.source import DataSource

LOCAL_ENGINES = ["duckdb", "datafusion", "daft", "polars", "polars_float64", "pandas", "spark_local", "sail"]


@pytest.fixture(scope="module", params=LOCAL_ENGINES)
def engine(request, scenario, data_dir):
    instance = engine_class(request.param)(scenario, DataSource.local(0.01, data_dir))
    instance.setup()
    try:
        instance.load()
        yield instance
    finally:
        instance.teardown()
        instance.cleanup_scratch()


@pytest.mark.parametrize("query", range(1, 23), ids=lambda n: f"q{n:02d}")
def test_matches_official_answer(engine, answers, query):
    result = engine.run_query(query)
    verdict = validate.compare(query, result.columns, result.rows, answers.answer(0.01, query))
    assert verdict.passed, f"{engine.name} q{query:02d}: {verdict.detail}"


def test_versions_and_settings_are_recorded(engine):
    assert engine.versions()
    assert engine.settings()


def test_daft_cannot_read_tpchgen_files_itself(data_dir):
    """Canary for the deviation of `daft_engine.py`: Daft 0.7.26's own reader fails on the Utf8View strings of the
    tpchgen-cli files, so the adapter reads with pyarrow. When this test fails, Daft can read the files: remove the
    deviation (read with `daft.read_parquet`, report the reads as lazy)."""
    import daft

    with pytest.raises(Exception, match="Utf8View"):  # noqa: B017 - the exception type is Daft's
        daft.read_parquet(str(data_dir / "nation" / "nation.parquet")).collect()
