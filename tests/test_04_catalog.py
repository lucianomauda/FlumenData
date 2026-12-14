"""Hive Metastore catalog through the Hive 4.1 client shim.

Covers what the jar pruning of task 1.4 never exercised (partitions, table rename, views,
statistics, drop and re-create) and the Hive 4 metadata transformer, which is switched off
in conf/hive/metastore-site.xml: left on, it stores a managed Spark table (non-transactional)
as EXTERNAL with TRANSLATED_TO_EXTERNAL and external.table.purge=TRUE, and then a rename
loses the table's data from Spark's point of view and TRUNCATE is refused. With it off, a
managed table stays MANAGED, as with Hive 2.3 and 3.

Everything lives in the database of this run (conftest.py).
"""

from __future__ import annotations

import re

import pytest
from pyspark.errors import AnalysisException, SparkRuntimeException


def rows(spark, sql):
    return [tuple(r) for r in spark.sql(sql).collect()]


def describe(spark, name):
    """DESCRIBE EXTENDED as {key: value} (detail section only)."""
    out = {}
    for r in spark.sql(f"DESCRIBE EXTENDED {name}").collect():
        if r[0] and r[1] is not None:
            out.setdefault(r[0], r[1])
    return out


def columns(spark, name):
    """Column names of `db.table` through the catalog API (the metastore, not a query)."""
    database, table = name.split(".")
    return [c.name for c in spark.catalog.listColumns(f"{database}.{table}")]


def keys_under(s3, bucket, prefix):
    out = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        out += [o["Key"] for o in page.get("Contents", [])]
    return out


def location_prefix(location, bucket):
    assert location.startswith(f"s3a://{bucket}/"), location
    return location.removeprefix(f"s3a://{bucket}/").rstrip("/") + "/"


def _table_factory(spark, database, request):
    created = []

    def make(suffix):
        stem = re.sub(r"\W+", "_", request.node.name.removeprefix("test_"))[:30]
        name = f"{database}.{stem}_{suffix}"
        created.append(name)
        spark.sql(f"DROP TABLE IF EXISTS {name}")
        return name

    try:
        yield make
    finally:
        for name in created:
            spark.sql(f"DROP TABLE IF EXISTS {name}")


@pytest.fixture
def tbl(spark, db, request):
    """Table names created through tbl(suffix) in the run's database (explicit LOCATION); all dropped after the test."""
    yield from _table_factory(spark, db, request)


@pytest.fixture
def mtbl(spark, mdb, request):
    """Like tbl, in the database at the default location: the one for managed-table semantics."""
    yield from _table_factory(spark, mdb, request)


# ---- databases and listing ---------------------------------------------------------------


def test_database_is_listed_and_described(spark, db, bucket, run_id):
    assert db in [r[0] for r in spark.sql("SHOW DATABASES").collect()]
    info = {r[0]: r[1] for r in spark.sql(f"DESCRIBE DATABASE EXTENDED {db}").collect()}
    assert info["Location"] == f"s3a://{bucket}/fdsmoke/{run_id}/db"
    assert info["Owner"] == "spark"


def test_catalog_api_lists_what_sql_created(spark, db, tbl):
    name = tbl("api")
    spark.sql(f"CREATE TABLE {name} (id INT, name STRING) USING parquet")
    short = name.split(".")[1]
    assert short in [t.name for t in spark.catalog.listTables(db)]
    assert columns(spark, name) == ["id", "name"]
    assert spark.catalog.tableExists(name)
    assert not spark.catalog.tableExists(f"{db}.does_not_exist")


# ---- managed tables: CREATE -> DESCRIBE EXTENDED -> DROP -> re-CREATE ------------------------


