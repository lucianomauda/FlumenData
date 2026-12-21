"""Delta Lake: create, insert, update, delete, merge, time travel, maintenance.

Tables are registered in the Hive Metastore (database of this run, see conftest.py) or
written by path under the run's S3 prefix.
"""

from __future__ import annotations

import re
import time

import pytest
from pyspark.errors import AnalysisException, IllegalArgumentException


def rows(spark, sql):
    return [tuple(r) for r in spark.sql(sql).collect()]


@pytest.fixture
def table(spark, db, request):
    """A fresh Delta table name in the run's database (dropped after the test)."""
    name = f"{db}.t_{re.sub(r'\W+', '_', request.node.name.removeprefix('test_'))[:40]}"
    spark.sql(f"DROP TABLE IF EXISTS {name}")
    yield name
    spark.sql(f"DROP TABLE IF EXISTS {name}")


def test_create_insert_select(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, name STRING, amount DOUBLE) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'a', 1.5), (2, 'b', 2.5), (3, 'c', 3.5)")
    assert rows(spark, f"SELECT id, name FROM {table} ORDER BY id") == [(1, "a"), (2, "b"), (3, "c")]
    detail = spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]
    assert detail["format"] == "delta"
    assert detail["location"].startswith("s3a://lakehouse/")


def test_update_and_delete(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'x'), (2, 'x'), (3, 'x'), (4, 'x')")
    spark.sql(f"UPDATE {table} SET v = 'y' WHERE id % 2 = 0")
    assert rows(spark, f"SELECT id, v FROM {table} ORDER BY id") == [(1, "x"), (2, "y"), (3, "x"), (4, "y")]
    spark.sql(f"DELETE FROM {table} WHERE v = 'x'")
    assert rows(spark, f"SELECT id FROM {table} ORDER BY id") == [(2,), (4,)]


def test_merge_upsert(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 'old1'), (2, 'old2')")
    spark.sql(
        f"MERGE INTO {table} t USING (SELECT * FROM VALUES (2, 'new2'), (3, 'new3') AS s(id, v)) s "
        "ON t.id = s.id WHEN MATCHED THEN UPDATE SET v = s.v WHEN NOT MATCHED THEN INSERT (id, v) VALUES (s.id, s.v)"
    )
    assert rows(spark, f"SELECT id, v FROM {table} ORDER BY id") == [(1, "old1"), (2, "new2"), (3, "new3")]


def test_time_travel_by_version_and_history(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")  # version 0
    spark.sql(f"INSERT INTO {table} VALUES (1)")  # version 1
    spark.sql(f"INSERT INTO {table} VALUES (2)")  # version 2
    spark.sql(f"DELETE FROM {table} WHERE id = 1")  # version 3
    assert rows(spark, f"SELECT id FROM {table} VERSION AS OF 1") == [(1,)]
    assert rows(spark, f"SELECT id FROM {table} VERSION AS OF 2 ORDER BY id") == [(1,), (2,)]
    assert rows(spark, f"SELECT id FROM {table}") == [(2,)]
    assert spark.read.option("versionAsOf", 1).table(table).count() == 1
    ops = [r["operation"] for r in spark.sql(f"DESCRIBE HISTORY {table}").orderBy("version").collect()]
    assert ops == ["CREATE TABLE", "WRITE", "WRITE", "DELETE"]


def test_time_travel_by_timestamp(spark, table):
    """TIMESTAMP AS OF resolves by the commit files' modification time (the object store's
    clock), not by the timestamp inside the commit, so the instant is taken between two
    commits, with a margin on both sides."""
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1)")
    time.sleep(3)
    between = spark.sql("SELECT date_format(current_timestamp(), 'yyyy-MM-dd HH:mm:ss.SSS')").collect()[0][0]
    time.sleep(3)
    spark.sql(f"INSERT INTO {table} VALUES (2)")
    assert rows(spark, f"SELECT id FROM {table} TIMESTAMP AS OF '{between}' ORDER BY id") == [(1,)]
    assert rows(spark, f"SELECT id FROM {table} ORDER BY id") == [(1,), (2,)]


