"""Trino (profile `sql`) over the tables Spark creates.

Skipped as a whole when `trino` is not among the running services (`just test` passes them in
RUNNING_SERVICES, so the core alone stays green). When it IS listed there, the module runs and an
unreachable Trino FAILS: a silent skip would hide a broken service. Without the variable (a plain
pytest run) nothing optional is expected, and the module skips.

Spark creates Delta tables (database of this run at the default location, never an
explicit LOCATION), Trino reads them with the same rows, Trino writes and Spark reads the
result back, and the `hive` catalog sees the same database.

ADR-003: Trino may write a shared table only when nothing else writes it. These tests respect
it: every table is written by one engine at a time, and the run's database is the suite's own.

The Trino client (DBAPI over HTTP) is used instead of a raw HTTP call: it follows the
statement protocol (paging, retries, types) that a hand-written client would have to repeat.
"""

from __future__ import annotations

import os
import re
import time

import pytest
import trino.dbapi as trino_dbapi
from trino.exceptions import TrinoQueryError

HOST, PORT = "trino", 8080

_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    "trino" not in _running, reason="trino is not among the running services (profile `sql` is off)"
)


def _connect(catalog: str = "delta"):
    return trino_dbapi.connect(host=HOST, port=PORT, user="fdsmoke", catalog=catalog, http_scheme="http")


def tq(sql: str, catalog: str = "delta") -> list[tuple]:
    """Run one statement on Trino and return its rows."""
    cur = _connect(catalog).cursor()
    cur.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


def rows(spark, sql):
    return [tuple(r) for r in spark.sql(sql).collect()]


@pytest.fixture(scope="module", autouse=True)
def _trino_ready():
    """The port answers before the server accepts queries: wait for the first one."""
    deadline = time.time() + 120
    while True:
        try:
            assert tq("SELECT 1") == [(1,)]
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(3)


@pytest.fixture
def table(spark, mdb, request):
    """A fresh table name in the run's default-location database; the database is dropped at
    the end of the session (conftest.py), table by table here so a failure leaves nothing."""
    name = f"t_{re.sub(r'\W+', '_', request.node.name.removeprefix('test_'))[:40]}"
    spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")
    yield f"{mdb}.{name}"
    spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")


def test_catalogs(mdb):
    # Equality, not a subset: a catalog that appears here is a new data source (and a new
    # credential or path) that someone must have reviewed.
    names = {r[0] for r in tq("SHOW CATALOGS")}
    assert names == {"delta", "hive", "system", "tpch"}


def test_catalogs_cannot_be_created_at_runtime():
    # catalog.management=static: a client cannot add a catalog (for example one that reads
    # a file of the container) with CREATE CATALOG.
    with pytest.raises(TrinoQueryError):
        tq("CREATE CATALOG x USING tpch")
    assert "x" not in {r[0] for r in tq("SHOW CATALOGS")}


def test_tpch_without_storage():
    assert tq("SELECT count(*) FROM tpch.tiny.nation") == [(25,)]


def test_spark_database_is_listed_in_both_catalogs(mdb):
    assert (mdb,) in tq("SHOW SCHEMAS", "delta")
    assert (mdb,) in tq("SHOW SCHEMAS", "hive")


def test_trino_reads_a_spark_table(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, name STRING, amount DOUBLE) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'a', 1.5), (2, 'b', 2.5), (3, 'c', 3.5)")
    assert tq(f"SELECT id, name, amount FROM delta.{table} ORDER BY id") == [
        (1, "a", 1.5),
        (2, "b", 2.5),
        (3, "c", 3.5),
    ]
    columns = [r[0] for r in tq(f"DESCRIBE delta.{table}")]
    assert columns == ["id", "name", "amount"]


def test_trino_reads_a_partitioned_table_after_update_delete_merge(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, grp STRING, v STRING) USING delta PARTITIONED BY (grp)")
    spark.sql(f"INSERT INTO {table} VALUES (1,'a','x'), (2,'a','x'), (3,'b','x'), (4,'b','x'), (5,'c','x')")
    spark.sql(f"UPDATE {table} SET v = 'y' WHERE id % 2 = 0")
    spark.sql(f"DELETE FROM {table} WHERE id = 5")
    spark.sql(
        f"MERGE INTO {table} t USING (SELECT * FROM VALUES (3, 'b', 'm'), (6, 'c', 'n') AS s(id, grp, v)) s "
        "ON t.id = s.id WHEN MATCHED THEN UPDATE SET v = s.v "
        "WHEN NOT MATCHED THEN INSERT (id, grp, v) VALUES (s.id, s.grp, s.v)"
    )
    expected = rows(spark, f"SELECT id, grp, v FROM {table} ORDER BY id")
    assert expected == [(1, "a", "x"), (2, "a", "y"), (3, "b", "m"), (4, "b", "y"), (6, "c", "n")]
    assert tq(f"SELECT id, grp, v FROM delta.{table} ORDER BY id") == expected
    # Partition pruning works on the Spark-written log.
    assert tq(f"SELECT count(*) FROM delta.{table} WHERE grp = 'b'") == [(2,)]