@pytest.mark.parametrize("provider", ["parquet", "delta"])
def test_create_describe_drop_recreate(spark, s3, bucket, mtbl, provider):
    name = mtbl(provider)
    spark.sql(f"CREATE TABLE {name} (id INT, name STRING) USING {provider}")
    spark.sql(f"INSERT INTO {name} VALUES (1, 'a'), (2, 'b')")

    info = describe(spark, name)
    assert info["Provider"] == provider
    assert info["Type"] == "MANAGED", "the metadata transformer is off: no translation to EXTERNAL"
    assert "TRANSLATED_TO_EXTERNAL" not in info.get("Table Properties", "")
    prefix = location_prefix(info["Location"], bucket)
    assert keys_under(s3, bucket, prefix), "the data is under the table location"

    spark.sql(f"DROP TABLE {name}")
    assert not spark.catalog.tableExists(name)
    assert keys_under(s3, bucket, prefix) == [], "DROP of a managed table removes the data: a re-created table is empty"

    spark.sql(f"CREATE TABLE {name} (id INT, name STRING, extra DOUBLE) USING {provider}")
    assert spark.sql(f"SELECT count(*) FROM {name}").collect()[0][0] == 0
    assert columns(spark, name) == ["id", "name", "extra"]
    spark.sql(f"INSERT INTO {name} VALUES (9, 'z', 0.5)")
    assert rows(spark, f"SELECT id FROM {name}") == [(9,)]


def test_create_if_not_exists_and_duplicate_create(spark, tbl):
    name = tbl("dup")
    spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")
    spark.sql(f"CREATE TABLE IF NOT EXISTS {name} (id INT, other STRING) USING parquet")
    assert columns(spark, name) == ["id"]
    with pytest.raises(AnalysisException, match="TABLE_OR_VIEW_ALREADY_EXISTS"):
        spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")


# ---- partitioned tables ---------------------------------------------------------------------


def test_partitioned_parquet_table(spark, tbl):
    name = tbl("part")
    spark.sql(f"CREATE TABLE {name} (id INT, region STRING) USING parquet PARTITIONED BY (region)")
    spark.sql(f"INSERT INTO {name} VALUES (1, 'eu'), (2, 'us'), (3, 'eu')")
    assert sorted(rows(spark, f"SHOW PARTITIONS {name}")) == [("region=eu",), ("region=us",)]
    # partition pruning returns the right rows
    assert rows(spark, f"SELECT id FROM {name} WHERE region = 'eu' ORDER BY id") == [(1,), (3,)]
    # partition DDL goes through the metastore
    spark.sql(f"ALTER TABLE {name} ADD PARTITION (region='ap')")
    assert ("region=ap",) in rows(spark, f"SHOW PARTITIONS {name}")
    spark.sql(f"ALTER TABLE {name} DROP PARTITION (region='ap')")
    assert ("region=ap",) not in rows(spark, f"SHOW PARTITIONS {name}")
    # dynamic partition overwrite of one partition
    spark.sql(f"INSERT OVERWRITE {name} PARTITION (region='eu') SELECT 10")
    assert sorted(rows(spark, f"SELECT id, region FROM {name}")) == [(2, "us"), (10, "eu")]


def test_partitioned_delta_table(spark, tbl):
    name = tbl("dpart")
    spark.sql(f"CREATE TABLE {name} (id INT, region STRING) USING delta PARTITIONED BY (region)")
    spark.sql(f"INSERT INTO {name} VALUES (1, 'eu'), (2, 'us'), (3, 'eu')")
    detail = spark.sql(f"DESCRIBE DETAIL {name}").collect()[0]
    assert list(detail["partitionColumns"]) == ["region"]
    assert rows(spark, f"SELECT id FROM {name} WHERE region = 'us'") == [(2,)]


def test_partitioned_table_with_many_partitions(spark, tbl):
    """Partition metadata for a few hundred partitions goes through the metastore in one call."""
    name = tbl("many")
    spark.sql(f"CREATE TABLE {name} (id BIGINT, p INT) USING parquet PARTITIONED BY (p)")
    spark.range(300).selectExpr("id", "cast(id as int) as p").write.mode("append").insertInto(name)
    assert len(rows(spark, f"SHOW PARTITIONS {name}")) == 300
    assert rows(spark, f"SELECT count(*) FROM {name} WHERE p BETWEEN 10 AND 19") == [(10,)]


