"""The Spark cluster of the stack, through Spark Connect, reading the external Parquet tables of task 4.1.

The cluster's size (workers, cores, memory) is the scenario applied to the stack from outside (task 4.3 checks it
against the Spark master before a round); here the adapter only records what the session can read.
"""

from __future__ import annotations

import os
from typing import Any

from flumendata_bench.engine import Result
from flumendata_bench.engines.spark_common import PySparkSqlEngine, quiet_pyspark
from flumendata_bench.source import TABLES


class SparkConnectEngine(PySparkSqlEngine):
    name = "spark_connect"
    needs_stack = True

    def setup(self) -> None:
        quiet_pyspark()
        from pyspark.sql import SparkSession

        if not self.source.is_s3:
            raise RuntimeError("spark_connect reads the external tables of the stack, not a local directory")
        self.url = os.environ.get("SPARK_REMOTE", "sc://spark-connect:15002")
        self.spark = SparkSession.builder.remote(self.url).getOrCreate()

    def load(self) -> None:
        self.spark.sql(f"USE {self.source.metastore_database}")
        found = {r[1] for r in self.spark.sql("SHOW TABLES").collect()}
        missing = sorted(set(TABLES) - found)
        if missing:
            raise RuntimeError(f"{self.source.metastore_database} lacks the tables {missing} (run `just bench-data`)")

    def execute_sql(self, sql: str) -> Result:
        return super().execute_sql(sql)

    def scenario_applied(self) -> bool:
        """True when the cluster's total cores (`spark.cores.max`) are the scenario's CPUs (4: one worker, 8: two).

        A value that cannot be read is not a confirmation. Cores only: the runner's REST check of task 4.3 (Spark
        master: workers, cores, memory) is authoritative and overrides this field."""
        cores = self.conf_values(("spark.cores.max",))["spark.cores.max"]
        return cores is not None and cores.isdigit() and int(cores) == self.scenario.cpus

    def versions(self) -> dict[str, str]:
        import pyspark

        return {"spark": self.spark.version, "pyspark_client": pyspark.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "remote": self.url,
            "database": self.source.metastore_database,
            "server_configuration": self.conf_values(
                (
                    "spark.sql.shuffle.partitions",
                    "spark.sql.adaptive.enabled",
                    "spark.executor.memory",
                    "spark.executor.cores",
                    "spark.cores.max",
                    "spark.driver.memory",
                )
            ),
            "reads": "lazy: every query reads the external Parquet tables",
        }
