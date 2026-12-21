"""Spark Declarative Pipelines (plan task 2.2).

Two parts.

1. The medallion example (pipelines/medallion/). The tests container does not mount
   pipelines/ (its bind mounts are fixed by scripts/check-pins.sh), so `just pipeline-run`
   runs the example and these tests verify its result: the three layers, the row counts
   and the gold figures of the committed CSV (computed from data/orders_raw.csv with plain
   Python; the numbers below are the check, not a copy of the SQL), and that the layer
   databases have the default location. They skip when the example has not been run on this
   stack. Idempotency (a second `just pipeline-run` leaves the same tables and counts) is
   checked by CI, which runs `just pipeline-run` twice before these exact counts, and by
   part 2 for the engine.

2. The engine: a tiny pipeline written by the test into a temporary directory, run TWICE
   with the same client as `just pipeline-run` (`python -m pyspark.pipelines.cli`, a Spark
   Connect client: the server is the only driver, ADR-003). Each test writes only into its
   own smoke database (default location), so nothing outside `fdsmoke_*` is touched.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from decimal import Decimal

import pytest
from conftest import MARKER_PROPERTY, _drop_database, delete_prefix

# ---- 1. the medallion example, after `just pipeline-run` -------------------------------

BRONZE_ROWS = 312  # 300 orders + 12 delivered twice
SILVER_ROWS = 294  # one row per order_id (12 duplicates collapsed), 6 invalid rows dropped
GOLD_DAYS = 31
GOLD_COUNTRY_PRODUCT = 30
GOLD_REVENUE = Decimal("161107.50")  # cancelled orders excluded
GOLD_UNITS = 719
GERMANY_REVENUE = Decimal("20871.30")
TOP_DAY = ("2026-11-12", 17, 54, Decimal("14163.50"))
LAYERS = {
    "medallion_bronze": {"orders_raw"},
    "medallion_silver": {"orders"},
    "medallion_gold": {"daily_sales", "sales_by_country_product"},
}


@pytest.fixture(scope="module")
def medallion(spark):
    if not spark.catalog.tableExists("medallion_gold.daily_sales"):
        pytest.skip("run `just pipeline-run` first: the medallion example has not been run on this stack")


def count(spark, name):
    return spark.sql(f"SELECT count(*) FROM {name}").collect()[0][0]


def test_medallion_layers_exist(spark, medallion):
    for database, expected in LAYERS.items():
        names = {r["tableName"] for r in spark.sql(f"SHOW TABLES IN {database}").collect()}
        assert names == expected, database
        for table in expected:
            detail = spark.sql(f"DESCRIBE DETAIL {database}.{table}").collect()[0]
            assert detail["format"] == "delta", f"{database}.{table}"


def test_medallion_databases_have_no_explicit_location(spark, medallion):
    """The databases are in the default place (the warehouse): the pipeline never sets a LOCATION."""
    for database in LAYERS:
        info = {r[0]: r[1] for r in spark.sql(f"DESCRIBE DATABASE {database}").collect()}
        assert info["Location"] == f"s3a://lakehouse/warehouse/{database}.db", info


def test_medallion_row_counts(spark, medallion):
    assert count(spark, "medallion_bronze.orders_raw") == BRONZE_ROWS
    assert count(spark, "medallion_silver.orders") == SILVER_ROWS
    assert count(spark, "medallion_gold.daily_sales") == GOLD_DAYS
    assert count(spark, "medallion_gold.sales_by_country_product") == GOLD_COUNTRY_PRODUCT


def test_medallion_silver_is_clean(spark, medallion):
    stats = spark.sql(
        "SELECT count(DISTINCT order_id), sum(CAST(quantity <= 0 AS INT)), sum(CAST(unit_price < 0 AS INT)), "
        "sum(CAST(customer_id IS NULL AS INT)), count(DISTINCT country) FROM medallion_silver.orders"
    ).collect()[0]
    assert tuple(stats) == (SILVER_ROWS, 0, 0, 0, 5)
    quantity = spark.sql("DESCRIBE medallion_silver.orders").where("col_name = 'quantity'").collect()[0]
    assert quantity["data_type"] == "int"
    countries = {r[0] for r in spark.sql("SELECT DISTINCT country FROM medallion_silver.orders").collect()}
    assert countries == {"Brazil", "Canada", "Germany", "Japan", "Portugal"}


def test_medallion_gold_figures(spark, medallion):
    daily = spark.sql("SELECT sum(revenue), sum(units) FROM medallion_gold.daily_sales").collect()[0]
    assert (daily[0], daily[1]) == (GOLD_REVENUE, GOLD_UNITS)
    by_cp = spark.sql("SELECT sum(revenue), sum(units) FROM medallion_gold.sales_by_country_product").collect()[0]
    assert (by_cp[0], by_cp[1]) == (GOLD_REVENUE, GOLD_UNITS)
    germany = spark.sql(
        "SELECT sum(revenue) FROM medallion_gold.sales_by_country_product WHERE country = 'Germany'"
    ).collect()[0][0]
    assert germany == GERMANY_REVENUE
    top = spark.sql(
        "SELECT CAST(order_date AS STRING), orders, units, revenue FROM medallion_gold.daily_sales "
        "ORDER BY revenue DESC LIMIT 1"
    ).collect()[0]
    assert tuple(top) == TOP_DAY


# ---- 2. the engine: a pipeline run twice from this container ---------------------------

SPEC = """\
name: fdsmoke-pipeline
storage: s3a://{bucket}/fdsmoke/{run_id}/pipelines/mini
database: {db}
configuration:
  spark.sql.sources.default: delta