# ---- statistics ---------------------------------------------------------------------------------


def test_analyze_table_statistics(spark, tbl):
    name = tbl("stats")
    spark.sql(f"CREATE TABLE {name} (id INT, region STRING) USING parquet PARTITIONED BY (region)")
    spark.sql(f"INSERT INTO {name} VALUES (1, 'eu'), (2, 'us'), (3, 'eu')")
    spark.sql(f"ANALYZE TABLE {name} COMPUTE STATISTICS")
    assert "3 rows" in describe(spark, name)["Statistics"]
    spark.sql(f"ANALYZE TABLE {name} COMPUTE STATISTICS FOR COLUMNS id")
    col = {r[0]: r[1] for r in spark.sql(f"DESCRIBE EXTENDED {name} id").collect()}
    assert (col["min"], col["max"], col["num_nulls"], col["distinct_count"]) == ("1", "3", "0", "3")


# ---- views ----------------------------------------------------------------------------------------


def test_persistent_view_lifecycle(spark, db, tbl):
    base = tbl("vbase")
    view = f"{db}.v_{base.split('.')[1][-12:]}"
    renamed = view + "_r"
    spark.sql(f"DROP VIEW IF EXISTS {view}")
    spark.sql(f"DROP VIEW IF EXISTS {renamed}")
    spark.sql(f"CREATE TABLE {base} (id INT, region STRING) USING parquet")
    spark.sql(f"INSERT INTO {base} VALUES (1, 'eu'), (2, 'us'), (3, 'eu')")
    try:
        spark.sql(f"CREATE VIEW {view} AS SELECT region, count(*) AS n FROM {base} GROUP BY region")
        assert sorted(rows(spark, f"SELECT * FROM {view}")) == [("eu", 2), ("us", 1)]
        info = describe(spark, view)
        assert info["Type"] == "VIEW"
        assert base in info["View Text"]
        # the view is a metastore object: a new definition replaces it
        spark.sql(f"ALTER VIEW {view} AS SELECT DISTINCT region FROM {base}")
        assert sorted(rows(spark, f"SELECT * FROM {view}")) == [("eu",), ("us",)]
        spark.sql(f"ALTER VIEW {view} RENAME TO {renamed}")
        assert view.split(".")[1] not in [v.viewName for v in spark.sql(f"SHOW VIEWS IN {db}").collect()]
        assert renamed.split(".")[1] in [v.viewName for v in spark.sql(f"SHOW VIEWS IN {db}").collect()]
    finally:
        spark.sql(f"DROP VIEW IF EXISTS {view}")
        spark.sql(f"DROP VIEW IF EXISTS {renamed}")
    assert not spark.catalog.tableExists(renamed)


def test_view_over_delta_table_and_temp_view(spark, db, tbl):
    base = tbl("dview")
    view = f"{db}.dv_{base.split('.')[1][-12:]}"
    spark.sql(f"CREATE TABLE {base} (id INT) USING delta")
    spark.sql(f"INSERT INTO {base} VALUES (1), (2)")
    try:
        spark.sql(f"CREATE OR REPLACE VIEW {view} AS SELECT sum(id) AS s FROM {base}")
        assert rows(spark, f"SELECT s FROM {view}") == [(3,)]
        spark.sql(f"CREATE OR REPLACE TEMPORARY VIEW fdsmoke_tmp AS SELECT * FROM {base} WHERE id > 1")
        assert rows(spark, "SELECT * FROM fdsmoke_tmp") == [(2,)]
    finally:
        spark.sql(f"DROP VIEW IF EXISTS {view}")
        spark.sql("DROP VIEW IF EXISTS fdsmoke_tmp")


