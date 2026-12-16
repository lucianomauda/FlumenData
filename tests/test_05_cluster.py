"""Executors and where they run.

`just test` sets EXPECTED_WORKERS to the Spark workers that are running (one without the
`scale` profile, two with it). Executors only exist while there is work (minExecutors=0), so
the tests keep the cluster busy with slow tasks until every expected worker has run some.
"""

from __future__ import annotations

import os
import time

import pytest
from pyspark.sql.functions import col, udf
from pyspark.sql.types import StringType

EXPECTED = sorted(w for w in os.environ.get("EXPECTED_WORKERS", "spark-worker-1").split(",") if w)


@udf(StringType())  # a DataType, not "string": a DDL string needs a live session at import time
def host_of_task(_):
    """Runs on an executor: the hostname of its container is the worker's service name."""
    import socket
    import time as t

    t.sleep(2)
    return socket.gethostname()


def hosts_that_ran(spark, tasks=16):
    rows = spark.range(tasks, numPartitions=tasks).select(host_of_task(col("id")).alias("h")).distinct().collect()
    return sorted(r.h for r in rows)


def test_expectation_is_set():
    assert EXPECTED, "EXPECTED_WORKERS is empty: run the tests with `just test`"
    assert set(EXPECTED) <= {"spark-worker-1", "spark-worker-2"}


def test_tasks_run_on_every_active_worker(spark):
    """One executor per worker (the worker offers exactly one executor's memory)."""
    seen: set[str] = set()
    deadline = time.time() + 240
    while time.time() < deadline and seen != set(EXPECTED):
        seen |= set(hosts_that_ran(spark))
    assert sorted(seen) == EXPECTED, f"tasks ran on {sorted(seen)}, expected exactly {EXPECTED}"


@pytest.mark.scale
def test_second_worker_takes_part_when_scale_is_on(spark):
    if len(EXPECTED) < 2:
        pytest.skip("the `scale` profile is not active")
    # Same deadline loop as above: the second executor may need a while to be requested.
    seen: set[str] = set()
    deadline = time.time() + 240
    while time.time() < deadline and "spark-worker-2" not in seen:
        seen |= set(hosts_that_ran(spark, tasks=24))
    assert "spark-worker-2" in seen, f"no task ran on spark-worker-2 (seen: {sorted(seen)})"


CACHE_CHUNK = "262144"  # conf/spark/spark-defaults.conf: spark.storage.unrollMemoryThreshold


def test_executors_get_the_small_cache_chunk(spark):
    """Executors take their settings from the driver, which reads spark-defaults.conf."""
    assert spark.conf.get("spark.storage.unrollMemoryThreshold") == CACHE_CHUNK


@udf(StringType())
def rolling_size_on_executor(_):
    """Runs on an executor (in the worker container): the rolling-log size the worker was configured with."""
    import os
    import re

    path = os.path.join(os.environ.get("SPARK_CONF_DIR", "/opt/spark/conf"), "spark-defaults.conf")
    with open(path) as conf:  # only this one value is returned: the file also holds the RPC secret
        found = re.search(r"^spark\.executor\.logs\.rolling\.maxSize\s+(\S+)\s*$", conf.read(), re.MULTILINE)
    return found.group(1) if found else ""


def test_executor_log_rolling_size_is_in_bytes(spark):
    """A size such as 10m is refused by the worker ("Illegal size [10m] for rolling executor logs") and the
    logs then never roll: the value must be a plain number of bytes. The worker's log is not visible from
    here, so this reads the value from the configuration the executor's container runs with."""
    values = {r.v for r in spark.range(2, numPartitions=2).select(rolling_size_on_executor("id").alias("v")).collect()}
    assert len(values) == 1, values
    (value,) = values
    assert value.isdigit() and int(value) >= 1024, f"spark.executor.logs.rolling.maxSize is {value!r}, not bytes"


def test_shuffle_across_executors_and_s3_read_from_executors(spark, base_path):
    """Write Parquet to S3 from the executors, read it back and aggregate with a shuffle."""
    path = f"{base_path}/cluster_parquet"
    df = spark.range(0, 400_000, numPartitions=8).selectExpr("id", "id % 7 as k", "cast(id as string) as s")
    df.write.mode("overwrite").parquet(path)  # S3A committer: directory renames in the object store
    back = spark.read.parquet(path)
    assert back.count() == 400_000
    agg = {r.k: r.n for r in back.groupBy("k").count().withColumnRenamed("count", "n").collect()}
    assert sorted(agg) == list(range(7))
    assert sum(agg.values()) == 400_000


def test_parquet_overwrite_replaces_the_directory(spark, s3, bucket, base_path, run_id):
    """Overwrite goes through delete + rename on S3A; no leftover _temporary objects."""
    path = f"{base_path}/overwrite"
    spark.range(10).write.mode("overwrite").parquet(path)
    spark.range(5).write.mode("overwrite").parquet(path)
    assert spark.read.parquet(path).count() == 5
    prefix = f"fdsmoke/{run_id}/data/overwrite/"
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])]
    assert keys and not any("_temporary" in k for k in keys), keys
