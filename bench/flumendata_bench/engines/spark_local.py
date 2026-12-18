"""Spark in local mode (one JVM in the container), reading `s3a://` like the cluster does.

Conditions of the engine lab (C7): no web UI, the driver listens on 127.0.0.1 only, no `spark.jars.packages` (the three
S3A jars are in the image). The driver heap is `MEMORY_FRACTION` of the scenario's memory; `local[N]` uses the
scenario's CPUs.
"""

from __future__ import annotations

import os
from typing import Any

from flumendata_bench.engines.spark_common import PySparkSqlEngine, parquet_location, quiet_pyspark
from flumendata_bench.source import TABLES, restore_environment

CREDENTIALS_PROVIDER = "software.amazon.awssdk.auth.credentials.EnvironmentVariableCredentialsProvider"


class SparkLocalEngine(PySparkSqlEngine):
    name = "spark_local"

    def setup(self) -> None:
        quiet_pyspark()
        os.environ.setdefault("SPARK_HOME", "/opt/spark")
        # SPARK_REMOTE (the cluster's address, set for the other adapters) would make PySpark use Spark Connect.
        os.environ.pop("SPARK_REMOTE", None)
        # Never resolve the container's own host name (it may not resolve): the driver is on loopback only (C7).
        os.environ["SPARK_LOCAL_IP"] = "127.0.0.1"
        os.environ["SPARK_LOCAL_HOSTNAME"] = "localhost"
        from pyspark.sql import SparkSession

        scratch = self.scratch("spark-local")
        builder = (
            SparkSession.builder.master(f"local[{self.scenario.cpus}]")
            .appName("flumendata-bench-spark-local")
            .config("spark.driver.memory", f"{self.scenario.engine_memory_mib}m")
            .config("spark.ui.enabled", "false")
            .config("spark.driver.bindAddress", "127.0.0.1")
            .config("spark.driver.host", "127.0.0.1")
            .config("spark.local.dir", scratch)
            # snappy-java and lz4-java unpack a native library and dlopen it: the (memory-backed, noexec) /tmp of a
            # hardened container refuses that, the scratch volume does not.
            .config(
                "spark.driver.extraJavaOptions",
                f"-Djava.io.tmpdir={scratch} -Dorg.xerial.snappy.tempdir={scratch}",
            )
            .config("spark.sql.warehouse.dir", f"{scratch}/warehouse")
        )
        s3 = self.source.s3
        previous: dict[str, str | None] = {}
        if s3 is not None:
            previous = s3.export_aws_environment()
            for key, value in {
                "fs.s3a.endpoint": s3.endpoint,
                "fs.s3a.endpoint.region": s3.region,
                "fs.s3a.path.style.access": "true",
                "fs.s3a.connection.ssl.enabled": "true" if s3.use_ssl else "false",
                "fs.s3a.ssl.channel.mode": "default_jsse",
                "fs.s3a.aws.credentials.provider": CREDENTIALS_PROVIDER,
            }.items():
                builder = builder.config(f"spark.hadoop.{key}", value)
        try:
            self.spark = builder.getOrCreate()
        finally:
            # The JVM has its own copy of the environment: the key does not stay in this process's.
            restore_environment(previous)

    def load(self) -> None:
        self.register_views({t: parquet_location(self.source, t, "s3a") for t in TABLES})

    def versions(self) -> dict[str, str]:
        import pyspark

        return {"spark": self.spark.version, "pyspark": pyspark.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "master": f"local[{self.scenario.cpus}]",
            "driver_memory_mib": self.scenario.engine_memory_mib,
            "ui_enabled": False,
            "bind": "127.0.0.1",
            "configuration": self.conf_values(
                ("spark.sql.shuffle.partitions", "spark.sql.adaptive.enabled", "spark.driver.memory")
            ),
            "reads": "lazy: every query reads the Parquet files",
        }
