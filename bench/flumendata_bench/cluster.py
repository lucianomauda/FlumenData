"""The servers a round depends on: is the live Spark cluster and Trino the scenario's budget?

A scenario is a TOTAL budget that every engine gets (`scenario.py`). The in-container engines get it from their own
container; Spark and Trino run in other containers that `just bench-scenario <name>` resizes from outside. The DAG never
changes containers, so the runner CHECKS the live servers before a round and REFUSES a round whose servers do not match
(`RoundRefused`), with a message that names the recipe.

What the runner can reach (it is on the client network only): Trino's `GET /v1/status` (processors, JVM heap) and Spark
Connect. The Spark master's REST page is on the cluster network and out of reach, so the cluster is measured through
Spark Connect itself: the session's configuration (executor cores and memory, driver memory) and a small Python
job whose tasks read the cgroup of the WORKER CONTAINER they run in (`cpu.max`, `memory.max`, `memory.swap.max`,
`memory.peak`). The count of distinct worker hosts, their cores, their memory limit and that they cannot swap
are therefore measured, not asserted. The driver container's own limit cannot be read from a client: its heap
(`spark.driver.memory`) and its CPU limit (the server carries it in its SparkConf) are checked; its memory and
swap limits are the ones the recipe applied.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from flumendata_bench.scenario import Scenario

MIB = 2**20
# Trino's general memory pool is the heap minus `memory.heap-headroom-per-node` (25% of the heap in a scenario).
POOL_FRACTION = 0.75


class RoundRefused(RuntimeError):
    """The live servers do not match the scenario: nothing ran."""


@dataclass
class Check:
    name: str
    ok: bool
    problems: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "problems": self.problems, "details": self.details}


# ---- Trino -------------------------------------------------------------------------------------------------------


def trino_status(host: str, port: int, timeout: float = 10) -> dict[str, Any]:
    """`GET /v1/status` of Trino (no authentication; the runner reaches it on the client network)."""
    with urllib.request.urlopen(f"http://{host}:{port}/v1/status", timeout=timeout) as response:
        return json.load(response)


def check_trino(scenario: Scenario, status: dict[str, Any]) -> Check:
    """Processors equal the scenario's CPUs and the heap is 75% of its memory (what `jvm.config` of the scenario
    sets)."""
    processors = status.get("processors")
    heap = status.get("heapAvailable")
    want_heap = scenario.trino_heap_bytes
    problems = []
    if processors != scenario.cpus:
        problems.append(f"Trino reports {processors} processors, the scenario {scenario.name} has {scenario.cpus}")
    if not isinstance(heap, int) or abs(heap - want_heap) > 0.03 * want_heap:
        problems.append(
            f"Trino's JVM heap is {_gib(heap)}, the scenario {scenario.name} expects {_gib(want_heap)} "
            f"(75% of {scenario.memory_gib} GiB)"
        )
    pool = (status.get("memoryInfo") or {}).get("pool") or {}
    # The memory rule (query memory per node 50% and headroom 25% of the heap, conf/trino-scenario/config.properties) is
    # applied when the general memory pool is the heap minus the headroom: 75% of the heap. Without it a query meets
    # the default 640 MB per node and a Q21 error would be recorded as a result of the scenario.
    pool_bytes = pool.get("maxBytes")
    # Compared with the heap Trino ACTUALLY has (the heap check above already covers the scenario's heap), so that this
    # message is about the memory rule alone.
    want_pool = int((heap if isinstance(heap, int) else want_heap) * POOL_FRACTION)
    if not isinstance(pool_bytes, int) or abs(pool_bytes - want_pool) > 0.03 * want_pool:
        problems.append(
            f"Trino's memory pool is {_gib(pool_bytes)}, {_gib(want_pool)} expected for its heap (the heap minus a "
            "headroom of 25%): the memory rule of conf/trino-scenario/config.properties is not in effect"
        )
    details = {
        "processors": processors,
        "heap_available_bytes": heap,
        "memory_pool_max_bytes": pool.get("maxBytes"),
        "node_version": (status.get("nodeVersion") or {}).get("version"),
    }
    return Check("trino", not problems, problems, details)


def _gib(value: Any) -> str:
    return f"{value / 2**30:.2f} GiB" if isinstance(value, int | float) else "unknown"


class TrinoSampler:
    """Samples Trino's JVM memory (heap + non-heap used, `GET /v1/status`) once a second while an engine runs, so that
    the server side of the Trino engine has a peak. A sample can miss a short spike: the figure is a sampled peak."""

    def __init__(self, host: str, port: int, interval: float = 1.0) -> None:
        self.host, self.port, self.interval = host, port, interval
        self.peak_bytes = 0
        self.samples = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                status = trino_status(self.host, self.port, timeout=5)
                used = int(status.get("heapUsed", 0)) + int(status.get("nonHeapUsed", 0))
                self.peak_bytes = max(self.peak_bytes, used)
                self.samples += 1
            except Exception:  # a sample that fails is a missing sample, never an error of the round
                pass
            self._stop.wait(self.interval)

    def __enter__(self) -> TrinoSampler:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def result(self) -> dict[str, Any]:
        return {"server_jvm_used_peak_mib": round(self.peak_bytes / MIB, 1), "samples": self.samples}


# ---- Spark cluster, through Spark Connect -----------------------------------------------------------------------

# `spark.flumendata.driver.cpus` is not a Spark setting: the server is started with the CPU limit of its own container
# in it (compose/spark.yaml), so that a client can read what a client cannot see (a container limit).
DRIVER_CPUS_KEY = "spark.flumendata.driver.cpus"
# Recorded as information only (ADR-003: the stack releases idle executors, minExecutors 0); it is not checked.
MIN_EXECUTORS_KEY = "spark.dynamicAllocation.minExecutors"
CONF_KEYS = (
    "spark.executor.cores",
    "spark.executor.memory",
    "spark.driver.memory",
    DRIVER_CPUS_KEY,
    MIN_EXECUTORS_KEY,
)


def _conf(spark: Any, key: str) -> str | None:
    try:
        return spark.conf.get(key)
    except Exception:
        pass
    try:  # a key of the server's own SparkConf: `SET key` answers with it
        rows = spark.sql(f"SET {key}").collect()
        value = rows[0][1] if rows else None
        return None if value is None or str(value).startswith("<undefined>") else str(value)
    except Exception:
        return None


def spark_conf(spark: Any) -> dict[str, str | None]:
    return {key: _conf(spark, key) for key in CONF_KEYS}


def probe_workers(spark: Any, scenario: Scenario, seconds: float = 1.5) -> list[dict[str, Any]]:
    """Run a small Python job whose tasks report the cgroup of the worker container they run in. Dynamic allocation
    starts executors on demand, so the job has enough tasks, each of them waiting `seconds`, for every worker to get
    one. Returns one dict per distinct worker host."""
    from pyspark.sql import functions as F
    from pyspark.sql.types import StringType

    def probe(_: int) -> str:  # runs in the Python worker of an executor, so it imports what it needs
        import json as j
        import socket
        import time as t

        t.sleep(seconds)

        def read(path: str) -> str | None:
            try:
                with open(path) as handle:
                    return handle.read().strip()
            except OSError:
                return None

        usage = None
        for line in (read("/sys/fs/cgroup/cpu.stat") or "").splitlines():
            if line.startswith("usage_usec"):
                usage = int(line.split()[1])
        return j.dumps(
            {
                "host": socket.gethostname(),
                "cpu_max": read("/sys/fs/cgroup/cpu.max"),
                "memory_max": read("/sys/fs/cgroup/memory.max"),
                "memory_peak": read("/sys/fs/cgroup/memory.peak"),
                "memory_swap_max": read("/sys/fs/cgroup/memory.swap.max"),
                "cpu_usage_usec": usage,
            }
        )

    tasks = scenario.cpus * 8
    frame = spark.range(tasks, numPartitions=tasks).select(F.udf(probe, StringType())("id").alias("p")).distinct()
    seen: dict[str, dict[str, Any]] = {}
    for row in frame.collect():
        info = json.loads(row[0])
        # Several tasks of one host report different peaks while they run: keep the largest.
        previous = seen.get(info["host"])
        if previous is None or int(info["memory_peak"] or 0) >= int(previous["memory_peak"] or 0):
            seen[info["host"]] = info
    return list(seen.values())


def worker_view(probes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The probes of `probe_workers` as numbers: cpus (quota / period), memory limit and peak in bytes."""
    view = []
    for p in probes:
        cpus = None
        try:
            quota, period = str(p["cpu_max"]).split()[:2]
            cpus = None if quota == "max" else int(quota) / int(period)
        except (ValueError, KeyError, TypeError):
            pass
        memory = str(p.get("memory_max"))
        view.append(
            {
                "host": p["host"],
                "cpus": cpus,
                "memory_max_bytes": int(memory) if memory.isdigit() else None,
                "memory_peak_bytes": int(p["memory_peak"]) if str(p.get("memory_peak")).isdigit() else None,
                # "0" = no swap; "max" = unlimited swap; None = the kernel has no swap accounting (no swap to use).
                "memory_swap_max": p.get("memory_swap_max"),
                "cpu_usage_usec": p.get("cpu_usage_usec"),
            }
        )
    return sorted(view, key=lambda w: w["host"])


