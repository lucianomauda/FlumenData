"""The round driver: `python -m flumendata_bench round <name> --scenario 4x4`.

It is what the runner containers run (compose/bench.yaml). In order:

 1. take the lock of the results volume (one round at a time, whichever runner or recipe started it), read the round
    file (`rounds.py`) and REFUSE the round, with a message that names the fix, when
    * another round holds the lock,
    * this container does not have the scenario's CPU and memory limit (its own cgroup),
    * the data of a scale of the round is not in RustFS (`just bench-data`), or its manifest is not the committed
      reference of the generator (a round that is not a smoke round),
    * Trino or the Spark cluster is not at the scenario's budget (`cluster.py`: `just bench-scenario`);
 2. wipe the scratch volume, create `<results>/<round id>/`;
 3. run every engine at every scale in a child process (`run --isolate --timeout`: every query in a process of its
    own, so "cold" is the first run in a new process and a killed query is a result; for the two SERVERS (Spark
    Connect, Trino) it is the first run of the query in a new client session, on a server that has already run SQL:
    one untimed warm-up statement runs right before the engine's turn and is recorded in its engine record), and
    write its JSON lines to `results.jsonl` AS THEY ARRIVE, with `round.json` (what ran, where, with what) next to
    it. When the engine-level process itself ends abnormally, every query and repetition it had not reported
    becomes an error row;
 4. around every engine, record what only this process can see: the container's `memory.peak` and `cpu.stat` before and
    after (the cgroup cannot be reset from inside, so the engine's own peak is the figure when it rose), and for the
    servers the Trino JVM memory samples and the Spark workers' cgroup after the run;
 5. write `DONE` (the summary) and exit: 0 when the round ran to the end, 1 when an answer was INVALID or an engine had
    no good result at all, 2 when the round was refused, 3 when the round file is wrong.

The runner holds the read-only benchmark key and writes only to its named volumes (results and
scratch). A loader (`load.py`) puts the rows into the Delta table `bench.results` through Spark Connect;
nothing here touches a table.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from flumendata_bench import __version__, catalogue, cluster, redact, rounds
from flumendata_bench.provenance import provenance
from flumendata_bench.scenario import SCENARIOS_DIR, Scenario
from flumendata_bench.source import S3Settings, scale_label
from flumendata_bench.util import pyarrow_filesystem

GOOD = ("ok", "unvalidated")
MIB = 2**20


# ---- what only the container knows -------------------------------------------------------------------------------


def cgroup_stats(root: str | Path = "/sys/fs/cgroup") -> dict[str, float | None]:
    """memory.peak (MiB) and the CPU counters of this container's cgroup, None where they cannot be read."""
    base = Path(root)
    stats: dict[str, float | None] = {
        "memory_peak_mib": None,
        "cpu_usage_s": None,
        "cpu_user_s": None,
        "cpu_system_s": None,
        "throttled_s": None,
        "nr_throttled": None,
    }
    with contextlib.suppress(OSError, ValueError):
        stats["memory_peak_mib"] = round(int((base / "memory.peak").read_text()) / MIB, 1)
    with contextlib.suppress(OSError, ValueError):
        for line in (base / "cpu.stat").read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "usage_usec":
                stats["cpu_usage_s"] = round(int(value) / 1e6, 3)
            elif key == "user_usec":
                stats["cpu_user_s"] = round(int(value) / 1e6, 3)
            elif key == "system_usec":
                stats["cpu_system_s"] = round(int(value) / 1e6, 3)
            elif key == "throttled_usec":
                stats["throttled_s"] = round(int(value) / 1e6, 3)
            elif key == "nr_throttled":
                stats["nr_throttled"] = int(value)
    return stats


def host_info() -> dict[str, Any]:
    """The machine the round ran on (what the container can see: the CPU model, the logical CPUs and the memory of the
    host or of the WSL virtual machine)."""
    model = None
    with contextlib.suppress(OSError):
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model = line.partition(":")[2].strip()
                break
    memory_kib = None
    with contextlib.suppress(OSError, ValueError):
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                memory_kib = int(line.split()[1])
                break
    release = platform.release()
    return {
        "cpu_model": model,
        "logical_cpus": os.cpu_count(),
        "memory_total_mib": None if memory_kib is None else memory_kib // 1024,
        "kernel": release,
        "arch": platform.machine(),
        "wsl": "microsoft" in release.lower() or "wsl" in release.lower(),
    }


