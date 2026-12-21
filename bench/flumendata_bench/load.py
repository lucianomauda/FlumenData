"""The loader: result rows of the results volume -> the Delta table `bench.results`, through Spark Connect.

The runner writes `<results>/<round id>/{round.json, results.jsonl, DONE}` and never touches a table with its own
code (it has no write key; a process in it could still reach Spark Connect, see H11 of the compatibility page;
decision D5). This module is the second step. It runs

* as the third task of the benchmark DAG (pool `fd_writer`: one writer at a time, Airflow mounts the volume
  read-only), and
* in `just bench` (the one-shot service `bench-load`, same code).

`MERGE INTO` on (round_id, engine, scale, query, rep) makes it idempotent: loading a round twice changes nothing but
the rows that changed. A load reads only the rounds that are new, or that the table does not hold complete yet (a
round that was still running when it was first loaded is completed by the next load); `--reload` reads every round
of the volume. Failed and invalid rows are rows like the others: nothing is dropped. A round that was cut off (no
`DONE` file) is loaded with `round_complete = false`.

One row is one (engine, query, repetition) of one round. Nested facts (the versions, the settings, the validation
verdict, the host, the round context, the engine-level measurements) are JSON text columns; the numbers an analysis
needs are typed columns. Cold and warm are NOT mixed here: `run_kind` says which run a row is (4.4 reports them
side by side).

`scenario_applied` is the result of the checks (Trino and the Spark cluster against the scenario, before and after
the engine; the container's own cgroup for the in-container engines): only rows with `true` are results of the
scenario.

The loader runs inside the Airflow container (which holds Airflow's own secrets) and reads files that a runner wrote.
It therefore trusts nothing about them: entries of the volume are listed without following symlinks, only regular
files are opened (`O_NOFOLLOW`, checked again after the open), and a file larger than its cap is refused
(`MAX_ROUND_JSON`, `MAX_RESULTS`), and the parts it keeps in memory are bounded (`MAX_RECORD`, `MAX_ROWS`). A round
that cannot be read or merged is logged and skipped so that the others are still loaded, but the load then ends with a
failure that names the skipped rounds (`load_command` returns 1, the DAG task fails): it is never silent.
"""

from __future__ import annotations

import csv
import json
import os
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

TABLE = "bench.results"
KEY = ("round_id", "engine", "scale", "query", "rep")
MAX_ROUND_JSON = 1 << 20  # 1 MiB
# results.jsonl of a real round has about 600 lines of a few hundred bytes (well under 1 MiB for the nine engines at
# SF1; SF10 has fewer engines), so 64 MiB is far above any real round and far below what a hostile file could use.
MAX_RESULTS = 64 << 20
MAX_RECORD = 64 << 10  # one engine record, or the whole round context: 64 KiB
MAX_ROWS = 5_000  # result lines of one round (a real round has about 600)

