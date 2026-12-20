"""Rounds: what a benchmark round runs, described by a file of the repository (`bench/rounds/<name>.yaml`).

A round is the same everywhere it runs: `just bench <round> <scenario>` and the benchmark DAG name the same file, so the
result rows are the same apart from times. Nobody who can trigger the DAG can change what a round does, because the
DAG passes no parameter; to change a round, change the file (a reviewed change).

    description: text for people
    scales: [1]                  TPC-H scale factors (1 or 10; every one must exist as `bench-data` made it)
    engines: [duckdb, ...]      in this order (see ORDER below for why the order matters)
    queries: 1-22
    reps: 3                      repetitions of every query in ONE child process (rep 1 is cold, 2.. are warm)
    timeout_s: 900               seconds one query child may run (all its repetitions): a killed child is a result
    only_scales: {pandas: [1]}   engines that run only at some scales (pandas and Daft hold the tables in memory)
    smoke: true                  a short round for tests: fewer than 3 repetitions are allowed

The scenario (`4x4`, `4x8`) is NOT in the file: it is the budget of the container that runs the round, and the servers
(Spark cluster, Trino) are checked against it (`cluster.py`).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from flumendata_bench import catalogue
from flumendata_bench.engines import ENGINES, EXPERIMENTAL, engine_class

ROUNDS_DIR = Path(os.environ.get("FD_BENCH_ROUNDS") or Path(__file__).resolve().parents[1] / "rounds")
# 0.01 is the scale of the unit tests (a round file of the tests); the shipped rounds use 1 and 10.
KNOWN_SCALES = (0.01, 1.0, 10.0)
MIN_REPS = 3

# Engines that run inside the runner come first and the servers (Spark cluster, Trino) last: the JVMs of the servers
# keep
# the heap they grew to, and on a host that is shared by the whole stack that memory must not push the in-container
# engines (or the host) over their limit. The comparison is not affected by the order: every engine has its own process
# (every query has one) and the page cache of the host is the same story for all of them (said in the methodology).
ORDER = ("duckdb", "datafusion", "polars", "sail", "daft", "pandas", "spark_local", "spark_connect", "trino")


class RoundError(ValueError):
    """The round file is not valid."""


@dataclass(frozen=True)
class Round:
    name: str
    description: str
    scales: tuple[float, ...]
    engines: tuple[str, ...]
    queries: str
    reps: int
    timeout_s: float
    only_scales: dict[str, tuple[float, ...]] = field(default_factory=dict)
    smoke: bool = False

    def engines_at(self, scale: float) -> tuple[str, ...]:
        return tuple(e for e in self.engines if scale in self.only_scales.get(e, self.scales))

    @property
    def needs_trino(self) -> bool:
        return "trino" in self.engines

    @property
    def needs_spark_cluster(self) -> bool:
        return "spark_connect" in self.engines

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "scales": list(self.scales),
            "engines": list(self.engines),
            "queries": self.queries,
            "reps": self.reps,
            "timeout_s": self.timeout_s,
            "only_scales": {k: list(v) for k, v in self.only_scales.items()},
            "smoke": self.smoke,
        }


def available() -> list[str]:
    return sorted(p.stem for p in ROUNDS_DIR.glob("*.yaml"))


def load(name: str, directory: Path | None = None) -> Round:
    """Read and validate `<name>.yaml`. Raises `RoundError` with a message that says what to fix."""
    folder = directory or ROUNDS_DIR
    if not name or "/" in name or name.startswith("."):
        raise RoundError(f"invalid round name {name!r}")
    path = folder / f"{name}.yaml"
    if not path.is_file():
        raise RoundError(f"no round {name!r}: {path} does not exist (available: {', '.join(available()) or 'none'})")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise RoundError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise RoundError(f"{path}: expected a mapping")
    unknown = set(data) - {"description", "scales", "engines", "queries", "reps", "timeout_s", "only_scales", "smoke"}
    if unknown:
        raise RoundError(f"{path}: unknown key(s) {sorted(unknown)}")

    def need(key: str) -> Any:
        if key not in data:
            raise RoundError(f"{path}: missing {key!r}")
        return data[key]

    scales = tuple(float(s) for s in need("scales"))
    if not scales or any(s not in KNOWN_SCALES for s in scales):
        raise RoundError(f"{path}: scales must be a list of {KNOWN_SCALES}, got {list(scales)}")
    names = list(need("engines"))
    known = {*ENGINES, *EXPERIMENTAL}
    bad = [n for n in names if n not in known]
    if bad or not names or len(set(names)) != len(names):
        raise RoundError(f"{path}: engines must be distinct names among {sorted(known)} (got {names})")
    engines = tuple(sorted(names, key=lambda n: ORDER.index(n) if n in ORDER else len(ORDER)))
    queries = str(data.get("queries", "1-22"))
    try:
        catalogue.parse_query_list(queries)
    except Exception as exc:
        raise RoundError(f"{path}: queries {queries!r}: {exc}") from exc
    reps = int(need("reps"))
    smoke = data.get("smoke", False)
    if not isinstance(smoke, bool):
        raise RoundError(f"{path}: smoke must be true or false (a YAML boolean), not {smoke!r}")
    if "smoke" in data:
        # scripts/bench-env.sh reads this key with a grep: the two readers must agree, so the file must say it plainly.
        lines = [ln for ln in path.read_text().splitlines() if re.match(r"^smoke:", ln)]
        if len(lines) != 1 or not re.fullmatch(r"smoke:[ \t]*(true|false)[ \t]*", lines[0]):
            raise RoundError(f"{path}: `smoke:` must be one line `smoke: true` or `smoke: false`")
    if reps < 1 or (reps < MIN_REPS and not smoke):
        raise RoundError(f"{path}: reps is {reps}; a round that is not `smoke: true` needs at least {MIN_REPS}")
    timeout_s = float(need("timeout_s"))
    if timeout_s <= 0:
        raise RoundError(f"{path}: timeout_s must be positive: a round without a time limit per query can hang")
    only: dict[str, tuple[float, ...]] = {}
    for engine, allowed in (data.get("only_scales") or {}).items():
        if engine not in names:
            raise RoundError(f"{path}: only_scales names {engine!r}, which is not in engines")
        only[engine] = tuple(float(s) for s in allowed)
    for engine in names:
        # Whether the class can run at a scale is a property of the engine, not of the file: Daft and pandas hold the
        # tables in memory and the file must say where they stop.
        if engine_class(engine).data_access == "in_memory" and engine not in only and max(scales) > 1:
            raise RoundError(f"{path}: {engine} holds the tables in memory: list its scales in only_scales")
    return Round(name, str(data.get("description", "")).strip(), scales, engines, queries, reps, timeout_s, only, smoke)
