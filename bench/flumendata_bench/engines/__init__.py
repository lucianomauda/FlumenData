"""The engine adapters. Engines are imported lazily by name, AFTER the thread environment is set (`Scenario`)."""

from __future__ import annotations

import importlib

from flumendata_bench.engine import Engine

# name -> (module, class). The nine engines of the comparison, in the order of the plan.
ENGINES: dict[str, tuple[str, str]] = {
    "spark_connect": ("spark_connect", "SparkConnectEngine"),
    "spark_local": ("spark_local", "SparkLocalEngine"),
    "sail": ("sail", "SailEngine"),
    "duckdb": ("duckdb_engine", "DuckDBEngine"),
    "datafusion": ("datafusion_engine", "DataFusionEngine"),
    "daft": ("daft_engine", "DaftEngine"),
    "polars": ("polars_engine", "PolarsEngine"),
    "pandas": ("pandas_engine", "PandasEngine"),
    "trino": ("trino_engine", "TrinoEngine"),
}
# Not part of "all": Polars with float64 money, measured for the fairness question of task 4.2.
EXPERIMENTAL: dict[str, tuple[str, str]] = {
    "polars_float64": ("polars_engine", "PolarsFloat64Engine"),
}


def engine_class(name: str) -> type[Engine]:
    table = {**ENGINES, **EXPERIMENTAL}
    if name not in table:
        raise ValueError(f"unknown engine {name!r}: one of {', '.join(table)}")
    module, cls = table[name]
    return getattr(importlib.import_module(f"flumendata_bench.engines.{module}"), cls)
