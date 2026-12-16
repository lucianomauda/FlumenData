"""Trino (profile `sql`) over the tables Spark creates.

Skipped as a whole when `trino` is not among the running services (`just test` passes them in
RUNNING_SERVICES, so the core alone stays green). When it IS listed there, the module runs and an
unreachable Trino FAILS: a silent skip would hide a broken service. Without the variable (a plain
pytest run) nothing optional is expected, and the module skips.

Spark creates Delta tables (database of this run at the default location, never an
explicit LOCATION), Trino reads them with the same rows, Trino writes and Spark reads the
result back, and the `hive` catalog sees the same database.

ADR-003: Spark Connect is the main writer of shared tables; Trino may write one that Spark
also writes (tested separately). These tests stay simple: every table is written by one
engine at a time, and the run's database is the suite's own.

The Trino client (DBAPI over HTTP) is used instead of a raw HTTP call: it follows the
statement protocol (paging, retries, types) that a hand-written client would have to repeat.
"""

from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.request
import uuid

import pytest
import trino.dbapi as trino_dbapi
from trino.exceptions import TrinoQueryError

HOST, PORT = "trino", 8080

_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    "trino" not in _running, reason="trino is not among the running services (profile `sql` is off)"
)


def _connect(catalog: str = "delta", user: str = "fdsmoke"):
    return trino_dbapi.connect(host=HOST, port=PORT, user=user, catalog=catalog, http_scheme="http")


def tq(sql: str, catalog: str = "delta", user: str = "fdsmoke") -> list[tuple]:
    """Run one statement on Trino (as the smoke-test user unless told otherwise) and return its rows."""
    cur = _connect(catalog, user).cursor()
    cur.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


def http_status(method: str, path: str, user: str, body: bytes | None = None) -> int:
    """Status of one call to Trino's REST interface; the user is the one the client claims (no authentication)."""
    request = urllib.request.Request(
        f"http://{HOST}:{PORT}{path}", data=body, method=method, headers={"X-Trino-User": user}
    )
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as err:
        return err.code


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
    # `delta_ro` and `hive_ro` are the read-only twins that Superset's user reads through (task 2.4).
    names = {r[0] for r in tq("SHOW CATALOGS")}
    assert names == {"delta", "delta_ro", "hive", "hive_ro", "system", "tpch"}


def test_catalogs_visible_to_the_superset_user():
    # conf/trino/rules.json: Superset's user sees the read-only twins and the sample data, never the
    # writable `delta` and `hive`.
    assert {r[0] for r in tq("SHOW CATALOGS", "tpch", user="superset")} == {"delta_ro", "hive_ro", "system", "tpch"}


def test_trino_management_interface_follows_the_system_information_rules():
    # `superset` may not read system information; a normal user may read it but not write: a
    # shutdown request needs the `write` right, which no rule grants. The body is ACTIVE, the
    # state the server is already in (never SHUTTING_DOWN), so even a failure of the rule cannot stop it.
    # Both GET resources are @ResourceSecurity(MANAGEMENT_READ) in Trino 484, that is the check
    # checkCanReadSystemInformation. /v1/node does NOT exist in 484 (it is bound only for the legacy
    # node-inventory.type=AIRLIFT_DISCOVERY; the default is ANNOUNCE) and answers 404 to everybody,
    # which proves nothing about the rules, so the test uses /v1/thread (always bound) and
    # /v1/announce (the node list of the ANNOUNCE inventory), and checks that they are no 404.
    for path in ("/v1/thread", "/v1/announce"):
        assert http_status("GET", path, "superset") == 403, path
        assert http_status("GET", path, "fdsmoke") == 200, path
    assert http_status("PUT", "/v1/info/state", "fdsmoke", b'"ACTIVE"') == 403
    assert http_status("PUT", "/v1/info/state", "superset", b'"ACTIVE"') == 403


def _assert_denied(sql: str, catalog: str, user: str = "fdsmoke") -> None:
    with pytest.raises(TrinoQueryError) as exc:
        tq(sql, catalog, user)
    assert exc.value.error_name == "PERMISSION_DENIED", (user, sql, exc.value.error_name, str(exc.value))


@pytest.fixture
def ro_tables(spark, mdb):
    """A Delta table and a Parquet table made by Spark, for the read-only catalogs' tests."""
    delta_name, parquet_name = "t_ro_delta", "t_ro_parquet"
    for name, fmt in ((delta_name, "delta"), (parquet_name, "parquet")):
        spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")
        spark.sql(f"CREATE TABLE {mdb}.{name} (id INT, v STRING) USING {fmt}")
        spark.sql(f"INSERT INTO {mdb}.{name} VALUES (1, 'a')")
    yield mdb, delta_name, parquet_name
    for name in (delta_name, parquet_name):
        spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")


def test_read_only_catalogs_refuse_every_write_even_for_a_normal_user(ro_tables):
    """`delta_ro` and `hive_ro` are read-only in the CONNECTOR (delta.security=READ_ONLY,
    hive.security=read-only), not by a rule: the smoke-test user, who may do anything in `delta` and
    `hive`, is refused in them too, for both table formats. This is what stops table procedures."""
    mdb, delta_name, parquet_name = ro_tables
    new_schema = f"fdsmoke_{uuid.uuid4().hex[:8]}"  # a name the leftover sweep matches
    try:
        for catalog in ("delta_ro", "hive_ro"):
            for name in (delta_name, parquet_name):
                table = f"{catalog}.{mdb}.{name}"
                for sql in (
                    f"INSERT INTO {table} VALUES (2, 'b')",
                    f"DELETE FROM {table} WHERE id = 1",
                    f"ALTER TABLE {table} ADD COLUMN extra integer",
                    f"ALTER TABLE {table} EXECUTE optimize",
                    f"EXECUTE IMMEDIATE 'ALTER TABLE {table} EXECUTE optimize'",
                    f"DROP TABLE {table}",
                ):
                    _assert_denied(sql, catalog)
            _assert_denied(f"CREATE TABLE {catalog}.{mdb}.t_ro_new (a integer)", catalog)
            _assert_denied(f"CREATE SCHEMA {catalog}.{new_schema}", catalog)
            _assert_denied(f"CALL {catalog}.system.flush_metadata_cache()", catalog)
    finally:
        # Only does something if a refusal above ever fails to hold.
        tq(f"DROP SCHEMA IF EXISTS delta.{new_schema}")
    # Nothing changed.
    assert tq(f"SELECT id, v FROM delta.{mdb}.{delta_name}") == [(1, "a")]
    assert tq(f"SELECT id, v FROM hive.{mdb}.{parquet_name}", "hive") == [(1, "a")]
    assert "t_ro_new" not in {r[0] for r in tq(f"SHOW TABLES FROM delta.{mdb}")}
    # The same user still writes in the writable catalogs and may call their procedures.
    tq(f"INSERT INTO delta.{mdb}.{delta_name} VALUES (2, 'b')")
    assert tq(f"SELECT count(*) FROM delta.{mdb}.{delta_name}") == [(2,)]
    tq("CALL delta.system.flush_metadata_cache()")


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
