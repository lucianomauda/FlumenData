"""Measurements of one query run: wall time, CPU time, peak memory.

* wall time: `time.perf_counter()` around the run;
* CPU time: user + system seconds of the process tree (this process, its threads and its children, for example the JVM
  of Spark local mode), as the difference of two `psutil` snapshots;
* peak memory: the largest sum of the resident set sizes of the process tree, sampled every 50 ms from a thread (a
  short spike between two samples can be missed; the container's `memory.peak` is the exact figure for the container,
  and is reported too, cumulative since the container started).

For an engine that runs in a server (Spark cluster, Trino) these are the numbers of the CLIENT process; the server side
is measured by the runner of task 4.3.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

INTERVAL = 0.05


def _tree() -> list[psutil.Process]:
    me = psutil.Process()
    try:
        return [me, *me.children(recursive=True)]
    except psutil.Error:
        return [me]


def _cpu_snapshot() -> dict[int, float]:
    snapshot = {}
    for process in _tree():
        try:
            times = process.cpu_times()
            snapshot[process.pid] = times.user + times.system + getattr(times, "children_user", 0.0)
        except psutil.Error:
            continue
    return snapshot


def _rss_total() -> int:
    total = 0
    for process in _tree():
        try:
            total += process.memory_info().rss
        except psutil.Error:
            continue
    return total


def cgroup_memory_peak_mib() -> float | None:
    """`memory.peak` of this container's cgroup (cumulative since the container started), or None."""
    try:
        return round(int(Path("/sys/fs/cgroup/memory.peak").read_text()) / 2**20, 1)
    except (OSError, ValueError):
        return None


@dataclass
class Measurement:
    wall_s: float = 0.0
    cpu_s: float = 0.0
    peak_rss_mib: float = 0.0


class Meter:
    """`with Meter() as m: ...` then read `m.result`."""

    def __init__(self) -> None:
        self.result = Measurement()
        self._stop = threading.Event()
        self._peak = 0
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self) -> None:
        while not self._stop.is_set():
            self._peak = max(self._peak, _rss_total())
            self._stop.wait(INTERVAL)

    def __enter__(self) -> Meter:
        self._cpu_before = _cpu_snapshot()
        self._peak = _rss_total()
        self._started = time.perf_counter()
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        wall = time.perf_counter() - self._started
        self._stop.set()
        self._thread.join()
        after = _cpu_snapshot()
        cpu = sum(max(0.0, value - self._cpu_before.get(pid, 0.0)) for pid, value in after.items())
        self._peak = max(self._peak, _rss_total())
        self.result = Measurement(wall_s=wall, cpu_s=cpu, peak_rss_mib=round(self._peak / 2**20, 1))