# ---- table rename -------------------------------------------------------------------------------


def test_rename_external_table_keeps_data(spark, db, base_path, tbl):
    """A table registered at an explicit LOCATION keeps its location when renamed."""
    old, new = tbl("extold"), tbl("extnew")
    path = f"{base_path}/rename_ext"
    spark.range(7).write.format("delta").save(path)
    spark.sql(f"CREATE TABLE {old} USING delta LOCATION '{path}'")
    spark.sql(f"ALTER TABLE {old} RENAME TO {new}")
    assert not spark.catalog.tableExists(old)
    assert spark.sql(f"SELECT count(*) FROM {new}").collect()[0][0] == 7


@pytest.mark.parametrize("provider", ["parquet", "delta"])
def test_rename_managed_table_keeps_data(spark, mtbl, provider):
    old, new = mtbl(f"{provider}old"), mtbl(f"{provider}new")
    spark.sql(f"CREATE TABLE {old} (id INT) USING {provider}")
    spark.sql(f"INSERT INTO {old} VALUES (1), (2), (3)")
    spark.sql(f"ALTER TABLE {old} RENAME TO {new}")
    assert not spark.catalog.tableExists(old)
    assert spark.sql(f"SELECT count(*) FROM {new}").collect()[0][0] == 3
    assert rows(spark, f"SELECT id FROM {new} ORDER BY id") == [(1,), (2,), (3,)]
    assert describe(spark, new)["Type"] == "MANAGED"


def test_rename_managed_table_never_loses_the_data_files(spark, s3, bucket, mtbl):
    """Whatever the catalog says after a rename, the data files must still exist (no deletion)."""
    old, new = mtbl("keepold"), mtbl("keepnew")
    spark.sql(f"CREATE TABLE {old} (id INT) USING parquet")
    spark.sql(f"INSERT INTO {old} VALUES (1), (2), (3)")
    old_prefix = location_prefix(describe(spark, old)["Location"], bucket)
    new_prefix = old_prefix.rsplit("/", 2)[0] + "/" + new.split(".")[1] + "/"
    spark.sql(f"ALTER TABLE {old} RENAME TO {new}")
    found = keys_under(s3, bucket, old_prefix) + keys_under(s3, bucket, new_prefix)
    files = [k for k in found if k.endswith(".parquet")]
    assert files, "the renamed table's data files are gone from storage"
    # a new table object at the old name is a different table, not a view of the old data
    spark.sql(f"CREATE TABLE {old} (id INT) USING parquet")
    assert spark.sql(f"SELECT count(*) FROM {old}").collect()[0][0] == 0


# ---- other metastore writes (alter_table / alter_partition) ----------------------------------


def test_alter_table_properties_comment_and_columns(spark, tbl):
    name = tbl("alter")
    spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")
    spark.sql(f"ALTER TABLE {name} SET TBLPROPERTIES ('flumendata.owner'='tests')")
    assert "flumendata.owner=tests" in describe(spark, name)["Table Properties"]
    spark.sql(f"ALTER TABLE {name} UNSET TBLPROPERTIES ('flumendata.owner')")
    assert "flumendata.owner" not in describe(spark, name)["Table Properties"]
    spark.sql(f"ALTER TABLE {name} ADD COLUMNS (note STRING)")
    assert columns(spark, name) == ["id", "note"]
    spark.sql(f"COMMENT ON TABLE {name} IS 'smoke'")
    assert describe(spark, name)["Comment"] == "smoke"


