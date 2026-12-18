"""The interface every engine adapter implements.

Life cycle of one engine in one process:

    engine = Engine(scenario, source)    # nothing started yet
    engine.setup()                       # start the session, the connection or the in-process server
    engine.load()                        # make the eight tables queryable (register views, or read them into memory)
    engine.run_query(n)                  # one TPC-H-derived query; returns the whole answer as a `Result`
    engine.teardown()
    engine.cleanup_scratch()

`setup` and `load` are timed apart from the queries. What `load` does is part of the engine's design, and it is stated
on every result line as `data_access`:

* `lazy`: `load` only registers the files and every query reads them from RustFS (DuckDB, DataFusion, Polars, Spark,
  Sail, Trino);
* `in_memory`: `load` reads the tables into memory once and the queries run on them (pandas and Daft, which cannot read
  the files themselves; see `daft_engine.py`).

`money_type` is the type money (the Decimal(15, 2) columns of the files) is computed in: `decimal` where the engine
computes on the input's types, `float64` where it cannot answer exactly (pandas, Daft 0.7.26). `query_variant` names
the SQL file of a dialect variant (None: the common SQL, or, for Polars and pandas, the engine's own DataFrame code in
`bench/queries/polars_q.py` / `pandas_q.py`).

`run_query` returns the answer as Python values (the time of getting the rows to the client is part of the query time,
as it is for every client of a database). Nothing an adapter prints or raises may contain the S3 key (`redact`).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from flumendata_bench import catalogue, util
from flumendata_bench.scenario import Scenario
from flumendata_bench.source import DataSource


@dataclass
class Result:
    """An answer: column names and rows (tuples of Python values: int, float, Decimal, str, date, None)."""

    columns: list[str]
    rows: list[tuple[Any, ...]]


def result_from_arrow(table: Any) -> Result:
    """A `pyarrow.Table` as a `Result`."""
    columns = [str(name) for name in table.column_names]
    data = [column.to_pylist() for column in table.columns]
    return Result(columns, list(zip(*data, strict=True)) if data else [])


class Engine(ABC):
    name: ClassVar[str]
    # Which SQL dialect directory under bench/queries/sql holds this engine's variants (None: the common SQL only).
    sql_dialect: ClassVar[str | None] = None
    # True when the engine needs the running stack even to read local files (a cluster or a server).
    needs_stack: ClassVar[bool] = False
    # "lazy" or "in_memory" (see the module docstring), and the type money is computed in.
    data_access: ClassVar[str] = "lazy"
    money_type: ClassVar[str] = "decimal"

    def __init__(self, scenario: Scenario, source: DataSource) -> None:
        self.scenario = scenario
        self.source = source
        self._scratch: list[str] = []

    def scratch(self, name: str) -> str:
        """A private spill directory (fails fast when the scratch volume is missing or `noexec`)."""
        path = util.scratch_directory(name)
        self._scratch.append(path)
        return path

    def cleanup_scratch(self) -> None:
        for path in self._scratch:
            util.remove_directory(path)
        self._scratch.clear()

    def query_variant(self, n: int) -> str | None:
        """The file of the dialect variant this engine runs for query `n`, or None."""
        return None

    def scenario_applied(self) -> bool | None:
        """Does the budget the engine runs in match the scenario? Measured from this container's cgroup (`cpu.max`,
        `memory.max`): True or False, None when it cannot be read. Engines whose work happens in another container
        (Spark Connect, Trino) override it with a live check; the runner's REST check of task 4.3 (Spark master:
        workers, cores, memory; Trino: processors, heap) is authoritative and overrides this field."""
        return self.scenario.matches_cgroup()

    @abstractmethod
    def setup(self) -> None: ...

    @abstractmethod
    def load(self) -> None: ...

    @abstractmethod
    def run_query(self, n: int) -> Result: ...

    def teardown(self) -> None:  # noqa: B027 - optional hook, nothing to release by default
        """Release everything `setup` started. Must be safe to call after a failed `setup`."""

    @abstractmethod
    def versions(self) -> dict[str, str]:
        """The engine's version, and the versions of the client libraries it runs through."""

    @abstractmethod
    def settings(self) -> dict[str, Any]:
        """The EFFECTIVE settings: thread count, memory cap, anything that decides how the engine ran."""


class SqlEngine(Engine):
    """An engine that runs the SQL files of bench/queries/sql (and the variants of its own dialect directory)."""

    def run_query(self, n: int) -> Result:
        return self.execute_sql(catalogue.sql_text(n, self.sql_dialect, self.source.scale))

    def query_variant(self, n: int) -> str | None:
        return catalogue.variant_of(n, self.sql_dialect)

    @abstractmethod
    def execute_sql(self, sql: str) -> Result: ...
