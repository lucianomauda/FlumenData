"""Apache DataFusion (Python bindings), reading RustFS through its own object store client."""

from __future__ import annotations

from typing import Any

from flumendata_bench.engine import Result, SqlEngine, result_from_arrow
from flumendata_bench.source import TABLES


class DataFusionEngine(SqlEngine):
    name = "datafusion"

    def setup(self) -> None:
        import datafusion
        from datafusion import RuntimeEnvBuilder, SessionConfig, SessionContext

        self._module = datafusion
        config = SessionConfig().with_target_partitions(self.scenario.cpus)
        runtime = (
            RuntimeEnvBuilder()
            .with_fair_spill_pool(self.scenario.engine_memory_bytes)
            .with_disk_manager_specified(self.scratch("datafusion"))
        )
        self.context = SessionContext(config, runtime)
        s3 = self.source.s3
        if s3 is not None:
            from datafusion.object_store import AmazonS3

            store = AmazonS3(
                bucket_name=s3.bucket,
                region=s3.region,
                access_key_id=s3.access_key,
                secret_access_key=s3.secret_key,
                endpoint=s3.endpoint,
                allow_http=not s3.use_ssl,
            )
            self.context.register_object_store(f"s3://{s3.bucket}/", store)

    def load(self) -> None:
        for table in TABLES:
            self.context.register_parquet(table, self.source.file(table))

    def execute_sql(self, sql: str) -> Result:
        return result_from_arrow(self.context.sql(sql).to_arrow_table())

    def versions(self) -> dict[str, str]:
        import datafusion

        return {"datafusion": datafusion.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "target_partitions": self.scenario.cpus,
            "tokio_worker_threads": self.scenario.cpus,
            "memory_pool": "fair_spill",
            "memory_pool_bytes": self.scenario.engine_memory_bytes,
            "reads": "lazy: every query reads the Parquet files",
        }