def build_info() -> dict[str, Any]:
    """Which code and image ran. The recipe that creates the container passes the commit (full SHA), whether the
    repository was dirty, the image and the digest of the harness package AS THEY WERE WHEN THE CONTAINER WAS CREATED
    (on the DAG path that is `just bench-create`, possibly long before the round); `./bench` is mounted live, so the
    round driver also records the digest it computes itself, and a row whose code differs from the creation digest is
    flagged (`package_matches_creation`). `unknown` when the container was not created by a recipe."""
    created = os.environ.get("BENCH_PACKAGE_SHA256", "unknown")
    now = provenance()["package_sha256"]
    return {
        "git_commit": os.environ.get("BENCH_GIT_COMMIT", "unknown"),
        "git_dirty": os.environ.get("BENCH_GIT_DIRTY", "unknown"),
        "git_state_at": "container creation",
        "image": os.environ.get("BENCH_IMAGE", "unknown"),
        "image_revision": os.environ.get("BENCH_IMAGE_REVISION", "unknown"),
        "harness_version": __version__,
        **provenance(),
        "package_sha256_at_creation": created,
        "round_driver_package_sha256": now,
        "package_matches_creation": None if created == "unknown" else created == now,
    }


def wipe(directory: Path) -> None:
    """Remove what is inside `directory` (the scratch volume), never the directory itself (it is a mount point)."""
    for child in directory.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                child.unlink()


# ---- the checks that refuse a round ------------------------------------------------------------------------------


def manifest_digest(settings: S3Settings, scale: float) -> str:
    """sha256 of `s3://bench/tpch/sf<N>/manifest.sha256`, read with the read-only key. A missing or half-written
    manifest means the data is not there (`bench-datagen` writes a marker line while it uploads)."""
    filesystem = pyarrow_filesystem(settings)
    key = f"{settings.bucket}/tpch/sf{scale_label(scale)}/manifest.sha256"
    try:
        with filesystem.open_input_stream(key) as stream:
            data = stream.read()
    except Exception as exc:
        raise cluster.RoundRefused(
            f"scale factor {scale_label(scale)}: the manifest s3://{key} cannot be read "
            f"({redact.describe_error(exc)}); "
            f"run `just bench-data {scale_label(scale)}` first"
        ) from exc
    if data.lstrip().startswith(b"#") or not data.strip():
        raise cluster.RoundRefused(
            f"scale factor {scale_label(scale)}: the upload of the data is not finished (marker in the manifest); "
            f"run `just bench-data {scale_label(scale)}` again"
        )
    return hashlib.sha256(data).hexdigest()


DATAGEN_SCRIPT = "/usr/local/bin/bench-datagen"


def scenario_file_digest(name: str) -> str | None:
    """The sha256 of `bench/scenarios/<name>.env`, the one place of the scenario's numbers (None when it has none: the
    unit tests use scenarios without a file)."""
    try:
        return hashlib.sha256((SCENARIOS_DIR / f"{name}.env").read_bytes()).hexdigest()
    except OSError:
        return None


def committed_manifest_digests(path: str | Path | None = None) -> dict[int, str]:
    """The reference manifest digests of the data generator (`MANIFEST_SHA256` of images/bench/datagen.py, which the
    image installs at `DATAGEN_SCRIPT`), read from the source with `ast`, never executed. Empty when the file cannot be
    read (a unit test, a host run): the comparison then says "unknown", not "equal"."""
    import ast

    try:
        tree = ast.parse(Path(path or os.environ.get("FD_BENCH_DATAGEN", DATAGEN_SCRIPT)).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}
    for node in tree.body:
        named = isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "MANIFEST_SHA256" for t in node.targets
        )
        if named:
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                return {}
            if isinstance(value, dict) and all(isinstance(k, int) and isinstance(v, str) for k, v in value.items()):
                return dict(value)
    return {}