def test_trino_reads_a_table_with_deletion_vectors(spark, table):
    spark.sql(
        f"CREATE TABLE {table} (id INT, v STRING) USING delta TBLPROPERTIES ('delta.enableDeletionVectors' = 'true')"
    )
    spark.sql(f"INSERT INTO {table} VALUES (1,'x'), (2,'x'), (3,'x'), (4,'x')")
    spark.sql(f"DELETE FROM {table} WHERE id IN (2, 3)")
    spark.sql(f"UPDATE {table} SET v = 'y' WHERE id = 4")
    expected = rows(spark, f"SELECT id, v FROM {table} ORDER BY id")
    assert expected == [(1, "x"), (4, "y")]
    assert tq(f"SELECT id, v FROM delta.{table} ORDER BY id") == expected


def test_trino_reads_an_older_version_of_a_spark_table(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1)")
    spark.sql(f"INSERT INTO {table} VALUES (2)")
    version = max(r["version"] for r in spark.sql(f"DESCRIBE HISTORY {table}").collect())
    assert tq(f"SELECT id FROM delta.{table} FOR VERSION AS OF {version - 1}") == [(1,)]
    assert tq(f"SELECT id FROM delta.{table} ORDER BY id") == [(1,), (2,)]


def test_hive_catalog_redirects_a_delta_table(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'a'), (2, 'b')")
    assert tq(f"SELECT id, v FROM hive.{table} ORDER BY id", "hive") == [(1, "a"), (2, "b")]
    assert (table.split(".")[1],) in tq(f"SHOW TABLES FROM hive.{table.split('.')[0]}", "hive")


def test_trino_insert_into_a_spark_table_and_spark_reads_it(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'spark')")
    tq(f"INSERT INTO delta.{table} VALUES (2, 'trino'), (3, 'trino')")
    assert rows(spark, f"SELECT id, v FROM {table} ORDER BY id") == [(1, "spark"), (2, "trino"), (3, "trino")]
    # Spark can write again after Trino's commit (the log stays consistent).
    spark.sql(f"INSERT INTO {table} VALUES (4, 'spark')")
    assert tq(f"SELECT count(*) FROM delta.{table}") == [(4,)]


def test_trino_creates_a_table_and_spark_reads_it(spark, mdb, table):
    name = table.split(".")[1]
    tq(f"CREATE TABLE delta.{mdb}.{name} (id bigint, label varchar, ts timestamp(3) with time zone)")
    tq(f"INSERT INTO delta.{mdb}.{name} VALUES (1, 'one', TIMESTAMP '2026-01-02 03:04:05.000 UTC'), (2, 'two', NULL)")
    got = rows(spark, f"SELECT id, label FROM {table} ORDER BY id")
    assert got == [(1, "one"), (2, "two")]
    assert rows(spark, f"SELECT count(*) FROM {table} WHERE ts IS NULL") == [(1,)]
    detail = spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]
    assert detail["format"] == "delta"


def test_trino_ctas_and_spark_reads_it(spark, mdb, table):
    name = table.split(".")[1]
    tq(f"CREATE TABLE delta.{mdb}.{name} AS SELECT nationkey, name FROM tpch.tiny.nation")
    assert rows(spark, f"SELECT count(*), min(nationkey), max(nationkey) FROM {table}") == [(25, 0, 24)]
    # Spark updates what Trino created, and Trino sees the change.
    spark.sql(f"UPDATE {table} SET name = 'X' WHERE nationkey = 0")
    assert tq(f"SELECT name FROM delta.{table} WHERE nationkey = 0") == [("X",)]


def test_delta_catalog_serves_a_parquet_table(spark, table):
    # delta.hive-catalog-name=hive: a Hive-style table found through the delta catalog is
    # served by the hive catalog (the mirror of the redirection tested above).
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING parquet")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'a'), (2, 'b')")
    assert tq(f"SELECT id, v FROM delta.{table} ORDER BY id") == [(1, "a"), (2, "b")]
