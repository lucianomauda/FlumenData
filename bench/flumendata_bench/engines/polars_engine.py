"""Polars (lazy DataFrame code of `bench/queries/polars_q.py`), reading RustFS with its own object store client.

`polars` computes money as `Decimal(38, 6)`, exact like the SQL engines (the same money type as DuckDB, Spark or
Trino). `polars_float64` is the same code with money as Float64, the cheaper form most Polars TPC-H code uses; it is an
experimental engine (not part of `all`), measured for the fairness question of task 4.2 and always marked
`money_type: float64`.
"""

from __future__ import annotations

from typing import Any

from flumendata_bench.engine import Engine, Result
from flumendata_bench.source import TABLES
from flumendata_bench.util import load_query_module


class PolarsEngine(Engine):
    name = "polars"
    money_type = "decimal"

    def _money(self) -> Any:
        return self.module.DEFAULT_MONEY

    def setup(self) -> None:
        import polars as pl

        self._pl = pl
        self.module = load_query_module("polars_q")
        self.money = self._money()
        s3 = self.source.s3
        self.storage_options = (
            None
            if s3 is None
            else {
                "aws_endpoint_url": s3.endpoint,
                "aws_allow_http": "false" if s3.use_ssl else "true",
                "aws_access_key_id": s3.access_key,
                "aws_secret_access_key": s3.secret_key,
                "aws_region": s3.region,
            }
        )

    def load(self) -> None:
        pl = self._pl
        self.tables = {t: pl.scan_parquet(self.source.file(t), storage_options=self.storage_options) for t in TABLES}

    def run_query(self, n: int) -> Result:
        params: dict[str, float] = {"scale": self.source.scale} if n == 11 else {}
        frame = self.module.QUERIES[n](self.tables, money=self.money, **params).collect()
        return Result(list(frame.columns), list(frame.iter_rows()))

    def versions(self) -> dict[str, str]:
        import polars as pl

        return {"polars": pl.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "threads": self._pl.thread_pool_size(),
            "money_type": "decimal(38,6)" if self.money_type == "decimal" else "float64",
            "memory_cap": None,
            "reads": "lazy: every query reads the Parquet files",
        }


class PolarsFloat64Engine(PolarsEngine):
    name = "polars_float64"
    money_type = "float64"

    def _money(self) -> Any:
        return self._pl.Float64
