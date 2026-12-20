"""Resource scenarios: the CPU and memory budget every engine is compared under.

A scenario name is `<CPUs>x<GiB>`: `4x4` is 4 CPUs and 4 GiB (intended for 16 GB hosts; measured on a 24 GiB host),
`4x8` is 4 CPUs and 8 GiB. The container (or the whole Spark cluster, driver plus worker) is given exactly this
budget from outside;
the harness sets what the engine itself must know, because a CFS quota does not change `os.cpu_count()` and most
engines size their thread pools from it: the thread count, and a memory cap for the engines that have one.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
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


# The numbers of a scenario live in ONE place: bench/scenarios/<name>.env (plain KEY=VALUE lines). This module reads
# them and scripts/bench-scenario.sh sources them, so the recipe that applies a scenario and the check that refuses a
# round that does not match it cannot disagree.
SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "scenarios"
LAYOUT_KEYS = (
    "SCENARIO_CPUS",
    "SCENARIO_MEMORY_GIB",
    "SPARK_DRIVER_CPUS",
    "SPARK_DRIVER_MIB",
    "SPARK_DRIVER_HEAP_MIB",
    "SPARK_WORKERS",
    "SPARK_WORKER_CORES",
    "SPARK_WORKER_MIB",
    "SPARK_EXECUTOR_HEAP_MIB",
)


def read_scenario_file(name: str, directory: Path = SCENARIOS_DIR) -> dict[str, int]:
    """The integers of `bench/scenarios/<name>.env`. Raises ValueError when the file is missing or incomplete."""
    path = directory / f"{name}.env"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"scenario {name}: {path} cannot be read ({exc.strerror})") from exc
    values: dict[str, int] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or not re.fullmatch(r"\d+", value):
            raise ValueError(f"scenario {name}: {path.name}: expected KEY=<integer>, found {line!r}")
        values[key] = int(value)
    missing = [key for key in LAYOUT_KEYS if key not in values]
    if missing:
        raise ValueError(f"scenario {name}: {path.name} lacks {', '.join(missing)}")
    return values


@dataclass(frozen=True)
class SparkLayout:
    driver_cpus: int
    driver_container_mib: int
    driver_heap_mib: int
    workers: int
    cores_per_worker: int
    worker_container_mib: int
    executor_heap_mib: int


@dataclass(frozen=True)
class Scenario:
    name: str
    cpus: int
    memory_gib: int

    @classmethod
    def parse(cls, name: str) -> Scenario:
        match = re.fullmatch(r"(\d+)x(\d+)", name)
        if not match or int(match[1]) < 1 or int(match[2]) < 1:
            raise ValueError(f"unknown scenario {name!r}: expected <CPUs>x<GiB>, for example 4x4 or 4x8")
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

    def spark_layout(self, directory: Path = SCENARIOS_DIR) -> SparkLayout:
        """How the Spark cluster shares this budget, as listed in `bench/scenarios/<name>.env`: the driver (the
        spark-connect container: CPUs, memory, heap), the workers (count, cores, container memory) and the executor
        heap. `just bench-scenario` applies exactly this and the runner checks it (`cluster.check_spark`). The memory
        of the cluster must fit the budget; a scenario is a (CPUs, memory) pair, so the CPUs of the cluster need not be
        equal to its memory in GiB."""
        values = read_scenario_file(self.name, directory)
        if values["SCENARIO_CPUS"] != self.cpus or values["SCENARIO_MEMORY_GIB"] != self.memory_gib:
            raise ValueError(f"scenario {self.name}: {self.name}.env says another budget than its name")
        layout = SparkLayout(
            driver_cpus=values["SPARK_DRIVER_CPUS"],
            driver_container_mib=values["SPARK_DRIVER_MIB"],
            driver_heap_mib=values["SPARK_DRIVER_HEAP_MIB"],
            workers=values["SPARK_WORKERS"],
            cores_per_worker=values["SPARK_WORKER_CORES"],
            worker_container_mib=values["SPARK_WORKER_MIB"],
            executor_heap_mib=values["SPARK_EXECUTOR_HEAP_MIB"],
        )
        if layout.workers < 1 or layout.workers > 2:
            raise ValueError(f"scenario {self.name}: the stack has one worker and one more in the `scale` profile")
        if layout.driver_container_mib + layout.workers * layout.worker_container_mib > self.memory_gib * 1024:
            raise ValueError(f"scenario {self.name}: the Spark cluster needs more memory than the budget")
        if layout.driver_cpus + layout.workers * layout.cores_per_worker > self.cpus:
            raise ValueError(f"scenario {self.name}: the Spark cluster needs more CPUs than the budget")
        heaps_fit = (
            layout.driver_heap_mib < layout.driver_container_mib
            and layout.executor_heap_mib < layout.worker_container_mib
        )
        if not heaps_fit:
            raise ValueError(f"scenario {self.name}: a JVM heap must be smaller than its container")
        return layout

    @property
    def trino_heap_bytes(self) -> int:
        """The JVM heap Trino must report (`-XX:MaxRAMPercentage=75` of the container's memory)."""
        return int(self.memory_bytes * MEMORY_FRACTION)

    def describe(self) -> dict[str, object]:
        described: dict[str, object] = {
            "scenario": self.name,
            "cpus": self.cpus,
            "memory_bytes": self.memory_bytes,
            "engine_memory_bytes": self.engine_memory_bytes,
        }
        try:
            described["spark_layout"] = asdict(self.spark_layout())
        except ValueError:
            described["spark_layout"] = None  # a scenario without a Spark layout (the unit tests use 2x2)
        return described
