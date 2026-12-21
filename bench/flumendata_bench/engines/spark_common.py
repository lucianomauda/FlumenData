"""What the three PySpark-based adapters (Spark cluster, Spark local mode, Sail) share."""

from __future__ import annotations

import warnings
from typing import Any

from flumendata_bench.engine import Result, SqlEngine
from flumendata_bench.source import TABLES, DataSource


def quiet_pyspark() -> None:
    # pandas 3 with pyspark-client 4.3: "PySpark does not yet fully support pandas >= 3.0.0". The adapters never call
    # toPandas or use pandas UDFs; they collect() rows.
    warnings.filterwarnings("ignore", category=FutureWarning)


def collect(df: Any) -> Result:
    rows = df.collect()
    return Result(list(df.columns), [tuple(r) for r in rows])


def parquet_location(source: DataSource, table: str, scheme: str) -> str:
    """A table's location with the URL scheme the engine wants (`s3a` for Hadoop, `s3` for Sail)."""
    if source.is_s3:
        return f"{scheme}://{source.s3.bucket}/tpch/sf{source.base.rsplit('sf', 1)[1]}/{table}/"
    return f"{source.base}/{table}/"


class PySparkSqlEngine(SqlEngine):
    """An engine reached through a PySpark session in `self.spark`."""

    def execute_sql(self, sql: str) -> Result:
        return collect(self.spark.sql(sql))

    def register_views(self, locations: dict[str, str]) -> None:
        for table in TABLES:
            self.spark.read.parquet(locations[table]).createOrReplaceTempView(table)

    def teardown(self) -> None:
        spark = getattr(self, "spark", None)
        if spark is not None:
            spark.stop()

    def conf_values(self, keys: tuple[str, ...]) -> dict[str, str | None]:
        values: dict[str, str | None] = {}
        for key in keys:
            try:
                values[key] = self.spark.conf.get(key)
            except Exception:  # a static or unset key of the server side is not readable from a client session
                values[key] = None
        return values
