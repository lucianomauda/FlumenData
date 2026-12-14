"""Spark Connect basics: the session, the versions and the Python workers."""

from __future__ import annotations

import os
import sys

import pytest
from pyspark.sql import functions as F


def test_session_and_version(spark):
    import pyspark

    assert spark.version == pyspark.__version__, "the server runs another Spark version than the client library"
    assert spark.sql("SELECT 1 + 1").collect()[0][0] == 2


def test_server_configuration(spark):
    """The configuration the design depends on is the one the server really runs with."""
    conf = spark.conf
    assert conf.get("spark.sql.catalogImplementation") == "hive"
    assert conf.get("spark.sql.extensions") == "io.delta.sql.DeltaSparkSessionExtension"
    assert conf.get("spark.sql.catalog.spark_catalog") == "org.apache.spark.sql.delta.catalog.DeltaCatalog"
    assert conf.get("spark.sql.warehouse.dir") == "s3a://lakehouse/warehouse"
    assert conf.get("spark.sql.hive.metastore.jars") == "path"
    # The Hive client shim the build baked in (compose passes SPARK_HIVE_METASTORE_SHIM from versions.env).
    assert conf.get("spark.sql.hive.metastore.version") == os.environ["SPARK_HIVE_METASTORE_SHIM"]


def test_python_workers_match_the_client_interpreter(spark):
    """Arrow/pandas UDFs run on the executors' Python: same minor as this client."""
    from pyspark.sql.functions import udf

    @udf("string")
    def python_minor(_):
        import sys as s

        return f"{s.version_info[0]}.{s.version_info[1]}"

    got = spark.range(4, numPartitions=2).select(python_minor("id").alias("v")).distinct().collect()
    assert [r.v for r in got] == [f"{sys.version_info[0]}.{sys.version_info[1]}"]


def test_dataframe_roundtrip_and_aggregation(spark):
    grouped = spark.range(1000).withColumn("g", F.col("id") % 5).groupBy("g")
    df = grouped.agg(F.count("*").alias("n"), F.sum("id").alias("s"))
    rows = {r.g: (r.n, r.s) for r in df.collect()}
    assert sorted(rows) == [0, 1, 2, 3, 4]
    assert all(n == 200 for n, _ in rows.values())
    assert sum(s for _, s in rows.values()) == sum(range(1000))


def test_createdataframe_small_pandas(spark):
    import pandas as pd

    pdf = pd.DataFrame({"a": range(100), "b": [f"v{i}" for i in range(100)]})
    sdf = spark.createDataFrame(pdf)
    assert sdf.count() == 100
    back = sdf.orderBy("a").toPandas()
    assert back["b"].tolist() == pdf["b"].tolist()


def test_environment_is_the_documented_one():
    """The container itself: client network settings, no cluster addresses leaked in."""
    assert os.environ["SPARK_REMOTE"] == "sc://spark-connect:15002"
    # Keys only: a failing assert would print the whole environment, secrets included.
    assert "SPARK_AUTH_SECRET" not in set(os.environ)
    assert not {"METASTORE_DB_PASSWORD", "RUSTFS_ROOT_PASSWORD", "POSTGRES_PASSWORD"} & set(os.environ)


def test_invalid_sql_fails_cleanly(spark):
    from pyspark.errors import AnalysisException

    with pytest.raises(AnalysisException):
        spark.sql("SELECT * FROM no_such_database_fdsmoke.no_such_table").collect()
    # and the session stays usable
    assert spark.sql("SELECT 7").collect()[0][0] == 7
