"""Large payloads through Spark Connect (they load the SHARED Connect driver: run last).

The Connect driver has a 1280 MB heap and serves every session, so one upload that ends in
`OutOfMemoryError` restarts it (-XX:+ExitOnOutOfMemoryError) and ends every session.

What is covered:
* a ~56 MB `createDataFrame` of ordinary (wide) rows works on a driver that has done real
  work (the whole suite ran before it);
* an upload above the limit is REJECTED with a clear error and the driver survives
  (`spark.sql.session.localRelationSizeLimit`, 64 MiB, in conf/spark/spark-defaults.conf);
* a ~256 MB `toPandas()` (more than one gRPC message of 128 MiB) and a million-row `collect()`
  work (downloads stream). The collect is 1M rows, not more: its Row objects cost about 1 KiB
  each in the CLIENT, and 2M rows took the 2 GiB tests container to 2030 MiB with the suite;
* a serialized cache of about 2.9 GB, larger than the storage memory of the 3 GB executor, spills
  to disk without killing the executor (it fills that memory, so it also belongs here).

Known limits, deliberately NOT tested here because they crash the driver and would fail
every other test (measured while writing this suite):
* An upload needs about 8 times its size in driver heap while it is loaded. 96 MB works on a
  freshly started driver (peak about 900 MiB of the 1280 MiB heap) and kills one that has
  served the suite (about 150 MB more live heap). A 2 GiB heap takes 96 MB warm.
* The limit is in BYTES but the heap cost also grows with ROWS (about 100 bytes per row): a
  narrow relation of about 4 million rows (an int64 column of only 32 MB) exhausts the heap far
  below the byte limit. Upload big or narrow data through S3/Parquet instead.
"""

from __future__ import annotations

import gc
import os
import threading
from contextlib import suppress

import pandas as pd
import pytest
from pyspark.errors import AnalysisException
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.storagelevel import StorageLevel

pytestmark = pytest.mark.large

LIMIT_BYTES = 67108864  # 64 MiB, conf/spark/spark-defaults.conf


@pytest.fixture(autouse=True)
def release_client_memory():
    """Each case holds hundreds of MB of Arrow/pandas objects: free them before the next one."""
    yield
    gc.collect()


def wide_frame(megabytes: int) -> pd.DataFrame:
    """About `megabytes` MB (1e6 bytes) of 100-character strings, one per row."""
    rows = megabytes * 1_000_000 // 100
    filler = "x" * 90
    return pd.DataFrame({"s": [f"{filler}{i:010d}" for i in range(rows)]})


def test_create_dataframe_of_56_mb_works(spark):
    pdf = wide_frame(56)
    assert len(pdf) == 560_000
    sdf = spark.createDataFrame(pdf)
    stats = sdf.agg(F.count("*").alias("n"), F.min(F.length("s")).alias("lo"), F.max(F.length("s")).alias("hi"))
    got = stats.collect()[0]
    assert (got.n, got.lo, got.hi) == (560_000, 100, 100)
    # a second call on the same session still works (the upload cache is released)
    assert spark.createDataFrame(wide_frame(20)).count() == 200_000


def test_oversized_create_dataframe_is_rejected_cleanly(spark):
    """Without the limit this upload may end in a heap OOM and restart the driver for everybody."""
    limit = int(spark.conf.get("spark.sql.session.localRelationSizeLimit"))
    assert limit == LIMIT_BYTES, f"the server limit is {limit}: refusing to upload an oversized relation"
    pdf = wide_frame(80)
    with pytest.raises(AnalysisException, match="LOCAL_RELATION_SIZE_LIMIT_EXCEEDED") as err:
        spark.createDataFrame(pdf).count()
    assert "exceeds the limit" in str(err.value)
    # the driver survived: the same session and a brand new one both work
    assert spark.sql("SELECT 41 + 1").collect()[0][0] == 42
    fresh = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).create()  # a brand new session
    try:
        assert fresh.sql("SELECT 1").collect()[0][0] == 1
    finally:
        fresh.stop()


def test_to_pandas_of_256_mb(spark):
    pdf = spark.range(32_000_000, numPartitions=8).toPandas()
    assert len(pdf) == 32_000_000
    assert pdf["id"].nbytes == 256_000_000
    assert int(pdf["id"].sum()) == 32_000_000 * 31_999_999 // 2


def test_collect_of_a_million_rows(spark):
    rows = spark.range(1_000_000, numPartitions=8).selectExpr("id", "id % 10 AS k").collect()
    assert len(rows) == 1_000_000
    assert sum(r.k for r in rows) == 1_000_000 * 4.5
    assert max(r.id for r in rows) == 999_999


SPILL_ROWS = 120_000_000  # three random doubles per row: about 2.9 GB, above the 1.62 GiB storage of a 3 GB executor
SPILL_LIMIT_S = 150


def test_serialized_cache_larger_than_memory_spills_instead_of_killing_executors(spark):
    """PySpark's StorageLevel.MEMORY_AND_DISK is serialized. With Spark's default 1 MiB chunks, G1 gives each
    chunk of a 3 GB executor a whole 2 MiB region, so the heap fills at about half of Spark's storage limit,
    Spark never spills, and the executor dies with "Java heap space" again and again (with this data the job
    aborts after 45 s; with more data it can go on without end). With 256 KiB chunks the blocks go to disk.
    It fills the storage memory of the executor that every session shares, hence the `large` marker.
    A second worker holds half of the data in each executor, so the data may then fit: the test still holds."""
    done = threading.Event()
    timed_out = threading.Event()

    def watchdog():
        if done.wait(SPILL_LIMIT_S):
            return
        timed_out.set()
        while not done.is_set():  # one interrupt may not be enough
            with suppress(Exception):
                spark.interruptAll()
            done.wait(5)

    cached = (
        spark.range(SPILL_ROWS, numPartitions=16)
        .select("id", F.rand(1).alias("a"), F.rand(2).alias("b"), F.rand(3).alias("c"))
        .persist(StorageLevel.MEMORY_AND_DISK)
    )
    try:
        threading.Thread(target=watchdog, daemon=True).start()
        assert cached.count() == SPILL_ROWS
        assert cached.agg(F.count("a")).collect()[0][0] == SPILL_ROWS  # read back from the cache (and its disk part)
    except Exception as error:
        if timed_out.is_set():
            pytest.fail(
                f"the cache was not filled in {SPILL_LIMIT_S} s, so the test cancelled it: executors are probably "
                "dying with 'Java heap space' (exit code 3) because spark.storage.unrollMemoryThreshold is too "
                f"large; see `docker compose logs spark-worker-1`. Last error: {str(error)[:200]}"
            )
        raise
    finally:
        done.set()
        with suppress(Exception):  # executors lost by a failing run may not answer
            cached.unpersist(blocking=True)