def check_spark(scenario: Scenario, conf: dict[str, str | None], probes: list[dict[str, Any]]) -> Check:
    layout = scenario.spark_layout()
    view = worker_view(probes)
    problems = []
    # The CPU limit of the driver container, which a client cannot read: the server has it in its SparkConf.
    if conf.get(DRIVER_CPUS_KEY) != str(layout.driver_cpus):
        problems.append(
            f"the driver container has {conf.get(DRIVER_CPUS_KEY)} CPU(s) ({DRIVER_CPUS_KEY}; 0 = no limit), "
            f"the scenario {scenario.name} gives it {layout.driver_cpus}"
        )
    if conf.get("spark.executor.cores") != str(layout.cores_per_worker):
        problems.append(
            f"spark.executor.cores is {conf.get('spark.executor.cores')}, expected {layout.cores_per_worker}"
        )
    if _mib(conf.get("spark.executor.memory")) != layout.executor_heap_mib:
        problems.append(
            f"spark.executor.memory is {conf.get('spark.executor.memory')}, expected {layout.executor_heap_mib}m "
            f"(as bench/scenarios/{scenario.name}.env lists, for a worker of {layout.worker_container_mib} MiB)"
        )
    if _mib(conf.get("spark.driver.memory")) != layout.driver_heap_mib:
        problems.append(
            f"spark.driver.memory is {conf.get('spark.driver.memory')}, expected {layout.driver_heap_mib}m "
            f"(as bench/scenarios/{scenario.name}.env lists, for a driver of {layout.driver_container_mib} MiB)"
        )
    if len(view) != layout.workers:
        problems.append(f"{len(view)} worker(s) answered, the scenario {scenario.name} has {layout.workers}")
    for worker in view:
        if worker["cpus"] != layout.cores_per_worker:
            problems.append(
                f"worker {worker['host']} has a CPU limit of {worker['cpus']}, expected {layout.cores_per_worker}"
            )
        if worker["memory_max_bytes"] != layout.worker_container_mib * MIB:
            problems.append(
                f"worker {worker['host']} has a memory limit of {_gib(worker['memory_max_bytes'])}, expected "
                f"{layout.worker_container_mib} MiB"
            )
        if worker["memory_swap_max"] not in ("0", None):
            problems.append(
                f"worker {worker['host']} may use swap (memory.swap.max {worker['memory_swap_max']}): a scenario "
                "is a hard memory budget"
            )
    details = {
        "configuration": conf,
        "workers": view,
        "expected": {
            "driver_cpus": layout.driver_cpus,
            "workers": layout.workers,
            "worker_container_mib": layout.worker_container_mib,
            "executor_heap_mib": layout.executor_heap_mib,
            "driver_container_mib": layout.driver_container_mib,
            "driver_heap_mib": layout.driver_heap_mib,
        },
        "driver_container_limit": "memory and swap: applied by the recipe, a client cannot read them; "
        "CPUs: read from the server's SparkConf",
    }
    return Check("spark_cluster", not problems, problems, details)