# (name, Spark SQL type). New columns are appended to a table that exists (`ensure_table` adds them); a column that an
# older loader wrote and this one does not (`server_memory_peak_mib`, split in two) stays in the table, null.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("round_id", "string"),
    ("round_name", "string"),
    ("round_started_at", "timestamp"),
    ("round_complete", "boolean"),
    ("run_id", "string"),
    ("engine", "string"),
    ("scale", "double"),
    ("scenario", "string"),
    ("query", "int"),
    ("rep", "int"),
    ("run_kind", "string"),
    ("status", "string"),
    ("stage", "string"),
    ("error", "string"),
    ("wall_s", "double"),
    ("cpu_s", "double"),
    ("peak_rss_mib", "double"),
    ("cgroup_memory_peak_mib", "double"),
    ("cgroup_memory_peak_scope", "string"),
    ("rows", "bigint"),
    ("setup_s", "double"),
    ("load_s", "double"),
    ("scenario_applied", "boolean"),
    ("cpus", "int"),
    ("memory_bytes", "bigint"),
    ("engine_memory_bytes", "bigint"),
    ("data_access", "string"),
    ("money_type", "string"),
    ("query_variant", "string"),
    ("source", "string"),
    ("validation_status", "string"),
    ("validation", "string"),
    ("engine_versions", "string"),
    ("settings", "string"),
    ("harness_version", "string"),
    ("queries_sha256", "string"),
    ("package_sha256", "string"),
    # true when the harness code of this row is the code of the container's creation (./bench is mounted live: a
    # `git pull` between `just bench-create` and the round changes it); null when the creation digest is unknown.
    ("package_matches_creation", "boolean"),
    ("data_manifest_sha256", "string"),
    # true when the manifest read from RustFS is the committed reference of the data generator; null when there is
    # no reference for the scale or it could not be read.
    ("data_reference_match", "boolean"),
    # The live memory limit of RustFS in BYTES, read when the runner container was created ("unknown" otherwise).
    ("rustfs_mem_limit", "string"),
    # The commit (full SHA) and the state of the working tree AT THE CREATION of the runner container; the code that
    # ran is identified by package_sha256.
    ("git_commit", "string"),
    ("git_dirty", "boolean"),
    ("image", "string"),
    ("image_revision", "string"),
    ("round_file_sha256", "string"),
    # the sha256 of bench/scenarios/<scenario>.env, the numbers of the scenario that the servers were checked against
    ("scenario_file_sha256", "string"),
    ("host", "string"),
    ("server_persistent", "boolean"),
    ("engine_wall_s", "double"),
    ("engine_cpu_s", "double"),
    ("engine_cgroup_peak_start_mib", "double"),
    ("engine_cgroup_peak_end_mib", "double"),
    ("engine_cgroup_peak_rose", "boolean"),
    # Trino: the peak of the JVM's heap + non-heap used, SAMPLED once a second (a short spike can be missed).
    ("server_jvm_used_peak_mib", "double"),
    # Spark cluster: the sum of the workers' cgroup memory.peak, CUMULATIVE since the worker started and page cache
    # included. The Spark driver (spark-connect) is in neither column: a client cannot read its cgroup.
    ("server_cgroup_peak_mib", "double"),
    ("round_context", "string"),
    ("engine_run", "string"),
)
NAMES = tuple(name for name, _ in COLUMNS)


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True, default=str)


def _number(value: Any, kind: type) -> Any:
    if value is None:
        return None
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None


def _timestamp(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)).astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _yes_no(value: Any) -> bool | None:
    return {"yes": True, "no": False}.get(str(value))


# ---- reading the volume without trusting it ------------------------------------------------------------------------


def _open_regular(directory: Path, name: str, limit: int) -> int | None:
    """A file descriptor of `directory/name`, or None when it does not exist. Raises ValueError unless it is a regular
    file (a symlink, a FIFO, a device and a directory are refused) no larger than `limit` bytes. The file is opened
    with O_NOFOLLOW and O_NONBLOCK and checked again through the descriptor, so a swap after the first look changes
    nothing."""
    path = directory / name
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"{name} is not a regular file")
    if before.st_size > limit:
        raise ValueError(f"{name} is larger than {limit} bytes")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ValueError(f"{name} cannot be opened safely ({exc.strerror})") from exc
    after = os.fstat(descriptor)
    if not stat.S_ISREG(after.st_mode) or after.st_size > limit:
        os.close(descriptor)
        raise ValueError(f"{name} is not a regular file of at most {limit} bytes")
    return descriptor


def read_regular_text(directory: Path, name: str, limit: int) -> str | None:
    """The text of a regular file of at most `limit` bytes; None when it does not exist."""
    descriptor = _open_regular(directory, name, limit)
    if descriptor is None:
        return None
    with os.fdopen(descriptor, "rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{name} is larger than {limit} bytes")
    return data.decode("utf-8", errors="replace")


def iter_regular_lines(directory: Path, name: str, limit: int) -> Iterator[str]:
    """The lines of a regular file of at most `limit` bytes, one at a time (nothing is read whole)."""
    descriptor = _open_regular(directory, name, limit)
    if descriptor is None:
        return
    read = 0
    with os.fdopen(descriptor, "rb") as handle:
        for raw in handle:
            read += len(raw)
            if read > limit:
                raise ValueError(f"{name} is larger than {limit} bytes")
            yield raw.decode("utf-8", errors="replace")


def _is_regular_file(directory: Path, name: str) -> bool:
    try:
        return stat.S_ISREG(os.lstat(directory / name).st_mode)
    except OSError:
        return False


