"""Resource scenarios: the CPU and memory budget every engine is compared under.

A scenario name is `<CPUs>x<GiB>`: `4x4` is 4 CPUs and 4 GiB ("1 worker" of the Spark cluster), `8x8` is 8 CPUs and
8 GiB ("2 workers"). The container (or the Spark cluster plus driver) is given exactly this budget from outside;
the harness sets what the engine itself must know, because a CFS quota does not change `os.cpu_count()` and most
engines size their thread pools from it: the thread count, and a memory cap for the engines that have one.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

# Engines with an own memory cap (DuckDB, DataFusion, Sail's pool, the JVM heaps of Spark local mode) get this share of
# the budget; the rest is the interpreter, the Arrow buffers outside the engine's accounting and the page cache the
# kernel charges to the container.
MEMORY_FRACTION = 0.75

# Environment variables that set the size of a thread pool of the native libraries, set BEFORE they are imported.
THREAD_ENVIRONMENT = (
    "POLARS_MAX_THREADS",
    "TOKIO_WORKER_THREADS",
    "RAYON_NUM_THREADS",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


@dataclass(frozen=True)
class Scenario:
    name: str
    cpus: int
    memory_gib: int

    @classmethod
    def parse(cls, name: str) -> Scenario:
        match = re.fullmatch(r"(\d+)x(\d+)", name)
        if not match or int(match[1]) < 1 or int(match[2]) < 1:
            raise ValueError(f"unknown scenario {name!r}: expected <CPUs>x<GiB>, for example 4x4 or 8x8")
        return cls(name=name, cpus=int(match[1]), memory_gib=int(match[2]))

    @property
    def memory_bytes(self) -> int:
        return self.memory_gib * 2**30

    @property
    def engine_memory_bytes(self) -> int:
        """The cap an engine with its own memory accounting is given (`MEMORY_FRACTION` of the budget)."""
        return int(self.memory_bytes * MEMORY_FRACTION)

    @property
    def engine_memory_mib(self) -> int:
        return self.engine_memory_bytes // 2**20

    def apply_thread_environment(self) -> None:
        """Set the thread-pool variables of the native libraries to the CPU count. Call before importing an engine."""
        for variable in THREAD_ENVIRONMENT:
            os.environ[variable] = str(self.cpus)

    def matches_cgroup(self, root: str | Path = "/sys/fs/cgroup") -> bool | None:
        """Does THIS container have the scenario's budget? Measured from its own cgroup (v2): `cpu.max` (quota / period
        equals the CPUs) and `memory.max` (equals the memory). False when a limit is absent ("max") or differs; None
        when the files cannot be read (never True without evidence)."""
        base = Path(root)
        try:
            quota, period = (base / "cpu.max").read_text().split()[:2]
            memory = (base / "memory.max").read_text().strip()
        except (OSError, ValueError):
            return None
        cpu_ok = quota != "max" and period.isdigit() and int(period) > 0 and quota.isdigit() and (
            abs(int(quota) / int(period) - self.cpus) < 1e-6
        )
        memory_ok = memory.isdigit() and int(memory) == self.memory_bytes
        return cpu_ok and memory_ok

    def describe(self) -> dict[str, object]:
        return {
            "scenario": self.name,
            "cpus": self.cpus,
            "memory_bytes": self.memory_bytes,
            "engine_memory_bytes": self.engine_memory_bytes,
        }