def _mib(value: str | None) -> int | None:
    """`768m` or `2g` as MiB (None when absent or not understood)."""
    if not value:
        return None
    text = value.strip().lower()
    units = {"k": 1 / 1024, "m": 1, "g": 1024, "t": 1024 * 1024}
    try:
        if text[-1] in units:
            return int(float(text[:-1]) * units[text[-1]])
        return int(text) // MIB
    except ValueError:
        return None


def spark_snapshot(
    url: str, scenario: Scenario, retries: int = 3
) -> tuple[dict[str, str | None], list[dict[str, Any]]]:
    """Open a Spark Connect session, read the configuration and probe the workers (repeating the probe while fewer
    workers answer than the scenario has: dynamic allocation needs a moment). The session is closed."""
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.remote(url).getOrCreate()
    try:
        conf = spark_conf(spark)
        want = scenario.spark_layout().workers
        probes: list[dict[str, Any]] = []
        for attempt in range(retries):
            probes = probe_workers(spark, scenario)
            if len(probes) >= want:
                break
            time.sleep(2 * (attempt + 1))
        return conf, probes
    finally:
        spark.stop()
        # A Connect session marks the process as a Connect client; the engines that run in children must not inherit it.
        os.environ.pop("SPARK_CONNECT_MODE_ENABLED", None)