def test_restore(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1)")
    spark.sql(f"INSERT INTO {table} VALUES (2)")
    spark.sql(f"RESTORE TABLE {table} TO VERSION AS OF 1")
    assert rows(spark, f"SELECT id FROM {table}") == [(1,)]


def test_schema_enforcement_and_evolution(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1)")
    with pytest.raises(AnalysisException):
        spark.sql(f"INSERT INTO {table} SELECT 2 AS id, 'extra' AS surplus").collect()
    spark.sql(f"ALTER TABLE {table} ADD COLUMNS (note STRING)")
    spark.sql(f"INSERT INTO {table} VALUES (2, 'n')")
    assert rows(spark, f"SELECT id, note FROM {table} ORDER BY id") == [(1, None), (2, "n")]


def test_path_based_table_and_registration_in_the_catalog(spark, db, base_path):
    """Write by path, then register the location in the metastore and read it by name."""
    path = f"{base_path}/by_path"
    spark.range(10).write.format("delta").save(path)
    name = f"{db}.registered"
    spark.sql(f"DROP TABLE IF EXISTS {name}")
    spark.sql(f"CREATE TABLE {name} USING delta LOCATION '{path}'")
    try:
        assert spark.sql(f"SELECT count(*) FROM {name}").collect()[0][0] == 10
        spark.sql(f"INSERT INTO {name} VALUES (100)")
        assert spark.read.format("delta").load(path).count() == 11
    finally:
        spark.sql(f"DROP TABLE IF EXISTS {name}")
    # dropping the registration of an external table keeps the data
    assert spark.read.format("delta").load(path).count() == 11


def test_optimize_compacts_small_files(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT, v STRING) USING delta PARTITIONED BY (v)")
    for i in range(5):
        spark.sql(f"INSERT INTO {table} VALUES ({i}, 'x')")
    before = spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]["numFiles"]
    assert before == 5
    spark.sql(f"OPTIMIZE {table}").collect()
    assert spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]["numFiles"] == 1
    assert spark.sql(f"SELECT count(*) FROM {table}").collect()[0][0] == 5
    assert "OPTIMIZE" in [r["operation"] for r in spark.sql(f"DESCRIBE HISTORY {table}").collect()]


def test_vacuum_with_safe_retention(spark, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    for i in range(3):
        spark.sql(f"INSERT INTO {table} VALUES ({i})")
    spark.sql(f"OPTIMIZE {table}").collect()
    # Default retention (7 days): runs, and nothing recent is removed, so time travel still works.
    spark.sql(f"VACUUM {table}").collect()
    spark.sql(f"VACUUM {table} RETAIN 168 HOURS DRY RUN").collect()
    assert spark.sql(f"SELECT count(*) FROM {table} VERSION AS OF 1").collect()[0][0] == 1
    # The safety check refuses a retention that could corrupt concurrent readers.
    with pytest.raises(IllegalArgumentException, match="DELTA_VACUUM_RETENTION_PERIOD_TOO_SHORT"):
        spark.sql(f"VACUUM {table} RETAIN 0 HOURS").collect()


def test_reorg_purge_rewrites_files_with_deletion_vectors(spark, table):
    """REORG TABLE ... APPLY (PURGE) rewrites the data file that carries a deletion vector without the
    deleted rows, and keeps the file that has none. (The old file stays in the object store until
    VACUUM; the table no longer references it.)"""
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta TBLPROPERTIES ('delta.enableDeletionVectors' = 'true')")
    spark.sql(f"INSERT INTO {table} SELECT /*+ COALESCE(1) */ id FROM range(0, 50)")  # data file 1
    spark.sql(f"INSERT INTO {table} SELECT /*+ COALESCE(1) */ id FROM range(50, 100)")  # data file 2
    assert spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]["numFiles"] == 2
    spark.sql(f"DELETE FROM {table} WHERE id < 10")  # a deletion vector on file 1, no file rewrite

    def file_of(predicate):
        query = f"SELECT DISTINCT _metadata.file_path FROM {table} WHERE {predicate}"
        return {r[0] for r in spark.sql(query).collect()}

    file1_before, file2_before = file_of("id BETWEEN 10 AND 49"), file_of("id >= 50")
    assert len(file1_before) == 1 and len(file2_before) == 1 and file1_before != file2_before
    spark.sql(f"REORG TABLE {table} APPLY (PURGE)").collect()
    assert file_of("id BETWEEN 10 AND 49").isdisjoint(file1_before), "the file with a deletion vector was not replaced"
    assert file_of("id >= 50") == file2_before, "the file without a deletion vector was rewritten"
    assert tuple(spark.sql(f"SELECT count(*), min(id) FROM {table}").collect()[0]) == (90, 10)
    assert spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]["numFiles"] == 2
    assert "REORG" in [r["operation"] for r in spark.sql(f"DESCRIBE HISTORY {table}").collect()]