def preflight(rnd: rounds.Round, scenario: Scenario, settings: S3Settings) -> dict[str, Any]:
    """Run the checks; raises `RoundRefused`. Returns what they found (written to round.json)."""
    found: dict[str, Any] = {"manifests": {}, "data_reference_match": {}}
    if scenario.matches_cgroup() is not True:
        raise cluster.RoundRefused(
            f"this container does not have the budget of scenario {scenario.name} ({scenario.cpus} CPUs, "
            f"{scenario.memory_gib} GiB; read from its own cgroup): the runner of scenario {scenario.name} is "
            f"created by `just bench-create {rnd.name} {scenario.name}`"
        )
    reference = committed_manifest_digests()
    for scale in rnd.scales:
        label = scale_label(scale)
        digest = manifest_digest(settings, scale)
        found["manifests"][label] = digest
        # The data must be THE data the answers were validated against: the manifest in RustFS equals the committed
        # reference of the generator. None = there is no reference for this scale (or none could be read).
        expected = reference.get(int(scale)) if float(scale).is_integer() else None
        found["data_reference_match"][label] = None if expected is None else digest == expected
        if found["data_reference_match"][label] is not True and not rnd.smoke:
            # Fail closed: a round that is not a smoke round needs the proof, not the absence of a mismatch.
            raise cluster.RoundRefused(
                f"scale factor {label}: the manifest in RustFS ({digest[:12]}) is "
                + (
                    f"not the committed reference ({expected[:12]})"
                    if expected
                    else "not comparable: no committed reference could be read"
                )
                + ": the data is not shown to be the data the benchmark was validated against; "
                f"run `just bench-data {label}` again"
            )
    recipe = f"`just bench-scenario {scenario.name}` applies the scenario to the Spark cluster and Trino"
    if rnd.needs_trino:
        host, port = os.environ.get("TRINO_HOST", "trino"), int(os.environ.get("TRINO_PORT", "8080"))
        try:
            status = cluster.trino_status(host, port)
        except Exception as exc:
            raise cluster.RoundRefused(
                f"Trino does not answer at {host}:{port} ({redact.describe_error(exc)}); start it with `just up sql`"
            ) from exc
        check = cluster.check_trino(scenario, status)
        found["trino"] = check.as_dict()
        if not check.ok:
            raise cluster.RoundRefused(
                "Trino is not at the scenario's budget: " + "; ".join(check.problems) + f". {recipe}"
            )
    if rnd.needs_spark_cluster:
        url = os.environ.get("SPARK_REMOTE", "sc://spark-connect:15002")
        try:
            conf, probes = cluster.spark_snapshot(url, scenario)
        except Exception as exc:
            raise cluster.RoundRefused(
                f"the Spark cluster cannot be read through {url} ({redact.describe_error(exc)}); "
                "start it with `just up`"
            ) from exc
        check = cluster.check_spark(scenario, conf, probes)
        found["spark_cluster"] = check.as_dict()
        if not check.ok:
            raise cluster.RoundRefused(
                "the Spark cluster is not at the scenario's budget: " + "; ".join(check.problems) + f". {recipe}"
            )
    return found


# ---- the round ---------------------------------------------------------------------------------------------------


def _write(handle: TextIO, record: dict[str, Any]) -> None:
    handle.write(redact.scrub(json.dumps(record, default=str, sort_keys=True)) + "\n")
    handle.flush()


def _progress(out: TextIO, text: str) -> None:
    out.write(redact.scrub(text) + "\n")
    out.flush()


def _atomic_json(path: Path, value: Any) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(redact.scrub(json.dumps(value, default=str, sort_keys=True, indent=1)) + "\n")
    temporary.replace(path)


@contextlib.contextmanager
def round_lock(results_root: Path) -> Iterator[None]:
    """One round at a time in a results volume: an exclusive `flock` on `<results>/.round.lock`. Both runners share
    the volume, so a DAG round started during `just bench` (or two `just bench`) is refused instead of wiping each
    other's spill files and halving both budgets. The lock goes with the process: a killed round never leaves it."""
    results_root.mkdir(parents=True, exist_ok=True)
    handle = (results_root / ".round.lock").open("a")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise cluster.RoundRefused(
                "another round is running (it holds the lock of the results volume): wait for it to end"
            ) from exc
        yield
    finally:
        handle.close()


def run_round(args: Any, out: TextIO) -> int:
    results_root = Path(os.environ.get("FD_BENCH_RESULTS", "/results"))
    try:
        with round_lock(results_root):
            return _run_round(args, out)
    except cluster.RoundRefused as exc:  # only the lock: _run_round reports its own refusals
        _progress(out, f"round refused: {exc}")
        return 2


