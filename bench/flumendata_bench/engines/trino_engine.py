"""Trino, reading the external Parquet tables of task 4.1 through the `hive` catalog.

The engine's CPU and heap come from the container the stack gives it (the scenario applied from outside); the adapter
records the live values from `/v1/status` (processors, heap) so that a round can be refused when they do not match.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from flumendata_bench.engine import Result, SqlEngine
from flumendata_bench.source import TABLES


class TrinoEngine(SqlEngine):
    name = "trino"
    needs_stack = True

    def setup(self) -> None:
        import trino.dbapi

        if not self.source.is_s3:
            raise RuntimeError("trino reads the external tables of the stack, not a local directory")
        self.host = os.environ.get("TRINO_HOST", "trino")
        self.port = int(os.environ.get("TRINO_PORT", "8080"))
        self.connection = trino.dbapi.connect(
            host=self.host,
            port=self.port,
            user="fdbench",
            catalog="hive",
            schema=self.source.metastore_database,
            http_scheme="http",
            source="flumendata-bench",
        )

    def load(self) -> None:
        cursor = self.connection.cursor()
        cursor.execute("SHOW TABLES")
        found = {row[0] for row in cursor.fetchall()}
        missing = sorted(set(TABLES) - found)
        if missing:
            raise RuntimeError(f"{self.source.metastore_database} lacks the tables {missing} (run `just bench-data`)")

    def execute_sql(self, sql: str) -> Result:
        cursor = self.connection.cursor()
        cursor.execute(sql)
        rows = cursor.fetchall()
        return Result([d[0] for d in cursor.description], [tuple(r) for r in rows])

    def teardown(self) -> None:
        connection = getattr(self, "connection", None)
        if connection is not None:
            connection.close()

    def _status(self) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(f"http://{self.host}:{self.port}/v1/status", timeout=10) as response:
                return json.load(response)
        except Exception as exc:  # the status is a record, not a requirement
            return {"error": type(exc).__name__}

    def scenario_applied(self) -> bool:
        """True when the server reports as many processors as the scenario's CPUs. Processors only: the runner's REST
        check of task 4.3 (processors and heap) is authoritative and overrides this field."""
        return self._status().get("processors") == self.scenario.cpus

    def versions(self) -> dict[str, str]:
        import trino

        status = self._status()
        server = str(status.get("nodeVersion", {}).get("version", "unknown"))
        return {"trino_server": server, "trino_client": trino.__version__}

    def _session_property(self, name: str) -> str | None:
        """The effective value of a session property (`SHOW SESSION`): what the server applies to a query, which is
        the memory rule of the scenario once it is applied."""
        try:
            cursor = self.connection.cursor()
            cursor.execute("SHOW SESSION")
            for row in cursor.fetchall():
                if row[0] == name:
                    return str(row[1])
        except Exception:  # a record, not a requirement
            pass
        return None

    def settings(self) -> dict[str, Any]:
        status = self._status()
        pool = (status.get("memoryInfo") or {}).get("pool") or {}
        return {
            "catalog": "hive",
            "schema": self.source.metastore_database,
            "processors": status.get("processors"),
            "heap_available_bytes": status.get("heapAvailable"),
            "memory_pool_max_bytes": pool.get("maxBytes"),
            "query_max_memory_per_node": self._session_property("query_max_memory_per_node"),
            "reads": "lazy: every query reads the external Parquet tables",
        }