@pytest.mark.parametrize("provider", ["parquet", "delta"])
def test_truncate_managed_table(spark, mtbl, provider):
    """TRUNCATE works on a managed table (it was refused while the table was translated to EXTERNAL)."""
    name = mtbl(f"trunc{provider}")
    spark.sql(f"CREATE TABLE {name} (id INT) USING {provider}")
    spark.sql(f"INSERT INTO {name} VALUES (1), (2)")
    spark.sql(f"TRUNCATE TABLE {name}")
    assert spark.sql(f"SELECT count(*) FROM {name}").collect()[0][0] == 0
    spark.sql(f"INSERT INTO {name} VALUES (3)")
    assert rows(spark, f"SELECT id FROM {name}") == [(3,)]


def test_drop_external_table_keeps_the_data(spark, s3, bucket, base_path, tbl):
    """A table at an explicit LOCATION is EXTERNAL: DROP removes the registration, not the files."""
    name = tbl("extdrop")
    path = f"{base_path}/drop_ext"
    spark.range(5).write.format("parquet").mode("overwrite").save(path)
    spark.sql(f"CREATE TABLE {name} USING parquet LOCATION '{path}'")
    assert describe(spark, name)["Type"] == "EXTERNAL"
    prefix = location_prefix(path, bucket)
    spark.sql(f"DROP TABLE {name}")
    assert not spark.catalog.tableExists(name)
    assert [k for k in keys_under(s3, bucket, prefix) if k.endswith(".parquet")], "the files must survive DROP"


# ---- known limitation: a database created with an explicit LOCATION ---------------------------
#
# Spark creates a managed data source table without a location (only the `path` serde property,
# `<database location>/<table>`), and Hive 4's metastore then picks <warehouse>/<db>.db/<table> for it,
# unless the database has a managed location, which Spark cannot set. They agree only for a database
# without an explicit LOCATION. In the `db` database of this suite (explicit LOCATION) they do not:
# DROP does not remove the data and RENAME makes the table read as empty. Workaround, documented in
# docs/reference/known-limitations.md#explicit-location: give the tables an explicit LOCATION (then
# they are EXTERNAL) or do not create databases with a LOCATION. strict=True: when this stops
# failing, remove the markers.

_LIMITATION = (
    "KNOWN LIMITATION (Hive 4 managed-table location vs Spark's `path` in a database with an explicit "
    "LOCATION; see docs/reference/known-limitations.md#explicit-location). Remove this marker when the stack fixes it."
)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_LIMITATION)
def test_drop_managed_table_in_a_database_with_a_location_removes_the_data(spark, s3, bucket, tbl):
    name = tbl("limdrop")
    spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")
    spark.sql(f"INSERT INTO {name} VALUES (1), (2)")
    prefix = location_prefix(describe(spark, name)["Location"], bucket)
    spark.sql(f"DROP TABLE {name}")
    assert keys_under(s3, bucket, prefix) == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=_LIMITATION)
def test_rename_managed_table_in_a_database_with_a_location_keeps_the_data(spark, tbl):
    old, new = tbl("limold"), tbl("limnew")
    spark.sql(f"CREATE TABLE {old} (id INT) USING parquet")
    spark.sql(f"INSERT INTO {old} VALUES (1), (2), (3)")
    spark.sql(f"ALTER TABLE {old} RENAME TO {new}")
    assert spark.sql(f"SELECT count(*) FROM {new}").collect()[0][0] == 3


@pytest.mark.xfail(strict=True, raises=SparkRuntimeException, reason=_LIMITATION)
def test_recreate_after_drop_in_a_database_with_a_location(spark, tbl):
    """DROP leaves the files (above), so the same name cannot be created again.

    Parquet fails with LOCATION_ALREADY_EXISTS (a SparkRuntimeException over Connect), Delta with
    DELTA_CREATE_TABLE_WITH_NON_EMPTY_LOCATION. The name stays blocked until
    <database location>/<table>/ is deleted with an S3 client.
    """
    name = tbl("limrecreate")
    spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")
    spark.sql(f"INSERT INTO {name} VALUES (1)")
    spark.sql(f"DROP TABLE {name}")
    spark.sql(f"CREATE TABLE {name} (id INT) USING parquet")