libraries:
  - glob:
      include: transformations/**
"""

PY_DEFINITION = """\
from pyspark import pipelines as dp


@dp.materialized_view(name="{db}.bronze_numbers")
def bronze_numbers():
    return spark.range(1, 101).selectExpr("id", "id % 7 AS bucket")  # noqa: F821
"""

SQL_DEFINITION = """\
CREATE MATERIALIZED VIEW {db}.gold_buckets AS
SELECT bucket, count(*) AS n, sum(id) AS total FROM {db}.bronze_numbers GROUP BY bucket;
"""


@pytest.fixture
def mini(spark, s3, bucket, tmp_path):
    """A fresh smoke database (default location, marker property) with a tiny pipeline for it.

    Yields (database, run) where run(command) starts the CLI. Function scoped: every test gets
    its own database, so no test depends on another and `-k` runs any of them alone. The
    database and its warehouse directory are removed afterwards.
    """
    name = f"fdsmoke_{uuid.uuid4().hex[:8]}"
    spark.sql(
        f"CREATE DATABASE {name} COMMENT 'FlumenData smoke tests (pipelines)' "
        f"WITH DBPROPERTIES ('{MARKER_PROPERTY}'='true', 'flumendata.created'='{int(time.time())}')"
    )
    root = tmp_path / "mini"
    (root / "transformations").mkdir(parents=True)
    fmt = {"db": name, "bucket": bucket, "run_id": name.removeprefix("fdsmoke_")}
    (root / "spark-pipeline.yml").write_text(SPEC.format(**fmt))
    (root / "transformations" / "bronze.py").write_text(PY_DEFINITION.format(**fmt))
    (root / "transformations" / "gold.sql").write_text(SQL_DEFINITION.format(**fmt))

    def run(command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "pyspark.pipelines.cli", command, "--spec", str(root / "spark-pipeline.yml")],
            capture_output=True,
            text=True,
            timeout=500,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    try:
        yield name, run
    finally:
        try:
            _drop_database(spark, name)
        finally:
            delete_prefix(s3, bucket, f"fdsmoke/{name.removeprefix('fdsmoke_')}/")
            delete_prefix(s3, bucket, f"warehouse/{name}.db/")


def snapshot(spark, db):
    return {
        name: sorted(map(tuple, spark.sql(f"SELECT * FROM {db}.{name}").collect()))
        for name in ("bronze_numbers", "gold_buckets")
    }


def test_pipeline_dry_run_writes_nothing(spark, mini):
    db, run = mini
    result = run("dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not spark.sql(f"SHOW TABLES IN {db}").collect(), "a dry run must not create tables"


def test_pipeline_run_twice_is_idempotent(spark, mini):
    db, run = mini
    first = run("run")
    assert first.returncode == 0, first.stdout + first.stderr
    before = snapshot(spark, db)
    assert len(before["bronze_numbers"]) == 100
    per_bucket = {b: n for b, n, _total in before["gold_buckets"]}
    assert per_bucket == {b: len([i for i in range(1, 101) if i % 7 == b]) for b in range(7)}
    assert sum(t for _b, _n, t in before["gold_buckets"]) == 5050

    second = run("run")
    assert second.returncode == 0, second.stdout + second.stderr
    assert snapshot(spark, db) == before
    assert {r["tableName"] for r in spark.sql(f"SHOW TABLES IN {db}").collect()} == {"bronze_numbers", "gold_buckets"}


def test_pipeline_tables_are_delta_in_the_warehouse(spark, mini):
    db, run = mini
    result = run("run")
    assert result.returncode == 0, result.stdout + result.stderr
    for table in ("bronze_numbers", "gold_buckets"):
        detail = spark.sql(f"DESCRIBE DETAIL {db}.{table}").collect()[0]
        assert detail["format"] == "delta"
        assert detail["location"].startswith(f"s3a://lakehouse/warehouse/{db}.db/")