def _run_round(args: Any, out: TextIO) -> int:
    scenario = Scenario.parse(args.scenario)
    try:
        rnd = rounds.load(args.round)
    except rounds.RoundError as exc:
        _progress(out, f"round refused: {exc}")
        return 3
    # Tests only: --data-dir reads local files instead of RustFS (no key, and no preflight: there is no cluster either).
    local = bool(getattr(args, "data_dir", None))
    if local:
        args.skip_preflight = True
    settings = None if local else S3Settings.from_env()
    started = datetime.now(UTC)
    round_id = args.round_id or f"{started:%Y%m%dT%H%M%SZ}-{rnd.name}-{scenario.name}"
    _progress(out, f"round {round_id}: {rnd.description or rnd.name} (scenario {scenario.name})")

    try:
        found = {"skipped": True} if args.skip_preflight else preflight(rnd, scenario, settings)
    except cluster.RoundRefused as exc:
        _progress(out, f"round refused: {exc}")
        return 2
    manifests = found.get("manifests", {})
    _progress(
        out,
        f"round {round_id}: preflight " + ("skipped (--skip-preflight, tests only)" if args.skip_preflight else "ok"),
    )

    results_root = Path(os.environ.get("FD_BENCH_RESULTS", "/results"))
    scratch = os.environ.get("FD_BENCH_SCRATCH")
    if scratch and Path(scratch).is_dir():
        wipe(Path(scratch))
    directory = results_root / round_id
    directory.mkdir(parents=True, exist_ok=False)
    # The loader task of Airflow (another uid) reads the volume: a volume that was created by an older image has a
    # private root directory, and the files of a round carry no secret (everything written is scrubbed).
    with contextlib.suppress(OSError):
        results_root.chmod(0o755)
        directory.chmod(0o755)
    context = {
        "round": rnd.as_dict(),
        "round_file_sha256": hashlib.sha256((rounds.ROUNDS_DIR / f"{rnd.name}.yaml").read_bytes()).hexdigest(),
        "scenario_file_sha256": scenario_file_digest(scenario.name),
        "round_id": round_id,
        "started_at": started.isoformat(),
        "scenario": scenario.describe(),
        "host": host_info(),
        "build": build_info(),
        "rustfs_mem_limit": os.environ.get("BENCH_RUSTFS_MEM_LIMIT", "unknown"),
        "data_manifest_sha256": manifests,
        "preflight": found,
        "state": "running",
    }
    _atomic_json(directory / "round.json", context)

    totals: dict[str, dict[str, int]] = {}
    failed_engines: list[str] = []
    invalid = 0
    with (directory / "results.jsonl").open("a", encoding="utf-8") as lines:
        for scale in rnd.scales:
            for engine in rnd.engines_at(scale):
                counts = _run_engine(
                    rnd, scenario, engine, scale, round_id, started, context, lines, out, args.data_dir
                )
                totals[f"{engine}@sf{scale_label(scale)}"] = counts
                invalid += counts.get("invalid", 0)
                if counts.get("ok", 0) + counts.get("unvalidated", 0) == 0:
                    failed_engines.append(f"{engine}@sf{scale_label(scale)}")
    finished = datetime.now(UTC)
    done = {
        "round_id": round_id,
        "finished_at": finished.isoformat(),
        "wall_s": round((finished - started).total_seconds(), 1),
        "totals": totals,
        "invalid_rows": invalid,
        "engines_without_a_good_result": failed_engines,
    }
    _atomic_json(directory / "DONE", done)
    context["state"] = "done"
    _atomic_json(directory / "round.json", context)
    _summary(out, round_id, done)
    if scratch and Path(scratch).is_dir():
        wipe(Path(scratch))
    _hold(out)
    return 1 if invalid or failed_engines else 0


def _hold(out: TextIO) -> None:
    """BENCH_HOLD_SECONDS keeps the container up after the round: the cut-off tests of the benchmark DAG need a round
    that lasts long enough to be interrupted (scripts/ci/airflow-cutoff.sh). Never set in a real round."""
    with contextlib.suppress(ValueError):
        hold = float(os.environ.get("BENCH_HOLD_SECONDS", "0"))
        if hold > 0:
            _progress(out, f"holding the container for {hold:g} s (BENCH_HOLD_SECONDS, for tests)")
            time.sleep(hold)


