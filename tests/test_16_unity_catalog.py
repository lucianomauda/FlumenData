"""Unity Catalog OSS (profile `uc`, experimental, ADR 0012) through Spark Connect.

Skipped as a whole when `unity-catalog` is not among the running services (`just test` passes them in
RUNNING_SERVICES, so the core alone stays green). When it IS listed there, an unreachable server FAILS.

The tests container sits on the client network only; the UC server is on the engine network and has no
published port, so everything here goes through Spark Connect, like a notebook would. The catalog is
registered at runtime in the session (`spark.sql.catalog.uc`), so the default configuration of the
cluster stays the HMS + Delta one; the last test proves that.

Everything is written under the schema `uc.fdsmoke_<run id>` (managed Delta tables, no LOCATION, which
UC places under its catalog root `s3://lakehouse/uc/`); the server removes the files of a dropped
managed table by itself after its cleanup delay.
"""

from __future__ import annotations

import os

import pytest

_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    "unity-catalog" not in _running, reason="unity-catalog is not among the running services (profile `uc` is off)"
)

CATALOG = "uc"


@pytest.fixture(scope="module")
def uc_spark(spark):
    """The shared session with the `uc` catalog registered (inert for every other test: they use spark_catalog)."""
    spark.conf.set(f"spark.sql.catalog.{CATALOG}", "io.unitycatalog.spark.UCSingleCatalog")
    spark.conf.set(f"spark.sql.catalog.{CATALOG}.uri", "http://unity-catalog:8080")
    spark.conf.set(f"spark.sql.catalog.{CATALOG}.token", "")
    return spark


@pytest.fixture(scope="module")
def uc_schema(uc_spark, run_id):
    name = f"fdsmoke_{run_id}"
    assert name.startswith("fdsmoke_")
    uc_spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{name}")
    yield f"{CATALOG}.{name}"
    uc_spark.sql(f"DROP SCHEMA IF EXISTS {CATALOG}.{name} CASCADE")


def test_server_answers(uc_spark):
    """The server is up, the bootstrap created the catalog, and the connector can list it."""
    # Listing the schemas is a request to the server: it fails when the server or the catalog `uc` (created by the
    # bootstrap) is missing. The catalog has no schema until a test creates one.
    assert isinstance(uc_spark.sql(f"SHOW SCHEMAS IN {CATALOG}").collect(), list)
    # Once it was used the catalog is listed next to the default one.
    assert CATALOG in {r[0] for r in uc_spark.sql("SHOW CATALOGS").collect()}


def test_managed_table_round_trip(uc_spark, uc_schema):
    """Create, insert, update, read, time travel and drop a managed Delta table in the 3-level namespace."""
    t = f"{uc_schema}.t1"
    uc_spark.sql(f"CREATE TABLE {t} (id BIGINT, v STRING) USING delta")
    try:
        uc_spark.sql(f"INSERT INTO {t} VALUES (1, 'a'), (2, 'b'), (3, 'c')")
        uc_spark.sql(f"UPDATE {t} SET v = 'z' WHERE id = 2")
        rows = {r[0]: r[1] for r in uc_spark.sql(f"SELECT id, v FROM {t}").collect()}
        assert rows == {1: "a", 2: "z", 3: "c"}
        # Version 0 is the empty table, 1 the insert (the exact numbers depend on the catalog-managed
        # commit protocol, so compare against the history instead of fixed numbers).
        history = uc_spark.sql(f"DESCRIBE HISTORY {t}").collect()
        insert_version = min(r["version"] for r in history if r["operation"] == "WRITE")
        old = {r[0]: r[1] for r in uc_spark.sql(f"SELECT id, v FROM {t} VERSION AS OF {insert_version}").collect()}
        assert old == {1: "a", 2: "b", 3: "c"}
        location = [r for r in uc_spark.sql(f"DESCRIBE EXTENDED {t}").collect() if r[0] == "Location"][0][1]
        assert location.startswith("s3://lakehouse/uc/"), location
    finally:
        uc_spark.sql(f"DROP TABLE IF EXISTS {t}")


def test_default_catalog_untouched(uc_spark):
    """Registering `uc` changes neither the default catalog nor the HMS: both are visible side by side."""
    assert uc_spark.catalog.currentCatalog() == "spark_catalog"
    catalogs = {r[0] for r in uc_spark.sql("SHOW CATALOGS").collect()}
    assert "spark_catalog" in catalogs
    assert uc_spark.sql("SHOW DATABASES").count() >= 1
