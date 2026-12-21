"""Sail (pysail): a Spark Connect compatible server written in Rust, started in this process on 127.0.0.1, and the same
PySpark client code as the Spark adapters.

Sail reads its configuration from `SAIL_*` environment variables when the server starts (parallelism, a fair memory
pool of `MEMORY_FRACTION` of the budget, the spill directory) and the S3 settings from `AWS_*`; the key is exported
into this process's environment for it and never printed.
"""

from __future__ import annotations

import os
from typing import Any

from flumendata_bench.engines.spark_common import PySparkSqlEngine, quiet_pyspark
from flumendata_bench.source import TABLES, restore_environment


class SailEngine(PySparkSqlEngine):
    name = "sail"
    sql_dialect = "sail"

    def setup(self) -> None:
        quiet_pyspark()
        scratch = self.scratch("sail")
        self._aws_previous: dict[str, str | None] = {}
        os.environ["SAIL_EXECUTION__DEFAULT_PARALLELISM"] = str(self.scenario.cpus)
        os.environ["SAIL_RUNTIME__MEMORY_POOL__TYPE"] = "fair"
        os.environ["SAIL_RUNTIME__MEMORY_POOL__FAIR__MAX_SIZE"] = str(self.scenario.engine_memory_bytes)
        os.environ["SAIL_RUNTIME__TEMPORARY_FILES__PATHS"] = f'["{scratch}"]'
        if self.source.s3 is not None:
            # Sail reads AWS_* when it opens the store, so they stay until teardown (which puts the old values back).
            self._aws_previous = self.source.s3.export_aws_environment()
        from pysail.spark import SparkConnectServer
        from pyspark.sql import SparkSession

        self.server = SparkConnectServer("127.0.0.1", 0)
        self.server.start(background=True)
        _, port = self.server.listening_address
        self.spark = SparkSession.builder.remote(f"sc://127.0.0.1:{port}").getOrCreate()

    def load(self) -> None:
        self.register_views({t: self._location(t) for t in TABLES})

    def _location(self, table: str) -> str:
        if self.source.is_s3:
            return self.source.file(table)  # s3://bucket/tpch/sf<N>/<table>/<table>.parquet
        return "file://" + self.source.file(table)

    def teardown(self) -> None:
        super().teardown()
        server = getattr(self, "server", None)
        if server is not None:
            server.stop()
        restore_environment(getattr(self, "_aws_previous", {}))

    def versions(self) -> dict[str, str]:
        import pysail
        import pyspark

        return {"sail": getattr(pysail, "__version__", "unknown"), "pyspark_client": pyspark.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "listen": "127.0.0.1",
            "default_parallelism": self.scenario.cpus,
            "tokio_worker_threads": self.scenario.cpus,
            "memory_pool": "fair",
            "memory_pool_bytes": self.scenario.engine_memory_bytes,
            "reads": "lazy: every query reads the Parquet files",
        }
