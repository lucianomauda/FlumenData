"""pandas (DataFrame code of `bench/queries/pandas_q.py`), reading RustFS with pyarrow's S3 filesystem.

pandas holds the data in memory: `load` reads the eight tables once (and converts money to float64, see `pandas_q`),
the queries then run on the in-memory frames. The load time is reported apart from the query times. It is meant for
scale factor 1; a run that does not fit in the scenario's memory is reported as a failure, not hidden.
"""

from __future__ import annotations

from typing import Any

from flumendata_bench.engine import Engine, Result
from flumendata_bench.source import TABLES
from flumendata_bench.util import load_query_module, pyarrow_filesystem, pyarrow_path


class PandasEngine(Engine):
    name = "pandas"
    data_access = "in_memory"
    money_type = "float64"

    def setup(self) -> None:
        import pyarrow as pa

        pa.set_cpu_count(self.scenario.cpus)
        pa.set_io_thread_count(self.scenario.cpus)
        self.module = load_query_module("pandas_q")

    def load(self) -> None:
        import pyarrow.parquet as pq

        filesystem = pyarrow_filesystem(self.source.s3)
        self.tables = {}
        for table in TABLES:
            arrow_table = pq.read_table(pyarrow_path(self.source, table), filesystem=filesystem)
            self.tables[table] = self.module.from_arrow(arrow_table)
            del arrow_table

    def run_query(self, n: int) -> Result:
        params: dict[str, float] = {"scale": self.source.scale} if n == 11 else {}
        frame = self.module.QUERIES[n](self.tables, **params)
        return Result(list(frame.columns), list(frame.itertuples(index=False, name=None)))

    def versions(self) -> dict[str, str]:
        import pandas
        import pyarrow

        return {"pandas": pandas.__version__, "pyarrow": pyarrow.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "threads": 1,
            "arrow_cpu_count": self.scenario.cpus,
            "money_type": "float64",
            "memory_cap": None,
            "reads": "eager: load() reads the tables into memory once",
        }
