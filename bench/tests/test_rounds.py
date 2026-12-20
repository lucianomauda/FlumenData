"""Task 4.3: rounds, the checks that refuse a round, the round driver and the loader's mapping. No stack needed: the
servers are faked, the data is the scale factor 0.01 of `conftest.py`, and the Delta merge is tested in the stack
(tests/test_14_bench_results.py)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from flumendata_bench import cluster, load, rounds, runner
from flumendata_bench.scenario import Scenario

GIB = 2**30
HARNESS = Path(__file__).resolve().parents[1]


# ---- scenario layouts -------------------------------------------------------------------------------------------


def test_spark_layouts_of_the_two_scenarios():
    s4 = Scenario.parse("4x4").spark_layout()
    assert (s4.driver_container_mib, s4.driver_heap_mib) == (1280, 512)
    assert (s4.workers, s4.cores_per_worker, s4.worker_container_mib, s4.executor_heap_mib) == (1, 3, 2816, 1600)
    s8 = Scenario.parse("4x8").spark_layout()
    assert (s8.driver_container_mib, s8.driver_heap_mib) == (2048, 1536)
    assert (s8.workers, s8.cores_per_worker, s8.worker_container_mib, s8.executor_heap_mib) == (1, 3, 6144, 4608)
    # the memory of the budget is all accounted for: driver + workers
    for layout, total in ((s4, 4096), (s8, 8192)):
        assert layout.driver_container_mib + layout.workers * layout.worker_container_mib == total
        assert layout.driver_cpus >= 1  # the driver has a CPU limit in every scenario
        # the WHOLE cluster fits the CPUs of the budget too
        assert layout.driver_cpus + layout.workers * layout.cores_per_worker == 4
    with pytest.raises(ValueError):
        Scenario.parse("2x2").spark_layout()
    assert Scenario.parse("4x4").trino_heap_bytes == 3 * GIB
    assert Scenario.parse("4x8").trino_heap_bytes == 6 * GIB


def test_the_scenario_files_are_the_one_source_and_are_checked(tmp_path):
    from flumendata_bench.scenario import LAYOUT_KEYS, read_scenario_file

    # the files shipped under bench/scenarios are complete and agree with their names
    for name in ("4x4", "4x8"):
        values = read_scenario_file(name)
        assert set(LAYOUT_KEYS) <= set(values)
        assert Scenario.parse(name).spark_layout().driver_cpus == values["SPARK_DRIVER_CPUS"]
    good = (HARNESS / "scenarios" / "4x4.env").read_text()
    # a scenario is a (CPUs, memory) pair that need not be equal: the shape of the cluster is the file's
    shaped = good.replace("SPARK_DRIVER_CPUS=1", "SPARK_DRIVER_CPUS=2")
    shaped = shaped.replace("SPARK_WORKER_CORES=3", "SPARK_WORKER_CORES=2")
    (tmp_path / "4x4.env").write_text(shaped)
    assert Scenario.parse("4x4").spark_layout(tmp_path).driver_cpus == 2
    for bad, message in (
        (good.replace("SPARK_WORKER_MIB=2816", "SPARK_WORKER_MIB=4096"), "more memory than the budget"),
        (good.replace("SPARK_DRIVER_HEAP_MIB=512", "SPARK_DRIVER_HEAP_MIB=1280"), "heap must be smaller"),
        (good.replace("SCENARIO_CPUS=4", "SCENARIO_CPUS=8"), "another budget"),
        (good.replace("SPARK_WORKERS=1", "SPARK_WORKERS=3"), "one more in the `scale` profile"),
        (good.replace("SPARK_WORKER_CORES=3", "SPARK_WORKER_CORES=4"), "more CPUs than the budget"),
        (good.replace("SPARK_DRIVER_CPUS=1\n", ""), "lacks SPARK_DRIVER_CPUS"),
        (good + "SPARK_X = 3\n", "expected KEY"),
    ):
        (tmp_path / "4x4.env").write_text(bad)
        with pytest.raises(ValueError, match=message):
            Scenario.parse("4x4").spark_layout(tmp_path)
    with pytest.raises(ValueError, match="cannot be read"):
        Scenario.parse("5x5").spark_layout(tmp_path)


# ---- round files ------------------------------------------------------------------------------------------------


def test_the_shipped_rounds_are_valid():
    smoke = rounds.load("smoke")
    assert (
        smoke.smoke
        and smoke.engines == ("duckdb", "polars")
        and not smoke.needs_trino
        and not smoke.needs_spark_cluster
    )
    full = rounds.load("full-sf1")
    # in-container engines first, the servers last
    assert full.engines == (
        "duckdb",
        "datafusion",
        "polars",
        "sail",
        "daft",
        "pandas",
        "spark_local",
        "spark_connect",
        "trino",
    )
    assert full.reps >= 3 and full.needs_trino and full.needs_spark_cluster and not full.smoke
    ten = rounds.load("full-sf10")
    assert ten.scales == (10.0,)
    # pandas and Daft are not listed at all (round.json must not show nine engines for a round of seven)
    assert "pandas" not in ten.engines and "daft" not in ten.engines and len(ten.engines) == 7
    assert "trino" in ten.engines_at(10.0)
    assert set(rounds.available()) >= {"smoke", "full-sf1", "full-sf10"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("description: x\nscales: [1]\nengines: [duckdb]\nreps: 3\n", "missing 'timeout_s'"),
        ("scales: [1]\nengines: [duckdb]\nreps: 3\ntimeout_s: 0\n", "timeout_s must be positive"),
        ("scales: [1]\nengines: [duckdb]\nreps: 2\ntimeout_s: 60\n", "at least 3"),
        ("scales: [1]\nengines: [nonesuch]\nreps: 3\ntimeout_s: 60\n", "engines must be"),
        ("scales: [1]\nengines: [duckdb, duckdb]\nreps: 3\ntimeout_s: 60\n", "engines must be"),
        ("scales: [5]\nengines: [duckdb]\nreps: 3\ntimeout_s: 60\n", "scales must be"),
        ("scales: [1]\nengines: [duckdb]\nreps: 3\ntimeout_s: 60\ncluster: yes\n", "unknown key"),
        ("scales: [10]\nengines: [pandas]\nreps: 3\ntimeout_s: 60\n", "holds the tables in memory"),
        ("scales: [1]\nengines: [duckdb]\nreps: 3\ntimeout_s: 60\nqueries: 99\n", "queries"),
        ("- a list\n", "expected a mapping"),
        ("scales: [1]\nengines: [duckdb]\nreps: 3\ntimeout_s: 60\nsmoke: 'true'\n", "smoke must be true or false"),
        (
            "scales: [1]\nengines: [duckdb]\nreps: 1\ntimeout_s: 60\nsmoke: true # short\n",
            "must be one line",
        ),
        (
            "scales: [1]\nengines: [duckdb]\nreps: 1\ntimeout_s: 60\nsmoke: true\nsmoke: true\n",
            "(must be one line|duplicate)",
        ),
    ],
)
def test_invalid_round_files_are_refused_with_a_reason(tmp_path, text, message):
    (tmp_path / "bad.yaml").write_text(text)
    with pytest.raises(rounds.RoundError, match=message):
        rounds.load("bad", tmp_path)


def test_round_names_cannot_leave_the_directory(tmp_path):
    for name in ("../x", "a/b", ".hidden", ""):
        with pytest.raises(rounds.RoundError):
            rounds.load(name, tmp_path)
    with pytest.raises(rounds.RoundError, match="no round"):
        rounds.load("absent", tmp_path)


# ---- the checks that refuse a round ----------------------------------------------------------------------------


def trino_status(processors: int, heap_gib: float, pool_fraction: float = 0.75) -> dict:
    """The /v1/status of Trino: the general memory pool is the heap minus the headroom (75% in a scenario)."""
    return {
        "processors": processors,
        "heapAvailable": int(heap_gib * GIB),
        "nodeVersion": {"version": "484"},
        "memoryInfo": {"pool": {"maxBytes": int(heap_gib * pool_fraction * GIB)}},
    }


def test_trino_check():
    ok = cluster.check_trino(Scenario.parse("4x4"), trino_status(4, 3))
    assert ok.ok and ok.details["processors"] == 4
    assert cluster.check_trino(Scenario.parse("4x8"), trino_status(4, 6)).ok
    # Trino as the stack ships it (32 CPUs seen, a heap of 1.5 GiB, headroom of 512 MiB): all three are named
    default = cluster.check_trino(Scenario.parse("4x4"), trino_status(32, 1.5, 2 / 3))
    assert not default.ok and len(default.problems) == 3
    assert "32 processors" in default.problems[0] and "1.50 GiB" in default.problems[1]
    assert "memory pool" in default.problems[2]
    assert not cluster.check_trino(Scenario.parse("4x8"), trino_status(4, 3)).ok
    # the scenario's JVM file without its config.properties: the right heap, the default memory rule
    assert not cluster.check_trino(Scenario.parse("4x4"), trino_status(4, 3, 0.5)).ok
    assert not cluster.check_trino(Scenario.parse("4x4"), {}).ok  # no status, no confirmation


def worker(host: str, cpus: int, memory_mib: int, peak_mib: int = 100, swap: str | None = "0") -> dict:
    return {
        "host": host,
        "cpu_max": f"{cpus * 100000} 100000",
        "memory_max": str(memory_mib * 2**20),
        "memory_peak": str(peak_mib * 2**20),
        "memory_swap_max": swap,
        "cpu_usage_usec": 1,
    }


def spark_conf(driver_cpus: int, executor: str, driver: str = "512m", min_executors: str = "0") -> dict:
    return {
        cluster.MIN_EXECUTORS_KEY: min_executors,
        cluster.DRIVER_CPUS_KEY: str(driver_cpus),
        "spark.executor.cores": "3",
        "spark.executor.memory": executor,
        "spark.driver.memory": driver,
    }


def test_spark_cluster_check():
    four = Scenario.parse("4x4")
    cpus = four.spark_layout().driver_cpus
    assert cluster.check_spark(four, spark_conf(cpus, "1600m"), [worker("w1", 3, 2816)]).ok
    eight = Scenario.parse("4x8")
    good8 = [worker("w1", 3, 6144)]
    assert cluster.check_spark(eight, spark_conf(cpus, "4608m", "1536m"), good8).ok
    # the default stack: 2 cores per worker, 3g executors, 4608m containers, a driver without a CPU limit
    stack = cluster.check_spark(four, spark_conf(0, "3g", "1280m"), [worker("w1", 0, 4608)])
    assert not stack.ok and len(stack.problems) >= 4
    assert any("driver container" in p for p in stack.problems)
    # a second worker (no scenario uses it), a worker with the wrong memory limit, a driver with another heap or CPUs
    assert not cluster.check_spark(eight, spark_conf(cpus, "4608m", "1536m"), good8 + [worker("w2", 3, 6144)]).ok
    assert not cluster.check_spark(four, spark_conf(cpus, "1600m"), [worker("w1", 3, 4096)]).ok
    assert not cluster.check_spark(four, spark_conf(cpus, "1600m", "1280m"), [worker("w1", 3, 2816)]).ok
    assert not cluster.check_spark(four, spark_conf(cpus + 1, "1600m"), [worker("w1", 3, 2816)]).ok
    # a worker that can swap is not a hard budget; a kernel without swap accounting has no swap to use
    assert not cluster.check_spark(four, spark_conf(cpus, "1600m"), [worker("w1", 3, 2816, swap="max")]).ok
    assert cluster.check_spark(four, spark_conf(cpus, "1600m"), [worker("w1", 3, 2816, swap=None)]).ok
    # minExecutors is information (ADR-003 keeps it at 0): any value is accepted, and it is recorded
    for value in ("0", "1", "2"):
        idle = cluster.check_spark(four, spark_conf(cpus, "1600m", min_executors=value), [worker("w1", 3, 2816)])
        assert idle.ok and idle.details["configuration"][cluster.MIN_EXECUTORS_KEY] == value
    # a configuration the session cannot read is not a confirmation
    assert not cluster.check_spark(four, {k: None for k in cluster.CONF_KEYS}, [worker("w1", 3, 2816)]).ok
    # spark.cores.max is not part of the check (the default stack has no such cap)
    assert "spark.cores.max" not in cluster.CONF_KEYS
    # the numbers of the probe
    view = cluster.worker_view([{**worker("w1", 4, 3072, 7), "cpu_max": "max 100000"}])
    assert view[0]["cpus"] is None and view[0]["memory_peak_bytes"] == 7 * 2**20


def test_the_manifest_must_be_the_committed_reference(monkeypatch, tmp_path):
    from flumendata_bench.source import S3Settings

    settings = S3Settings("http://x:1", "bench", "us-east-1", "AKIATESTKEY0001", "secret-value-0001")
    datagen = tmp_path / "bench-datagen"
    datagen.write_text(f'import os\nMANIFEST_SHA256 = {{\n    1: "{"a" * 64}",\n    10: "{"b" * 64}",\n}}\n')
    monkeypatch.setenv("FD_BENCH_DATAGEN", str(datagen))
    assert runner.committed_manifest_digests() == {1: "a" * 64, 10: "b" * 64}
    monkeypatch.setattr(Scenario, "matches_cgroup", lambda self, root="/sys/fs/cgroup": True)
    scenario = Scenario.parse("4x4")
    smoke = rounds.load("smoke")
    full = rounds.load("full-sf1")
    # the manifest in RustFS is the reference: recorded as a match
    monkeypatch.setattr(runner, "manifest_digest", lambda s, scale: "a" * 64)
    assert runner.preflight(smoke, scenario, settings)["data_reference_match"] == {"1": True}
    # another manifest: a smoke round records the mismatch, a full round is refused
    monkeypatch.setattr(runner, "manifest_digest", lambda s, scale: "c" * 64)
    assert runner.preflight(smoke, scenario, settings)["data_reference_match"] == {"1": False}
    with pytest.raises(cluster.RoundRefused, match="not the committed reference.*just bench-data 1"):
        runner.preflight(full, scenario, settings)
    # no reference to compare with (the file is not there, or it has no MANIFEST_SHA256): unknown, never "equal"
    monkeypatch.setenv("FD_BENCH_DATAGEN", str(tmp_path / "absent"))
    assert runner.committed_manifest_digests() == {}
    shipped = (HARNESS / "scenarios" / "4x4.env").read_bytes()
    assert runner.scenario_file_digest("4x4") == hashlib.sha256(shipped).hexdigest()
    assert runner.scenario_file_digest("2x2") is None
    assert runner.preflight(smoke, scenario, settings)["data_reference_match"] == {"1": None}
    datagen.write_text("MANIFEST_SHA256 = compute()\n")
    assert runner.committed_manifest_digests(datagen) == {}
    # the real reference of the image (the generator is installed in it) has both scale factors
    real = Path(runner.DATAGEN_SCRIPT)
    if real.is_file():
        assert set(runner.committed_manifest_digests(real)) == {1, 10}


def test_a_round_is_refused_with_the_recipe_named(monkeypatch, tmp_path):
    from flumendata_bench.source import S3Settings

    settings = S3Settings("http://x:1", "bench", "us-east-1", "AKIATESTKEY0001", "secret-value-0001")
    rnd = rounds.load("full-sf1")
    scenario = Scenario.parse("4x4")
    # a round that is not a smoke round needs the proof that the data is the reference (none: refused)
    monkeypatch.setenv("FD_BENCH_DATAGEN", str(tmp_path / "no-reference"))
    monkeypatch.setattr(runner, "manifest_digest", lambda s, scale: "0" * 64)
    with pytest.raises(cluster.RoundRefused, match="not comparable"):
        runner.preflight(rnd, scenario, settings)
    reference = tmp_path / "bench-datagen"
    reference.write_text(f'MANIFEST_SHA256 = {{1: "{"0" * 64}", 10: "{"1" * 64}"}}\n')
    monkeypatch.setenv("FD_BENCH_DATAGEN", str(reference))
    # the container of the test is not a 4x4 container
    monkeypatch.setattr(Scenario, "matches_cgroup", lambda self, root="/sys/fs/cgroup": False)
    with pytest.raises(cluster.RoundRefused, match="just bench-create full-sf1 4x4"):
        runner.preflight(rnd, scenario, settings)
    monkeypatch.setattr(Scenario, "matches_cgroup", lambda self, root="/sys/fs/cgroup": True)
    # Trino as the stack ships it
    monkeypatch.setattr(cluster, "trino_status", lambda host, port, timeout=10: trino_status(32, 1.5, 2 / 3))
    with pytest.raises(cluster.RoundRefused, match="Trino is not at the scenario's budget.*just bench-scenario 4x4"):
        runner.preflight(rnd, scenario, settings)
    # Trino right, the Spark cluster as the stack ships it
    monkeypatch.setattr(cluster, "trino_status", lambda host, port, timeout=10: trino_status(4, 3))
    monkeypatch.setattr(
        cluster, "spark_snapshot", lambda url, sc: (spark_conf(0, "3g", "1280m"), [worker("w", 0, 4608)])
    )
    with pytest.raises(
        cluster.RoundRefused, match="Spark cluster is not at the scenario's budget.*just bench-scenario 4x4"
    ):
        runner.preflight(rnd, scenario, settings)
    # everything right (minExecutors 0, the stack's default, is not a reason to refuse)
    driver_cpus = scenario.spark_layout().driver_cpus
    monkeypatch.setattr(
        cluster, "spark_snapshot", lambda url, sc: (spark_conf(driver_cpus, "1600m"), [worker("w", 3, 2816)])
    )
    found = runner.preflight(rnd, scenario, settings)
    assert found["trino"]["ok"] and found["spark_cluster"]["ok"] and found["manifests"] == {"1": "0" * 64}
    # a round that needs neither server does not look at them
    monkeypatch.setattr(cluster, "trino_status", lambda *a, **k: 1 / 0)
    assert "trino" not in runner.preflight(rounds.load("smoke"), scenario, settings)


def test_the_manifest_must_be_complete(monkeypatch):
    from flumendata_bench.source import S3Settings

    class Stream:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.data

    class Filesystem:
        def __init__(self, data):
            self.data = data

        def open_input_stream(self, key):
            if self.data is None:
                raise FileNotFoundError(key)
            return Stream(self.data)

    settings = S3Settings("http://x:1", "bench", "us-east-1", "AKIATESTKEY0001", "secret-value-0001")
    monkeypatch.setattr(runner, "pyarrow_filesystem", lambda s: Filesystem(b"abc  customer/customer.parquet\n"))
    assert len(runner.manifest_digest(settings, 1)) == 64
    monkeypatch.setattr(runner, "pyarrow_filesystem", lambda s: Filesystem(b"# upload in progress\n"))
    with pytest.raises(cluster.RoundRefused, match="not finished"):
        runner.manifest_digest(settings, 1)
    monkeypatch.setattr(runner, "pyarrow_filesystem", lambda s: Filesystem(None))
    with pytest.raises(cluster.RoundRefused, match="just bench-data 10"):
        runner.manifest_digest(settings, 10)


# ---- cgroup counters --------------------------------------------------------------------------------------------


def test_cgroup_stats(tmp_path):
    (tmp_path / "memory.peak").write_text(str(512 * 2**20) + "\n")
    (tmp_path / "cpu.stat").write_text(
        "usage_usec 2500000\nuser_usec 2000000\nsystem_usec 500000\n"
        "nr_periods 10\nnr_throttled 3\nthrottled_usec 1500000\n"
    )
    stats = runner.cgroup_stats(tmp_path)
    assert stats["memory_peak_mib"] == 512.0 and stats["cpu_usage_s"] == 2.5 and stats["nr_throttled"] == 3
    assert stats["throttled_s"] == 1.5 and stats["cpu_user_s"] == 2.0
    empty = runner.cgroup_stats(tmp_path / "missing")
    assert all(v is None for v in empty.values())


# ---- a whole round on local data -------------------------------------------------------------------------------


TINY = """\
description: two in-container engines on the scale-0.01 files of the tests
smoke: true
scales: [0.01]
engines: [polars, duckdb]
queries: "1,6"
reps: 2
timeout_s: 300
"""


def run_round(tmp_path: Path, data_dir: Path, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    folder = tmp_path / "rounds"
    folder.mkdir(exist_ok=True)
    (folder / "tiny.yaml").write_text(TINY)
    env = {
        **os.environ,
        "FD_BENCH_ROUNDS": str(folder),
        "FD_BENCH_RESULTS": str(tmp_path / "results"),
        "BENCH_S3_ACCESS_KEY": "AKIAFAKEKEY00001",
        "BENCH_S3_SECRET_KEY": "fake-secret-value-00001",
        **(extra_env or {}),
    }
    (tmp_path / "results").mkdir(exist_ok=True)
    return subprocess.run(
        [sys.executable, "-m", "flumendata_bench", "round", "tiny", "--scenario", "2x2", "--data-dir", str(data_dir)],
        cwd=HARNESS,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def test_a_round_writes_results_that_the_loader_reads(tmp_path, data_dir):
    done = run_round(tmp_path, data_dir)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (
        "AKIAFAKEKEY00001" not in done.stdout + done.stderr
        and "fake-secret-value-00001" not in done.stdout + done.stderr
    )
    (round_dir,) = [p for p in (tmp_path / "results").iterdir() if p.is_dir()]
    assert round_dir.name.endswith("-tiny-2x2")
    assert {p.name for p in round_dir.iterdir()} == {"round.json", "results.jsonl", "DONE"}
    context = json.loads((round_dir / "round.json").read_text())
    assert context["state"] == "done" and context["round"]["name"] == "tiny" and context["host"]["logical_cpus"]
    assert context["build"]["harness_version"] and len(context["build"]["package_sha256"]) == 64
    lines = [json.loads(line) for line in (round_dir / "results.jsonl").read_text().splitlines()]
    results = [r for r in lines if r["type"] == "result"]
    engines = [r for r in lines if r["type"] == "engine"]
    assert len(results) == 2 * 2 * 2 and len(engines) == 2  # engines x queries x repetitions; one line per engine
    assert {r["status"] for r in results} <= {"ok", "unvalidated"}
    assert {r["engine"] for r in results} == {"duckdb", "polars"}
    assert {r["run_kind"] for r in results if r["rep"] == 1} == {"cold"}  # --isolate: every query starts cold
    assert all(
        r["round_id"] == round_dir.name and r["cgroup_memory_peak_scope"] == "container_cumulative" for r in results
    )
    assert all("cgroup_before" in e and "cgroup_after" in e and e["exit_code"] == 0 for e in engines)
    # the loader's view of the same files
    rows = load.read_round(round_dir)
    assert len(rows) == 8 and all(tuple(r) == load.NAMES for r in rows)
    assert len({tuple(r[k] for k in load.KEY) for r in rows}) == 8  # the key is unique: MERGE can be idempotent
    assert all(r["round_complete"] is True and r["scale"] == 0.01 and r["query"] in (1, 6) for r in rows)
    # a second load of the same directory reads the same rows
    assert load.read_round(round_dir) == rows


def test_a_cut_round_is_loaded_as_incomplete_and_a_cut_line_is_ignored(tmp_path, data_dir):
    done = run_round(tmp_path, data_dir)
    assert done.returncode == 0, done.stderr
    (round_dir,) = [p for p in (tmp_path / "results").iterdir() if p.is_dir()]
    (round_dir / "DONE").unlink()
    with (round_dir / "results.jsonl").open("a") as handle:
        handle.write('{"type": "result", "engine": "duck')  # the runner was killed in the middle of a line
    rows = load.read_round(round_dir)
    assert len(rows) == 8 and all(r["round_complete"] is False for r in rows)


def test_a_round_that_does_not_exist_or_is_wrong_is_refused_not_run(tmp_path):
    env = {
        **os.environ,
        "FD_BENCH_ROUNDS": str(tmp_path),
        "FD_BENCH_RESULTS": str(tmp_path),
        "BENCH_S3_ACCESS_KEY": "AKIAFAKEKEY00001",
        "BENCH_S3_SECRET_KEY": "fake-secret-value-00001",
    }
    done = subprocess.run(
        [sys.executable, "-m", "flumendata_bench", "round", "absent", "--scenario", "4x4"],
        cwd=HARNESS,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 3 and "round refused" in done.stdout + done.stderr
    # a real round, this container is not a 4x4 container (or is: then Trino is not there): refused, nothing written
    done = subprocess.run(
        [sys.executable, "-m", "flumendata_bench", "round", "full-sf1", "--scenario", "4x4"],
        cwd=HARNESS,
        env={**env, "FD_BENCH_ROUNDS": str(HARNESS / "rounds"), "BENCH_S3_ENDPOINT": "http://127.0.0.1:1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 2 and "round refused" in done.stdout + done.stderr, done.stdout + done.stderr
    assert list(tmp_path.glob("*Z-*")) == []


# ---- the loader's mapping ---------------------------------------------------------------------------------------


def result_line(engine: str, query: int, rep: int, **more) -> dict:
    return {
        "type": "result",
        "round_id": "R1",
        "round_name": "full-sf1",
        "round_started_at": "2026-12-18T10:00:00+00:00",
        "run_id": "R1",
        "engine": engine,
        "scale": 1,
        "scenario": "4x4",
        "cpus": 4,
        "memory_bytes": 4 * GIB,
        "query": query,
        "rep": rep,
        "run_kind": "cold" if rep == 1 else "warm",
        "status": "ok",
        "wall_s": 0.5,
        "cpu_s": 1.0,
        "rows": 4,
        "validation": {"status": "pass"},
        "scenario_applied": True,
        "engine_versions": {"x": "1"},
        "settings": {"threads": 4},
        **more,
    }


def write_round(directory: Path, lines: list[dict], done: bool = True) -> Path:
    directory.mkdir(parents=True)
    (directory / "round.json").write_text(
        json.dumps(
            {
                "round_id": "R1",
                "started_at": "2026-12-18T10:00:00+00:00",
                "round": {"name": "full-sf1"},
                "host": {"cpu_model": "x"},
                "build": {"git_commit": "abc", "image": "sha256:1"},
                "rustfs_mem_limit": "2147483648",
                "scenario_file_sha256": "e" * 64,
                "data_manifest_sha256": {"1": "f" * 64},
                "state": "done",
            }
        )
    )
    (directory / "results.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    if done:
        (directory / "DONE").write_text("{}")
    return directory


def test_the_loader_takes_the_scenario_from_the_checks_for_the_servers(tmp_path):
    engine_line = {
        "type": "engine",
        "round_id": "R1",
        "engine": "trino",
        "scale": 1.0,
        "wall_s": 9.0,
        "exit_code": 0,
        "cgroup_before": {"cpu_usage_s": 1.0, "memory_peak_mib": 10.0},
        "cgroup_after": {"cpu_usage_s": 3.5, "memory_peak_mib": 20.0},
        "cgroup_peak_rose": True,
        "server": {"server_jvm_used_peak_mib": 1234.5, "server_cgroup_peak_mib": None},
        "server_persistent": True,
        "scenario_applied_by_check": True,
        "scenario_still_applied": True,
    }
    lines = [
        result_line("trino", 1, 1, scenario_applied=False),
        result_line("trino", 1, 2),
        result_line("duckdb", 1, 1, scenario_applied=True),
        engine_line,
        {
            **engine_line,
            "engine": "spark_connect",
            "scenario_still_applied": False,
            "server": {"workers_memory_peak_mib": 77.0},
        },
        result_line("spark_connect", 1, 1),
    ]
    rows = {(r["engine"], r["rep"]): r for r in load.read_round(write_round(tmp_path / "R1", lines))}
    # the check decides for a server engine, whatever the client said
    assert rows[("trino", 1)]["scenario_applied"] is True and rows[("trino", 2)]["scenario_applied"] is True
    assert rows[("trino", 1)]["server_jvm_used_peak_mib"] == 1234.5 and rows[("trino", 1)]["engine_cpu_s"] == 2.5
    assert rows[("trino", 1)]["server_cgroup_peak_mib"] is None and "server_memory_peak_mib" not in rows[("trino", 1)]
    assert rows[("trino", 1)]["engine_cgroup_peak_end_mib"] == 20.0 and rows[("trino", 1)]["server_persistent"] is True
    # a server that no longer matched after the engine ran: false
    assert (
        rows[("spark_connect", 1)]["scenario_applied"] is False
        and rows[("spark_connect", 1)]["server_cgroup_peak_mib"] == 77.0
        and rows[("spark_connect", 1)]["server_jvm_used_peak_mib"] is None
    )
    # an in-container engine keeps what its own cgroup said
    assert rows[("duckdb", 1)]["scenario_applied"] is True and rows[("duckdb", 1)]["server_persistent"] is None
    assert rows[("duckdb", 1)]["scenario_file_sha256"] == "e" * 64
    assert rows[("duckdb", 1)]["data_manifest_sha256"] == "f" * 64 and rows[("duckdb", 1)]["git_commit"] == "abc"
    assert rows[("duckdb", 1)]["validation_status"] == "pass" and json.loads(rows[("duckdb", 1)]["settings"]) == {
        "threads": 4
    }


def test_failed_and_invalid_rows_are_rows_like_the_others(tmp_path):
    lines = [
        result_line("trino", 21, 1, status="error", stage="query", error="EXCEEDED_LOCAL_MEMORY_LIMIT", wall_s=None),
        result_line("polars", 5, 1, status="invalid", validation={"status": "fail"}),
        result_line("pandas", 3, 2, status="error", stage="process", error="the child process was killed", rows=None),
    ]
    rows = load.read_round(write_round(tmp_path / "R1", lines))
    assert [r["status"] for r in rows] == ["error", "invalid", "error"]
    assert (
        rows[0]["wall_s"] is None
        and rows[0]["error"] == "EXCEEDED_LOCAL_MEMORY_LIMIT"
        and rows[1]["validation_status"] == "fail"
    )


def test_the_loader_does_not_follow_links_or_block_on_pipes_and_caps_the_sizes(tmp_path, monkeypatch):
    # a symlinked round.json (to a file outside the round) is not read
    outside = tmp_path / "outside.json"
    outside.write_text('{"round_id": "R1"}')
    linked = tmp_path / "R-linked"
    linked.mkdir()
    (linked / "round.json").symlink_to(outside)
    (linked / "results.jsonl").write_text("")
    assert load.round_directories(tmp_path) == []
    with pytest.raises((OSError, ValueError)):
        load.read_round(linked)
    # a FIFO in place of results.jsonl does not hang the loader
    fifo = write_round(tmp_path / "R-fifo", [], done=False)
    (fifo / "results.jsonl").unlink()
    os.mkfifo(fifo / "results.jsonl")
    with pytest.raises(ValueError, match="not a regular file"):
        list(load.iter_regular_lines(fifo, "results.jsonl", 1024))
    with pytest.raises(ValueError, match="not a regular file"):
        load.read_regular_text(fifo, "results.jsonl", 1024)
    # a file over the cap is refused, not read into memory
    big = write_round(tmp_path / "R-big", [result_line("duckdb", 1, 1)])
    monkeypatch.setattr(load, "MAX_RESULTS", 10)
    with pytest.raises((OSError, ValueError)):
        load.read_round(big)


def test_the_content_of_a_round_is_validated_and_bounded(tmp_path, monkeypatch):
    good = [result_line("duckdb", 1, 1)]
    # types: the engine is a string, the build and the preflight are objects, the round id is a string
    for name, lines, change in (
        ("engine", [{**result_line("duckdb", 1, 1), "engine": ["x"]}], None),
        ("engine-record", good + [{"type": "engine", "engine": 3, "scale": 1}], None),
        ("engine-record-object", good + [{"type": "engine", "engine": "duckdb", "scale": 1, "server": "x"}], None),
        ("build", good, ("build", "x")),
        ("preflight", good, ("preflight", [1])),
        ("round_id", good, ("round_id", 7)),
    ):
        directory = write_round(tmp_path / name, lines)
        if change:
            context = json.loads((directory / "round.json").read_text())
            context[change[0]] = change[1]
            (directory / "round.json").write_text(json.dumps(context))
        with pytest.raises(ValueError):
            load.read_round(directory)
    # bounds: a context or an engine record over 64 KiB, and more result lines than the cap
    big = write_round(tmp_path / "big-context", good)
    context = json.loads((big / "round.json").read_text())
    context["round"] = {"name": "x" * (load.MAX_RECORD + 1)}
    (big / "round.json").write_text(json.dumps(context))
    with pytest.raises(ValueError, match="once serialised"):
        load.read_round(big)
    padded = {"type": "engine", "engine": "d", "scale": 1, "pad": "x" * 70000}
    record = write_round(tmp_path / "big-record", good + [padded])
    with pytest.raises(ValueError, match="engine record is larger"):
        load.read_round(record)
    monkeypatch.setattr(load, "MAX_ROWS", 1)
    many = write_round(tmp_path / "many", [result_line("duckdb", q, 1) for q in (1, 2)])
    with pytest.raises(ValueError, match="more than 1 result lines"):
        load.read_round(many)


def test_the_load_command_fails_when_a_round_was_skipped(monkeypatch):
    import io
    import types

    class Frame:
        def count(self):
            return 0

    spark = types.SimpleNamespace(table=lambda _name: Frame(), stop=lambda: None)
    monkeypatch.setattr(load, "_session", lambda: spark)
    args = types.SimpleNamespace(results_dir="/nonexistent", reload=False)
    for names, want in ((["'x'"], 1), ([], 0)):

        def fake(_spark, _root, log=print, skipped=None, names=names, **_kw):
            skipped.extend(names)
            return 0

        monkeypatch.setattr(load, "load_rounds", fake)
        assert load.load_command(args, io.StringIO()) == want


def test_the_host_of_a_round_is_bounded_too(tmp_path):
    directory = write_round(tmp_path / "big-host", [result_line("duckdb", 1, 1)])
    context = json.loads((directory / "round.json").read_text())
    context["host"] = {"cpu": "x" * (load.MAX_RECORD + 1)}
    (directory / "round.json").write_text(json.dumps(context))
    with pytest.raises(ValueError, match="host of round.json is larger"):
        load.read_round(directory)


def test_the_shell_and_python_readers_of_smoke_agree_for_every_shipped_round():
    root = Path(rounds.ROUNDS_DIR).parent.parent
    for name in rounds.available():
        grep = subprocess.run(
            ["grep", "-Eq", r"^smoke:[[:space:]]*true[[:space:]]*$", str(Path(rounds.ROUNDS_DIR) / f"{name}.yaml")],
            check=False,
        )
        assert (grep.returncode == 0) is rounds.load(name).smoke, name
    assert root.exists()


def test_one_round_at_a_time_in_a_results_volume(tmp_path):
    with (
        runner.round_lock(tmp_path),
        pytest.raises(cluster.RoundRefused, match="another round is running"),
        runner.round_lock(tmp_path),
    ):
        pass
    with runner.round_lock(tmp_path):  # released with the first holder
        pass


def test_an_engine_that_dies_leaves_a_row_for_every_repetition_it_did_not_report():
    from datetime import UTC, datetime

    rnd = rounds.load("smoke")  # queries 1,3,6 x 1 repetition
    rows = runner.process_error_rows(
        rnd, Scenario.parse("4x4"), None, "duckdb", 1.0, "R1", datetime.now(UTC), -9, {(1, 1)}
    )
    assert [(r["query"], r["rep"], r["status"], r["stage"]) for r in rows] == [
        (3, 1, "error", "process"),
        (6, 1, "error", "process"),
    ]
    assert "-9" in rows[0]["error"] and all(r["engine"] == "duckdb" and r["scale"] == 1.0 for r in rows)


def test_process_ids_are_cut_from_the_settings_and_a_query_child_asks_to_be_killed_first():
    from flumendata_bench import util

    value = {"a": "/scratch/fd-bench-spark_local-1234/x", "b": ["fd-bench-polars-9", 3]}
    assert util.without_process_ids(value) == {"a": "/scratch/fd-bench-spark_local/x", "b": ["fd-bench-polars", 3]}
    code = (
        "from flumendata_bench import cli\n"
        "cli.prefer_to_be_killed()\n"
        "print(open('/proc/self/oom_score_adj').read().strip())\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=HARNESS, capture_output=True, text=True, check=False)
    assert done.stdout.strip() == "1000", done.stdout + done.stderr


def test_round_directories_are_listed_oldest_first(tmp_path):
    for name in ("20261218T100000Z-a", "20261217T100000Z-b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "round.json").write_text("{}")
    (tmp_path / "not-a-round").mkdir()
    assert [p.name for p in load.round_directories(tmp_path)] == ["20261217T100000Z-b", "20261218T100000Z-a"]
    assert load.round_directories(tmp_path / "missing") == []


# ---- Spark local's gateway and late errors ---------------------------------------------------------------------


def test_a_late_destructor_error_is_scrubbed_by_the_unraisable_hook():
    code = (
        "from flumendata_bench import cli, redact\n"
        "redact.register('SECRETSECRET1')\n"
        "class A:\n"
        "    def __del__(self):\n"
        "        raise ValueError('SECRETSECRET1')\n"
        "keep = A()\n"
        "cli._install_scrubbing_excepthooks()\n"
        "with cli._scrubbed_stderr():\n"
        "    pass\n"
        "# `keep` dies at interpreter exit: after the `with`, with the real stderr back on fd 2\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=HARNESS, capture_output=True, text=True, timeout=60, check=False
    )
    assert "SECRETSECRET1" not in done.stderr + done.stdout
    assert "***" in done.stderr, done.stderr


def test_a_query_whose_child_is_killed_leaves_one_error_row_per_repetition(data_dir):
    """The time limit of a query child (and a kernel OOM kill, the same path) is a result: a row for EVERY repetition
    that has none, the later ones saying that they did not run."""
    done = subprocess.run(
        [sys.executable, "-m", "flumendata_bench", "run", "--engine", "duckdb", "--scale", "0.01", "--queries", "1",
         "--reps", "3", "--scenario", "2x2", "--data-dir", str(data_dir), "--isolate", "--timeout", "0.05"],
        cwd=HARNESS, capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    lines = [json.loads(x) for x in done.stdout.splitlines() if x.startswith('{"')]
    assert [(r["rep"], r["status"], r["stage"]) for r in lines] == [(1, "error", "process"), (2, "error", "process"),
                                                                     (3, "error", "process")]
    assert "timeout" in lines[0]["error"] and all("not run" in r["error"] for r in lines[1:])
    assert [r["run_kind"] for r in lines] == ["cold", "warm", "warm"]


@pytest.mark.slow
def test_a_spark_local_child_exits_without_waiting_for_the_reader(data_dir):
    started = time.perf_counter()
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "flumendata_bench",
            "run",
            "--engine",
            "spark_local",
            "--scale",
            "0.01",
            "--queries",
            "6",
            "--scenario",
            "2x2",
            "--data-dir",
            str(data_dir),
            "--isolate",
            "--timeout",
            "300",
        ],
        cwd=HARNESS,
        # what the environment of a runner holds: the address of the cluster, and the mark that a Connect session of
        # the parent process leaves (Spark local mode must start anyway)
        env={**os.environ, "SPARK_REMOTE": "sc://nowhere:15002", "SPARK_CONNECT_MODE_ENABLED": "1"},
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    elapsed = time.perf_counter() - started
    assert done.returncode == 0, done.stdout + done.stderr
    # one child process: JVM start, the query, and an exit that does not wait out the 5 s join of the stderr reader
    # (two processes run here, the isolating parent and its child, each of which used to wait it out)
    assert elapsed < 60
    lines = [json.loads(x) for x in done.stdout.splitlines() if x.startswith('{"')]
    assert lines and lines[0]["status"] in ("ok", "unvalidated")


# ---- the untimed warm-up of the servers --------------------------------------------------------------------------


class _FakeServerEngine:
    """What `warm_up` needs of an engine class; `events` is shared to see the order of the calls."""

    events: list = []
    fail_with: Exception | None = None

    def __init__(self, scenario, source):
        self.source = source
        self.events.append(("init", source.metastore_database))

    def setup(self):
        self.events.append("setup")

    def load(self):
        self.events.append("load")

    def execute_sql(self, sql):
        self.events.append(("sql", sql))
        if self.fail_with is not None:
            raise self.fail_with

    def teardown(self):
        self.events.append("teardown")


def _fake_s3(monkeypatch):
    from flumendata_bench import redact
    from flumendata_bench.source import S3Settings

    fake = S3Settings("http://x:1", "bench", "us-east-1", "AKIATESTKEY0001", "secret-value-0001")
    monkeypatch.setattr(S3Settings, "from_env", classmethod(lambda cls: fake))
    monkeypatch.setattr(redact, "_SECRETS", set())
    redact.register("AKIATESTKEY0001", "secret-value-0001")


def test_the_warm_up_is_one_untimed_statement_and_a_failure_is_a_record(monkeypatch):
    _fake_s3(monkeypatch)
    scenario = Scenario.parse("4x4")
    events: list = []
    engine = type("Engine", (_FakeServerEngine,), {"events": events, "fail_with": None})
    record = runner.warm_up(engine, scenario, 1.0)
    assert record["status"] == "ok" and record["error"] is None and record["wall_s"] >= 0
    assert record["statement"] == runner.WARM_UP_STATEMENT == "SELECT count(*) FROM nation"
    # the client path of the engine (setup, load, the statement, teardown), the statement once
    assert events == [
        ("init", "bench_tpch_sf1"),
        "setup",
        "load",
        ("sql", runner.WARM_UP_STATEMENT),
        "teardown",
    ]
    # a failing statement is recorded with a scrubbed error and its time; nothing is raised
    error = RuntimeError("boom AKIATESTKEY0001 secret-value-0001")
    failing = type("Engine", (_FakeServerEngine,), {"events": [], "fail_with": error})
    record = runner.warm_up(failing, scenario, 1.0)
    assert record["status"] == "error" and "boom" in record["error"] and record["wall_s"] is not None
    assert "AKIATESTKEY0001" not in record["error"] and "secret-value-0001" not in record["error"]
    assert failing.events[-1] == "teardown"


class _FakeChild:
    def __init__(self, order, lines):
        order.append("child")
        self.stdout = iter(lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def wait(self):
        return 0


def _run_one_engine(monkeypatch, engine, order, warm_record):
    import io

    result = json.dumps(
        {"type": "result", "query": 1, "rep": 1, "status": "ok", "wall_s": 1.0, "engine": engine}
    )
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: _FakeChild(order, [result + "\n"]))

    def fake_warm_up(cls, scenario, scale):
        order.append(("warm-up", cls.name))
        return warm_record

    monkeypatch.setattr(runner, "warm_up", fake_warm_up)
    monkeypatch.setattr(
        cluster, "spark_snapshot", lambda url, sc: (spark_conf(1, "1600m"), [worker("w", 3, 2816)])
    )
    rnd = rounds.load("smoke")
    lines, out = io.StringIO(), io.StringIO()
    runner._run_engine(
        rnd, Scenario.parse("4x4"), engine, 1.0, "R1", runner.datetime.now(runner.UTC), {"preflight": {}}, lines, out
    )
    return [json.loads(x) for x in lines.getvalue().splitlines()], out.getvalue()


def test_a_server_engine_is_warmed_up_once_before_its_first_query_and_a_runner_engine_is_not(monkeypatch):
    warm = {"statement": runner.WARM_UP_STATEMENT, "wall_s": 1.234, "status": "ok", "error": None}
    order: list = []
    written, shown = _run_one_engine(monkeypatch, "spark_connect", order, warm)
    assert order == [("warm-up", "spark_connect"), "child"]  # once, before the engine's queries
    results = [r for r in written if r["type"] == "result"]
    (record,) = [r for r in written if r["type"] == "engine"]
    assert len(results) == 1 and results[0]["rep"] == 1  # the warm-up is not a result row or a repetition
    assert record["warm_up"] == warm and record["warm_up"]["wall_s"] == 1.234  # its time is recorded
    assert "warm-up" in shown
    # an engine of the runner has a new process by definition: no warm-up, and the record says so
    order = []
    written, _ = _run_one_engine(monkeypatch, "duckdb", order, warm)
    assert order == ["child"]
    (record,) = [r for r in written if r["type"] == "engine"]
    assert record["warm_up"] is None


def test_a_failed_warm_up_is_recorded_and_the_queries_still_run(monkeypatch):
    failed = {"statement": runner.WARM_UP_STATEMENT, "wall_s": 0.2, "status": "error", "error": "RuntimeError: down"}
    order: list = []
    written, _ = _run_one_engine(monkeypatch, "spark_connect", order, failed)
    assert order == [("warm-up", "spark_connect"), "child"]
    assert [r["status"] for r in written if r["type"] == "result"] == ["ok"]
    (record,) = [r for r in written if r["type"] == "engine"]
    assert record["warm_up"]["status"] == "error" and "down" in record["warm_up"]["error"]
