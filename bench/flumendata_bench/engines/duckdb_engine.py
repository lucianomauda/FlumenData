"""DuckDB, reading the Parquet files from RustFS with the baked `httpfs` extension.

Condition C6 of the engine lab: the connection opens with autoinstall and autoload OFF and `extension_directory` set to
the directory the image baked (`FD_DUCKDB_EXTENSION_DIR`), loads `httpfs` from there, creates the S3 secret, and locks
the configuration, so that nothing is downloaded at run time and a query cannot change the settings.
"""

from __future__ import annotations

import os
from typing import Any

from flumendata_bench.engine import Result, SqlEngine
from flumendata_bench.redact import describe_error
from flumendata_bench.source import TABLES, S3Settings


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def open_connection(
    extension_directory: str | None,
    threads: int,
    memory_limit_mib: int,
    extensions: tuple[str, ...] = (),
    s3: S3Settings | None = None,
    temp_directory: str | None = None,
) -> Any:
    import duckdb

    config: dict[str, Any] = {
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "allow_unsigned_extensions": False,
        "allow_community_extensions": False,
        "threads": threads,
        "memory_limit": f"{memory_limit_mib}MiB",
    }
    if s3 is not None and not extension_directory:
        raise RuntimeError(
            "FD_DUCKDB_EXTENSION_DIR is not set: the baked httpfs extension cannot be found (the harness never "
            "downloads an extension)"
        )
    if extension_directory:
        config["extension_directory"] = extension_directory
    if temp_directory:
        config["temp_directory"] = temp_directory
    connection = duckdb.connect(":memory:", config=config)
    try:
        for name in extensions:
            connection.execute(f"LOAD {name}")
        if s3 is not None:
            connection.execute("LOAD httpfs")
            # The statement text carries the secret: nothing of it may reach an exception message (`from None`).
            connection.execute(
                "CREATE SECRET fd_bench_ro (TYPE s3, "
                f"KEY_ID {_quote(s3.access_key)}, SECRET {_quote(s3.secret_key)}, REGION {_quote(s3.region)}, "
                f"ENDPOINT {_quote(s3.host)}, URL_STYLE 'path', USE_SSL {'true' if s3.use_ssl else 'false'})"
            )
        connection.execute("SET lock_configuration = true")
    except duckdb.Error as exc:
        connection.close()
        reason = describe_error(exc) if s3 is None else type(exc).__name__
        raise RuntimeError(f"DuckDB setup failed: {reason}") from None
    return connection


class DuckDBEngine(SqlEngine):
    name = "duckdb"

    def setup(self) -> None:
        self.extension_directory = os.environ.get("FD_DUCKDB_EXTENSION_DIR")
        self.connection = open_connection(
            self.extension_directory,
            threads=self.scenario.cpus,
            memory_limit_mib=self.scenario.engine_memory_mib,
            s3=self.source.s3,
            temp_directory=self.scratch("duckdb"),
        )

    def load(self) -> None:
        for table in TABLES:
            self.connection.execute(
                f"CREATE VIEW {table} AS SELECT * FROM read_parquet({_quote(self.source.file(table))})"
            )

    def execute_sql(self, sql: str) -> Result:
        cursor = self.connection.execute(sql)
        columns = [d[0] for d in cursor.description]
        return Result(columns, [tuple(r) for r in cursor.fetchall()])

    def teardown(self) -> None:
        connection = getattr(self, "connection", None)
        if connection is not None:
            connection.close()

    def versions(self) -> dict[str, str]:
        import duckdb

        return {"duckdb": duckdb.__version__}

    def settings(self) -> dict[str, Any]:
        """The values DuckDB reports as in force (`duckdb_settings()`), not the ones that were asked for."""
        wanted = ("threads", "memory_limit", "extension_directory", "autoinstall_known_extensions",
                  "autoload_known_extensions", "allow_unsigned_extensions", "allow_community_extensions",
                  "lock_configuration", "temp_directory")
        rows = self.connection.execute(
            "SELECT name, value FROM duckdb_settings() WHERE name IN (" + ", ".join(_quote(w) for w in wanted) + ")"
        ).fetchall()
        effective = {name: value for name, value in rows}
        effective["reads"] = "lazy: every query reads the Parquet files"
        return effective