def test_connect_driver_commits_with_the_conditional_write_log_store(spark, s3, bucket, table):
    """Delta commits to s3a:// with io.delta.storage.S3LogStore (conf/spark/spark-defaults.conf), which
    relies on the object store refusing a second create (test_01_storage.py). The effect is visible on the
    commit object: S3ConditionalWrite (delta-storage 4.5.0) stamps every commit it writes with the user
    metadata `delta-log-store-write-id` (S3 returns it as x-amz-meta-delta-log-store-write-id, which
    boto3 shows in Metadata); the single-driver store writes no such key and would be silent about two
    drivers writing the same table."""
    assert spark.conf.get("spark.delta.logStore.s3a.impl") == "io.delta.storage.S3LogStore"
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1)")
    location = spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]["location"]
    root = f"s3a://{bucket}/"
    assert location.startswith(root), location
    log_prefix = location.removeprefix(root).rstrip("/") + "/_delta_log/"
    keys = [
        o["Key"]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=log_prefix)
        for o in page.get("Contents", [])
        if re.fullmatch(r"\d{20}\.json", o["Key"].removeprefix(log_prefix))
    ]
    assert len(keys) >= 2, keys
    newest = max(keys)
    metadata = s3.head_object(Bucket=bucket, Key=newest)["Metadata"]
    assert metadata.get("delta-log-store-write-id"), f"{newest} has no delta-log-store-write-id (metadata: {metadata})"


def test_analyze_is_not_supported_on_delta_tables(spark, table):
    """Statistics for Delta come from its own log, not from ANALYZE TABLE (a v2 table)."""
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    with pytest.raises(AnalysisException, match="NOT_SUPPORTED_COMMAND_FOR_V2_TABLE"):
        spark.sql(f"ANALYZE TABLE {table} COMPUTE STATISTICS").collect()


def test_table_properties_and_ctas(spark, db, table):
    spark.sql(f"CREATE TABLE {table} (id INT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1), (2)")
    spark.sql(f"ALTER TABLE {table} SET TBLPROPERTIES ('flumendata.test' = '1')")
    props = dict(tuple(r) for r in spark.sql(f"SHOW TBLPROPERTIES {table}").collect())
    assert props["flumendata.test"] == "1"
    copy = f"{db}.ctas_copy"
    spark.sql(f"DROP TABLE IF EXISTS {copy}")
    try:
        spark.sql(f"CREATE TABLE {copy} USING delta AS SELECT * FROM {table}")
        assert spark.sql(f"SELECT count(*) FROM {copy}").collect()[0][0] == 2
    finally:
        spark.sql(f"DROP TABLE IF EXISTS {copy}")