def read_round(directory: Path) -> list[dict[str, Any]]:
    """The rows of one round directory, as dicts with exactly the keys of `COLUMNS`. Raises FileNotFoundError when
    the directory has no round.json (it is not a round) and ValueError when a file of it is not safe to read."""
    text = read_regular_text(directory, "round.json", MAX_ROUND_JSON)
    if text is None:
        raise FileNotFoundError(f"{directory}/round.json")
    context = json.loads(text)
    if not isinstance(context, dict):
        raise ValueError("round.json is not a JSON object")
    if not isinstance(context.get("round_id"), str):
        raise ValueError("round.json has no round_id string")
    for key in ("build", "preflight", "round", "host", "data_manifest_sha256"):
        if context.get(key) is not None and not isinstance(context[key], dict):
            raise ValueError(f"round.json: {key} is not an object")
    # The context is serialised ONCE per round (it is the same string in every row) and bounded.
    context_json = _json({k: v for k, v in context.items() if k not in ("host",)})
    if context_json is not None and len(context_json) > MAX_RECORD:
        raise ValueError(f"round.json is larger than {MAX_RECORD} bytes once serialised")
    host_json = _json(context.get("host"))
    if host_json is not None and len(host_json) > MAX_RECORD:
        raise ValueError(f"the host of round.json is larger than {MAX_RECORD} bytes once serialised")
    complete = _is_regular_file(directory, "DONE")
    results: list[dict[str, Any]] = []
    engines: dict[tuple[str, float], dict[str, Any]] = {}
    for line in iter_regular_lines(directory, "results.jsonl", MAX_RESULTS):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue  # a line cut by a killed runner
        if not isinstance(record, dict):
            continue
        if record.get("type") == "engine":
            if len(line) > MAX_RECORD:
                raise ValueError(f"an engine record is larger than {MAX_RECORD} bytes")
            if not isinstance(record.get("engine"), str) or not isinstance(record.get("scale"), int | float):
                raise ValueError("an engine record has no engine string or scale number")
            for key in ("cgroup_before", "cgroup_after", "server"):
                if record.get(key) is not None and not isinstance(record[key], dict):
                    raise ValueError(f"an engine record: {key} is not an object")
            engines[(record["engine"], float(record["scale"]))] = record
        elif record.get("type") == "result":
            if not isinstance(record.get("engine"), str):
                raise ValueError("a result line has no engine string")
            if record.get("round_id") is not None and not isinstance(record["round_id"], str):
                raise ValueError("a result line has a round_id that is not a string")
            results.append(record)
            if len(results) > MAX_ROWS:
                raise ValueError(f"more than {MAX_ROWS} result lines in one round")
    build = context.get("build") or {}
    created = build.get("package_sha256_at_creation")
    rows: dict[tuple, dict[str, Any]] = {}
    engine_runs: dict[tuple, str | None] = {}  # one serialisation per (engine, scale), not per row
    for r in results:
        scale = _number(r.get("scale"), float)
        eng = engines.get((r.get("engine"), scale), {})
        run_key = (r.get("engine"), scale)
        if run_key not in engine_runs:
            engine_runs[run_key] = _json(eng or None)
        before, after = eng.get("cgroup_before") or {}, eng.get("cgroup_after") or {}
        server = eng.get("server") or {}
        applied = r.get("scenario_applied")
        if eng.get("server_persistent"):
            # Spark cluster and Trino: the checks of the runner are authoritative (before the round and after the
            # engine).
            applied = bool(eng.get("scenario_applied_by_check")) and eng.get("scenario_still_applied") is True
        elif eng.get("scenario_still_applied") is False:
            applied = False
        cpu_s = None
        if before.get("cpu_usage_s") is not None and after.get("cpu_usage_s") is not None:
            cpu_s = round(after["cpu_usage_s"] - before["cpu_usage_s"], 3)
        validation = r.get("validation") or {}
        package = r.get("package_sha256")
        matches = None if not created or created == "unknown" or not package else package == created
        reference = ((context.get("preflight") or {}).get("data_reference_match") or {}).get(_scale_label(scale))
        row = {
            "round_id": r.get("round_id") or context["round_id"],
            "round_name": r.get("round_name") or (context.get("round") or {}).get("name"),
            "round_started_at": _timestamp(r.get("round_started_at") or context.get("started_at")),
            "round_complete": complete,
            "run_id": r.get("run_id"),
            "engine": r.get("engine"),
            "scale": scale,
            "scenario": r.get("scenario"),
            "query": _number(r.get("query"), int),
            "rep": _number(r.get("rep"), int),
            "run_kind": r.get("run_kind"),
            "status": r.get("status"),
            "stage": r.get("stage"),
            "error": r.get("error"),
            "wall_s": _number(r.get("wall_s"), float),
            "cpu_s": _number(r.get("cpu_s"), float),
            "peak_rss_mib": _number(r.get("peak_rss_mib"), float),
            "cgroup_memory_peak_mib": _number(r.get("cgroup_memory_peak_mib"), float),
            "cgroup_memory_peak_scope": r.get("cgroup_memory_peak_scope"),
            "rows": _number(r.get("rows"), int),
            "setup_s": _number(r.get("setup_s"), float),
            "load_s": _number(r.get("load_s"), float),
            "scenario_applied": applied if isinstance(applied, bool) else None,
            "cpus": _number(r.get("cpus"), int),
            "memory_bytes": _number(r.get("memory_bytes"), int),
            "engine_memory_bytes": _number(r.get("engine_memory_bytes"), int),
            "data_access": r.get("data_access"),
            "money_type": r.get("money_type"),
            "query_variant": r.get("query_variant"),
            "source": r.get("source"),
            "validation_status": validation.get("status") if isinstance(validation, dict) else None,
            "validation": _json(validation or None),
            "engine_versions": _json(r.get("engine_versions")),
            "settings": _json(r.get("settings")),
            "harness_version": r.get("harness_version"),
            "queries_sha256": r.get("queries_sha256"),
            "package_sha256": package,
            "package_matches_creation": matches,
            "data_manifest_sha256": (context.get("data_manifest_sha256") or {}).get(_scale_label(scale)),
            "data_reference_match": reference if isinstance(reference, bool) else None,
            "rustfs_mem_limit": context.get("rustfs_mem_limit"),
            "git_commit": build.get("git_commit"),
            "git_dirty": _yes_no(build.get("git_dirty")),
            "image": build.get("image"),
            "image_revision": build.get("image_revision"),
            "round_file_sha256": context.get("round_file_sha256"),
            "scenario_file_sha256": context.get("scenario_file_sha256"),
            "host": host_json,
            "server_persistent": eng.get("server_persistent"),
            "engine_wall_s": _number(eng.get("wall_s"), float),
            "engine_cpu_s": cpu_s,
            "engine_cgroup_peak_start_mib": _number(before.get("memory_peak_mib"), float),
            "engine_cgroup_peak_end_mib": _number(after.get("memory_peak_mib"), float),
            "engine_cgroup_peak_rose": eng.get("cgroup_peak_rose"),
            "server_jvm_used_peak_mib": _number(server.get("server_jvm_used_peak_mib"), float),
            "server_cgroup_peak_mib": _number(server.get("workers_memory_peak_mib"), float),
            "round_context": context_json,
            "engine_run": engine_runs[run_key],
        }
        # The last line of a key wins (a query child that wrote a result and was then reported again).
        rows[tuple(row[k] for k in KEY)] = row
    return list(rows.values())


