"""The reference answers: DuckDB's `tpch_answers()`.

The official TPC-H answers cannot be committed (they carry the TPC EULA), so they are computed at run time by the `tpch`
extension of DuckDB, which the engine-lab image bakes with a checksum (images/bench/Dockerfile). The extension holds the
answer sets of scale factors 0.01, 0.1, 1 (and others); `answer()` returns None for a scale factor without one, and the
validation then falls back to the agreement of two engines (`cli agree`).

DuckDB is opened as everywhere in the harness: autoinstall and autoload off, the extension directory of the image.
"""

from __future__ import annotations

import os

from flumendata_bench.engines.duckdb_engine import open_connection


class OfficialAnswers:
    def __init__(self, extension_directory: str | None = None) -> None:
        directory = extension_directory or os.environ.get("FD_DUCKDB_EXTENSION_DIR")
        connection = open_connection(directory, threads=1, memory_limit_mib=256, extensions=("tpch",))
        rows = connection.execute("SELECT scale_factor, query_nr, answer FROM tpch_answers()").fetchall()
        connection.close()
        self._answers = {(float(sf), int(n)): text for sf, n, text in rows}

    def scales(self) -> list[float]:
        return sorted({sf for sf, _ in self._answers})

    def answer(self, scale: float, query: int) -> str | None:
        return self._answers.get((float(scale), query))
