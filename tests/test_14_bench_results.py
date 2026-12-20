"""Task 4.3: the loader of the engine lab (bench/flumendata_bench/load.py) against the real Spark Connect and Delta.

The runner containers never write a table; the loader MERGEs their result files into `bench.results`. These tests use a
table of the run's own database (`<mdb>.results`), never `bench.results`, and a synthetic round written to a temporary
directory: loading it twice must not duplicate a row, and a round that was loaded before it finished is completed by the
next load. The real `bench.results`, when it exists, is only read (columns and duplicate keys)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# compose/tests.yaml mounts ./bench read-only at /bench; the package has no dependency the tests image lacks.
sys.path.insert(0, "/bench")
load = pytest.importorskip("flumendata_bench.load", reason="the harness is not mounted at /bench")


def _line(engine: str, query: int, rep: int, **more) -> dict:
    return {
        "type": "result",
        "round_id": "R-test",
        "round_name": "smoke",
        "round_started_at": "2026-12-18T10:00:00+00:00",
        "run_id": "R-test",
        "engine": engine,
        "scale": 1.0,
        "scenario": "4x4",
        "cpus": 4,
        "memory_bytes": 4 * 2**30,
        "query": query,
        "rep": rep,
        "run_kind": "cold" if rep == 1 else "warm",
        "status": "ok",
        "wall_s": 0.25,
        "cpu_s": 0.5,
        "rows": 4,
        "validation": {"status": "pass"},
        "scenario_applied": True,
        "engine_versions": {"x": "1"},
        "settings": {"threads": 4},
        **more,
    }


def _round(directory: Path, lines: list[dict], done: bool) -> None:
    directory.mkdir(parents=True)
    (directory / "round.json").write_text(
        json.dumps(
            {
                "round_id": "R-test",
                "started_at": "2026-12-18T10:00:00+00:00",
                "round": {"name": "smoke"},
                "host": {"cpu_model": "test"},
                "build": {"git_commit": "abc", "image": "sha256:1"},
                "rustfs_mem_limit": "2147483648",
                "data_manifest_sha256": {"1": "f" * 64},
            }
        )
    )
    (directory / "results.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    if done:
        (directory / "DONE").write_text("{}")


def test_loading_twice_does_not_duplicate_and_a_finished_round_completes_the_row(spark, mdb, tmp_path):
    table = f"{mdb}.results"
    lines = [_line("duckdb", q, rep) for q in (1, 6) for rep in (1, 2)] + [
        _line("polars", 1, 1, status="error", stage="process", error="killed", wall_s=None, rows=None)
    ]
    root = tmp_path / "results"
    _round(root / "R-test", lines[:3], done=False)  # the runner was still running (or was cut off)
    assert load.load_rounds(spark, root, log=lambda _: None, table=table) == 3
    assert spark.table(table).count() == 3
    assert [r[0] for r in spark.sql(f"SELECT DISTINCT round_complete FROM {table}").collect()] == [False]

    # the round ended: the same keys are updated, the new ones are inserted
    (root / "R-test" / "results.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    (root / "R-test" / "DONE").write_text("{}")
    assert load.load_rounds(spark, root, log=lambda _: None, table=table) == 5
    assert spark.table(table).count() == 5
    assert [r[0] for r in spark.sql(f"SELECT DISTINCT round_complete FROM {table}").collect()] == [True]

    # loading again changes nothing
    load.load_rounds(spark, root, log=lambda _: None, table=table)
    assert spark.table(table).count() == 5
    keys = spark.sql(
        f"SELECT round_id, engine, scale, query, rep, count(*) c FROM {table} GROUP BY 1, 2, 3, 4, 5"
    ).collect()
    assert len(keys) == 5 and all(k["c"] == 1 for k in keys)

    # the failed row is a row (nothing is dropped) and the typed columns hold the numbers
    failed = spark.sql(
        f"SELECT status, error, wall_s, validation_status FROM {table} WHERE engine = 'polars'"
    ).collect()
    assert [tuple(r) for r in failed] == [("error", "killed", None, "pass")]
    assert spark.table(table).columns == list(load.NAMES)


def test_a_complete_round_is_not_read_again_unless_reload_is_asked(spark, mdb, tmp_path):
    table = f"{mdb}.results_skip"
    root = tmp_path / "results"
    _round(root / "R-test", [_line("duckdb", q, 1) for q in (1, 6)], done=True)
    assert load.load_rounds(spark, root, log=lambda _: None, table=table) == 2
    # complete in the table: the next load skips it, even when its files changed
    (root / "R-test" / "results.jsonl").write_text(json.dumps(_line("duckdb", 1, 1, wall_s=9.0)) + "\n")
    messages: list[str] = []
    assert load.load_rounds(spark, root, log=messages.append, table=table) == 0
    assert any("skipped" in m for m in messages)
    assert spark.sql(f"SELECT wall_s FROM {table} WHERE query = 1").collect()[0][0] == 0.25
    # --reload reads it again: the key is the same, so the row is updated, not duplicated
    assert load.load_rounds(spark, root, log=lambda _: None, table=table, reload=True) == 1
    assert spark.table(table).count() == 2
    assert spark.sql(f"SELECT wall_s FROM {table} WHERE query = 1").collect()[0][0] == 9.0


def test_a_column_of_an_older_loader_stays_null_and_the_new_columns_are_there(spark, mdb, tmp_path):
    table = f"{mdb}.results_legacy"
    root = tmp_path / "results"
    _round(root / "R-test", [_line("duckdb", 1, 1)], done=True)
    load.ensure_table(spark, table)
    spark.sql(f"ALTER TABLE {table} ADD COLUMNS (server_memory_peak_mib double)")  # a table of the first loader
    assert load.load_rounds(spark, root, log=lambda _: None, table=table) == 1
    row = spark.table(table).collect()[0].asDict()
    assert row["server_memory_peak_mib"] is None and row["engine"] == "duckdb"
    types = dict(spark.table(table).dtypes)
    assert types["server_jvm_used_peak_mib"] == types["server_cgroup_peak_mib"] == "double"
    assert types["package_matches_creation"] == types["data_reference_match"] == types["git_dirty"] == "boolean"
    assert types["image_revision"] == types["round_file_sha256"] == types["rustfs_mem_limit"] == "string"
    assert types["scenario_file_sha256"] == "string"


def test_a_badly_typed_round_is_skipped_and_the_next_one_is_loaded(spark, mdb, tmp_path):
    table = f"{mdb}.results_bad"
    root = tmp_path / "results"
    # the first (oldest) round has an engine that is not a string; the second is good
    _round(root / "20261201T000000Z-bad", [{**_line("duckdb", 1, 1), "engine": ["not", "a", "string"]}], done=True)
    _round(root / "20261202T000000Z-good", [_line("duckdb", 1, 1)], done=True)
    messages: list[str] = []
    skipped: list[str] = []
    assert load.load_rounds(spark, root, log=messages.append, table=table, skipped=skipped) == 1
    assert any("20261201T000000Z-bad" in m and "skipped" in m for m in messages)
    assert skipped == ["'20261201T000000Z-bad'"]
    assert any("FAILED" in m for m in messages)
    assert spark.table(table).count() == 1


def test_a_failed_merge_skips_that_round_loads_the_next_and_reports_the_failure(spark, mdb, tmp_path, monkeypatch):
    table = f"{mdb}.results_merge"
    root = tmp_path / "results"
    _round(root / "20261201T000000Z-first", [_line("duckdb", 1, 1)], done=True)
    _round(root / "20261202T000000Z-second", [_line("duckdb", 1, 1)], done=True)
    real = load.merge_rows

    calls: list[int] = []

    def merge(spark_, rows, table_=table):
        calls.append(1)
        if len(calls) == 1:  # the oldest round is merged first
            raise RuntimeError("the MERGE failed")
        return real(spark_, rows, table_)

    monkeypatch.setattr(load, "merge_rows", merge)
    messages: list[str] = []
    skipped: list[str] = []
    assert load.load_rounds(spark, root, log=messages.append, table=table, skipped=skipped) == 1
    assert skipped == ["'20261201T000000Z-first'"]
    assert spark.table(table).count() == 1  # the second round was loaded
    assert any("FAILED" in m and "20261201T000000Z-first" in m for m in messages)
    assert not any("nothing new" in m for m in messages)


def test_a_single_round_whose_merge_fails_loads_nothing_and_is_named(spark, mdb, tmp_path, monkeypatch):
    table = f"{mdb}.results_only"
    root = tmp_path / "results"
    _round(root / "20261201T000000Z-only", [_line("duckdb", 1, 1)], done=True)

    def merge(spark_, rows, table_=table):
        raise RuntimeError("the MERGE failed")

    monkeypatch.setattr(load, "merge_rows", merge)
    messages: list[str] = []
    skipped: list[str] = []
    assert load.load_rounds(spark, root, log=messages.append, table=table, skipped=skipped) == 0
    assert skipped == ["'20261201T000000Z-only'"]
    assert any("FAILED" in m and "20261201T000000Z-only" in m for m in messages)
    assert not any("nothing new" in m for m in messages)


def test_the_real_results_table_has_the_expected_columns_and_no_duplicate_keys(spark):
    if not spark.catalog.tableExists("bench.results"):
        pytest.skip("no round has been loaded into bench.results yet")
    table = spark.table("bench.results")
    assert set(load.NAMES) <= set(table.columns)
    duplicates = table.groupBy(*load.KEY).count().where("count > 1").count()
    assert duplicates == 0