def _scale_label(scale: float | None) -> str:
    if scale is None:
        return ""
    return str(int(scale)) if float(scale).is_integer() else str(scale)


def round_directories(root: Path) -> list[Path]:
    """Every round of the volume, oldest first: a real directory (never a symlink) that holds a regular round.json."""
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    found = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False) and _is_regular_file(Path(entry.path), "round.json"):
                found.append(Path(entry.path))
        except OSError:
            continue
    return sorted(found)


# ---- Delta ---------------------------------------------------------------------------------------------------------


def ensure_table(spark: Any, table: str = TABLE) -> None:
    """Create the database and the table when they do not exist (no explicit location: ADR-003) and add columns that a
    newer harness has and the table has not."""
    spark.sql(f"CREATE DATABASE IF NOT EXISTS {table.split('.')[0]}")
    columns = ", ".join(f"`{name}` {kind}" for name, kind in COLUMNS)
    spark.sql(f"CREATE TABLE IF NOT EXISTS {table} ({columns}) USING DELTA")
    have = {c.lower() for c in spark.table(table).columns}
    missing = [(n, k) for n, k in COLUMNS if n.lower() not in have]
    if missing:
        spark.sql(f"ALTER TABLE {table} ADD COLUMNS (" + ", ".join(f"`{n}` {k}" for n, k in missing) + ")")


def _spark_schema(extra: list[Any] | None = None) -> Any:
    from pyspark.sql import types as T

    kinds = {
        "string": T.StringType(),
        "double": T.DoubleType(),
        "int": T.IntegerType(),
        "bigint": T.LongType(),
        "boolean": T.BooleanType(),
        "timestamp": T.TimestampType(),
    }
    return T.StructType([T.StructField(name, kinds[kind], True) for name, kind in COLUMNS] + list(extra or []))