def _summary(out: TextIO, round_id: str, done: dict[str, Any]) -> None:
    _progress(out, f"round {round_id}: finished in {done['wall_s']} s")
    for key, counts in done["totals"].items():
        _progress(out, f"  {key:24s} " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if done["invalid_rows"]:
        _progress(out, f"  {done['invalid_rows']} row(s) with an INVALID answer")
    if done["engines_without_a_good_result"]:
        _progress(out, "  no good result at all: " + ", ".join(done["engines_without_a_good_result"]))


def process_error_rows(
    rnd: rounds.Round,
    scenario: Scenario,
    cls: Any,
    engine: str,
    scale: float,
    round_id: str,
    started: datetime,
    code: int | None,
    reported: set[tuple[int, int]],
) -> list[dict[str, Any]]:
    """One error row for every (query, repetition) of the round that the engine process did not report."""
    note = f"the engine process ended with exit code {code} before it reported this repetition (-9: killed)"
    rows = []
    for query in catalogue.parse_query_list(rnd.queries):
        for rep in range(1, rnd.reps + 1):
            if (query, rep) in reported:
                continue
            rows.append(
                {
                    "type": "result",
                    "run_id": round_id,
                    "round_id": round_id,
                    "round_name": rnd.name,
                    "round_started_at": started.isoformat(),
                    "harness_version": __version__,
                    **provenance(),
                    "engine": engine,
                    "scale": float(scale),
                    "scenario": scenario.name,
                    "cpus": scenario.cpus,
                    "memory_bytes": scenario.memory_bytes,
                    "engine_memory_bytes": scenario.engine_memory_bytes,
                    "data_access": getattr(cls, "data_access", None),
                    "money_type": getattr(cls, "money_type", None),
                    "query": query,
                    "rep": rep,
                    "run_kind": "cold" if rep == 1 else "warm",
                    "status": "error",
                    "stage": "process",
                    "scenario_applied": None,
                    "error": note,
                }
            )
    return rows


WARM_UP_STATEMENT = "SELECT count(*) FROM nation"


def warm_up(cls: Any, scenario: Scenario, scale: float) -> dict[str, Any]:
    """One untimed statement through the client path of a SERVER engine (Spark Connect, Trino), right before its turn.

    The first SQL on a server that was just restarted (`just bench-scenario`) pays for the JIT, the first reads of the
    Delta log and of S3, the metastore and code generation, and on Spark it starts the executor. That cost always fell
    on Q1 of the first round after the restart and not on a later round, so Q1 cold was not repeatable. The statement
    is the same for both servers (each one's table naming is its own session's database). It is never a result row and
    never a repetition: only this record (statement, wall time, ok or a scrubbed error) is kept. A failure is recorded
    and the turn goes on, the queries' own failures are recorded as usual."""
    record: dict[str, Any] = {"statement": WARM_UP_STATEMENT, "wall_s": None, "status": "ok", "error": None}
    engine = None
    try:
        from flumendata_bench.source import DataSource

        engine = cls(scenario, DataSource.rustfs(scale, S3Settings.from_env()))
        engine.setup()
        engine.load()
        t0 = time.perf_counter()
        try:
            engine.execute_sql(WARM_UP_STATEMENT)
        finally:
            record["wall_s"] = round(time.perf_counter() - t0, 3)
    except Exception as exc:
        record["status"] = "error"
        record["error"] = redact.scrub(redact.describe_error(exc))
    finally:
        if engine is not None:
            with contextlib.suppress(Exception):
                engine.teardown()
    return record


def _run_engine(
    rnd: rounds.Round,
    scenario: Scenario,
    engine: str,
    scale: float,
    round_id: str,
    started: datetime,
    context: dict[str, Any],
    lines: TextIO,
    out: TextIO,
    data_dir: str | None = None,
) -> dict[str, int]:
    cls = None
    with contextlib.suppress(Exception):
        from flumendata_bench.engines import engine_class

        cls = engine_class(engine)
    server = bool(cls and cls.needs_stack)
    command = [
        sys.executable,
        "-m",
        "flumendata_bench",
        "run",
        "--engine",
        engine,
        "--scale",
        str(scale_label(scale)),
        "--queries",
        rnd.queries,
        "--reps",
        str(rnd.reps),
        "--scenario",
        scenario.name,
        "--isolate",
        "--timeout",
        str(rnd.timeout_s),
        "--run-id",
        round_id,
    ]
    if data_dir:
        command += ["--data-dir", data_dir]
    _progress(
        out,
        f"engine {engine} at SF{scale_label(scale)}: "
        f"{len(catalogue.parse_query_list(rnd.queries))} queries x {rnd.reps}",
    )
    warm_record: dict[str, Any] | None = None
    if server and cls is not None:
        warm_record = warm_up(cls, scenario, scale)
        _progress(
            out, f"  warm-up (untimed): {warm_record['status']}, {warm_record['wall_s']} s ({warm_record['statement']})"
        )
    before = cgroup_stats()
    t0 = time.perf_counter()
    sampler = None
    if engine == "trino":
        sampler = cluster.TrinoSampler(os.environ.get("TRINO_HOST", "trino"), int(os.environ.get("TRINO_PORT", "8080")))
        sampler.__enter__()
    counts: dict[str, int] = {}
    reported: set[tuple[int, int]] = set()
    code: int | None = None
    try:
        # A Spark Connect session of this process (the checks of the cluster) sets SPARK_CONNECT_MODE_ENABLED: the
        # children must not inherit it, or Spark local mode refuses to start.
        env = {k: v for k, v in os.environ.items() if k != "SPARK_CONNECT_MODE_ENABLED"}
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=env) as child:
            assert child.stdout is not None
            for line in child.stdout:
                if not line.startswith('{"'):
                    continue
                try:
                    record = json.loads(redact.scrub(line))
                except json.JSONDecodeError:
                    continue
                if record.get("type") != "result":
                    continue
                record.update(round_id=round_id, round_name=rnd.name, round_started_at=started.isoformat())
                _write(lines, record)
                status = str(record.get("status"))
                counts[status] = counts.get(status, 0) + 1
                with contextlib.suppress(TypeError, ValueError):
                    reported.add((int(record["query"]), int(record["rep"])))
                if record.get("rep") == 1:
                    wall = record.get("wall_s")
                    _progress(
                        out, f"  q{int(record['query']):02d} {status:11s} cold {wall if wall is not None else '-'} s"
                    )
            code = child.wait()
    finally:
        if sampler is not None:
            sampler.__exit__(None, None, None)
    wall = round(time.perf_counter() - t0, 2)
    after = cgroup_stats()
    if code not in (0, 1):
        # The engine-level process itself was killed (the kernel's OOM killer chose it, or it crashed): every query and
        # repetition it did not report is a row, so nothing disappears from the table.
        for row in process_error_rows(rnd, scenario, cls, engine, scale, round_id, started, code, reported):
            _write(lines, row)
            counts["error"] = counts.get("error", 0) + 1

    # What the servers say after the engine ran: still the scenario's budget, and how much memory they used.
    server_record: dict[str, Any] = {}
    still: bool | None = None
    try:
        if engine == "trino":
            server_record = sampler.result() if sampler else {}
            check = cluster.check_trino(
                scenario,
                cluster.trino_status(os.environ.get("TRINO_HOST", "trino"), int(os.environ.get("TRINO_PORT", "8080"))),
            )
            still = check.ok
        elif engine == "spark_connect":
            conf, probes = cluster.spark_snapshot(os.environ.get("SPARK_REMOTE", "sc://spark-connect:15002"), scenario)
            check = cluster.check_spark(scenario, conf, probes)
            still = check.ok
            workers = check.details["workers"]
            server_record = {
                "workers": workers,
                "workers_memory_peak_mib": round(sum(w["memory_peak_bytes"] or 0 for w in workers) / MIB, 1),
                "note": "memory.peak of the worker containers is cumulative since the worker started (the cgroup "
                "cannot be reset); the driver container is not readable from a client",
            }
    except Exception as exc:
        server_record["error"] = redact.describe_error(exc)
    _write(
        lines,
        {
            "type": "engine",
            "round_id": round_id,
            "engine": engine,
            "scale": float(scale),
            "wall_s": wall,
            "exit_code": code,
            "cgroup_before": before,
            "cgroup_after": after,
            "cgroup_peak_rose": (
                None
                if before["memory_peak_mib"] is None or after["memory_peak_mib"] is None
                else after["memory_peak_mib"] > before["memory_peak_mib"] + 0.5
            ),
            "server": server_record,
            "warm_up": warm_record,
            "server_persistent": server,
            "scenario_still_applied": still if server else None,
            "scenario_applied_by_check": True if server and not context["preflight"].get("skipped") else None,
        },
    )
    _progress(
        out,
        f"engine {engine} at SF{scale_label(scale)}: done in {wall} s, "
        + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())),
    )
    return counts
