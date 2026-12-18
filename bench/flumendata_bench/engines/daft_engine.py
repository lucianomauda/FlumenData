"""Daft, SQL over DataFrames that `load()` builds from the Parquet files.

DEVIATION from "every engine reads the files with its own client" (found in task 4.2a, for the review): the TPC-H
Parquet files written by tpchgen-cli carry an Arrow schema with `Utf8View` strings, and Daft 0.7.26's own Parquet reader
fails on them ("Unsupported Arrow DataType: Utf8View", in the `Read Parquet` node, also with an explicit schema).
The adapter therefore reads each file with pyarrow (S3 filesystem, the same read-only key), casts the view strings to
plain strings and hands the Arrow table to Daft (`daft.from_arrow`). The files are the same ones every engine reads;
Daft's queries run on in-memory data, so, like pandas, its read time is in `load_s` and not in the query times.
`settings()` says so.
"""

from __future__ import annotations

import os
from typing import Any

from flumendata_bench.engine import Result, SqlEngine, result_from_arrow
from flumendata_bench.source import TABLES
from flumendata_bench.util import DAFT_TELEMETRY_OFF, pyarrow_filesystem, pyarrow_path


class DaftEngine(SqlEngine):
    name = "daft"
    sql_dialect = "daft"
    data_access = "in_memory"
    money_type = "float64"

    def setup(self) -> None:
        from flumendata_bench.util import disable_daft_telemetry

        disable_daft_telemetry()
        import daft

        self._daft = daft

    def load(self) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        filesystem = pyarrow_filesystem(self.source.s3)
        self.tables = {}
        for table in TABLES:
            arrow_table = pq.read_table(pyarrow_path(self.source, table), filesystem=filesystem)
            fields = []
            for f in arrow_table.schema:
                if pa.types.is_string_view(f.type):
                    f = pa.field(f.name, pa.string(), f.nullable)
                elif pa.types.is_decimal(f.type):
                    # Daft's SQL cannot multiply or branch on wide decimals (precision overflow in Q1, Q8, Q9, Q14):
                    # money is float64, as in the pandas implementation and `polars_float64`.
                    f = pa.field(f.name, pa.float64(), f.nullable)
                fields.append(f)
            self.tables[table] = self._daft.from_arrow(arrow_table.cast(pa.schema(fields)))
            del arrow_table

    def execute_sql(self, sql: str) -> Result:
        return result_from_arrow(self._daft.sql(sql, **self.tables).to_arrow())

    def versions(self) -> dict[str, str]:
        import daft

        return {"daft": daft.__version__}

    def settings(self) -> dict[str, Any]:
        return {
            "tokio_worker_threads": self.scenario.cpus,
            "runner": "native",
            "telemetry_opt_out": {k: os.environ.get(k) for k in DAFT_TELEMETRY_OFF},
            "money_type": "float64",
            "sql_variants": "bench/queries/sql/daft/ (Q21 and Q22 decorrelated: Daft cannot bind outer references)",
            "memory_cap": None,
            "reads": "eager: load() reads the files with pyarrow (Daft's own reader cannot read Utf8View strings)",
        }