def merge_rows(spark: Any, rows: list[dict[str, Any]], table: str = TABLE) -> None:
    """MERGE the rows into the table on `KEY` (update the rows that exist, insert the others). A column that the table
    has and this loader does not write (a retired one) is sent as null, so `SET *` finds every column."""
    if not rows:
        return
    retired = [f for f in spark.table(table).schema.fields if f.name.lower() not in {n.lower() for n in NAMES}]
    padding = (None,) * len(retired)
    frame = spark.createDataFrame(
        [tuple(r[n] for n in NAMES) + padding for r in rows], schema=_spark_schema(retired)
    )
    frame.createOrReplaceTempView("fd_bench_incoming")
    on = " AND ".join(f"t.`{k}` <=> s.`{k}`" for k in KEY)
    spark.sql(
        f"MERGE INTO {table} t USING fd_bench_incoming s ON {on} "
        "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
    )


def complete_rounds(spark: Any, table: str = TABLE) -> set[str]:
    """The round ids the table already holds with every row complete (their directories never change again)."""
    rows = spark.sql(
        f"SELECT round_id FROM {table} GROUP BY round_id HAVING min(coalesce(round_complete, false)) = true"
    ).collect()
    return {r[0] for r in rows}


def load_rounds(
    spark: Any, root: Path, log: Any = print, table: str = TABLE, reload: bool = False, only: set[str] | None = None,
    skipped: list[str] | None = None,
) -> int:
    """Load the rounds of `root` that are new or not complete in the table (all of them with `reload`). Returns the
    number of rows merged. The rounds that were skipped (they could not be read or merged) are appended to `skipped`, as
    repr() of the directory name, and logged at the end."""
    ensure_table(spark, table)
    already = set() if reload else complete_rounds(spark, table)
    total = 0
    failed: list[str] = skipped if skipped is not None else []
    for directory in round_directories(root):
        if only is not None and directory.name not in only:
            continue
        if directory.name in already:
            log(f"load: {directory.name!r}: already in the table, complete (skipped)")
            continue
        # One round that cannot be read or merged (a badly typed file, a failed MERGE) never stops the others.
        try:
            rows = read_round(directory)
            merge_rows(spark, rows, table)
        except Exception as exc:
            log(f"load: {directory.name!r}: skipped ({type(exc).__name__})")
            failed.append(repr(directory.name))
            continue
        total += len(rows)
        state = (
            "complete" if _is_regular_file(directory, "DONE") else "NOT complete (the round was cut off or is running)"
        )
        log(f"load: {directory.name!r}: {len(rows)} rows merged, round {state}")
    if failed:
        log(f"load: FAILED, these rounds were skipped and are not in the table: {', '.join(failed)}")
    elif total == 0:
        log(f"load: nothing new to load in {root}")
    return total


def _session() -> Any:
    from pyspark.sql import SparkSession

    return SparkSession.builder.remote(os.environ.get("SPARK_REMOTE", "sc://spark-connect:15002")).getOrCreate()


def load_command(args: Any, out: TextIO) -> int:
    spark = _session()
    try:
        skipped: list[str] = []
        load_rounds(
            spark,
            Path(args.results_dir),
            log=lambda text: print(text, file=out, flush=True),
            reload=bool(getattr(args, "reload", False)),
            skipped=skipped,
        )
        count = spark.table(TABLE).count()
        print(f"load: {TABLE} has {count} rows", file=out, flush=True)
    finally:
        spark.stop()
    return 1 if skipped else 0


def reset_command(args: Any, out: TextIO) -> int:
    """`just bench-reset`: drop the table (the recipe removes the results volume and asks for the confirmation)."""
    spark = _session()
    try:
        spark.sql(f"DROP TABLE IF EXISTS {TABLE}")
        print(f"reset: {TABLE} dropped", file=out, flush=True)
    finally:
        spark.stop()
    return 0


def export_command(args: Any, out: TextIO) -> int:
    spark = _session()
    try:
        frame = spark.table(args.table)
        order = [c for c in ("round_started_at", "round_id", "engine", "scale", "query", "rep") if c in frame.columns]
        rows = frame.orderBy(*order).collect() if order else frame.collect()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(frame.columns)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
    finally:
        spark.stop()
    return 0
