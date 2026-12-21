"""Command line: `python -m flumendata_bench <command>`.

    run     run queries on ONE engine and print one JSON line per (query, repetition)
    agree   run two engines and print, per query, how each compares with the official answer and with the other
    engines list the engines

stdout carries only JSON lines (the runner of task 4.3 parses them); everything else, including what a JVM or a native
library writes to the standard output, goes to stderr. Neither stream, nor any line or error, contains the S3 key: JSON
lines go through `redact.scrub`, and stderr (also what a JVM or a Rust library writes to it, and the child processes of
`--isolate`) is read through a pipe by a thread that scrubs every line before it reaches the real stderr.

`run --isolate` runs every query in a child process of its own, so that an engine that is killed (out of memory) or
hangs is reported as a failed result for that query and the run goes on with the next one. A child's lines are kept even
when it is killed by `--timeout` (the repetitions it finished), and the first repetition it did not finish is reported
as an error.

`run_kind` of a line:
    cold            the first execution of the process (caches of the OS, of the engine and of the JIT are empty);
                    with `--isolate` the first execution of EVERY query, because every query has a process of its own;
                    for the servers (Spark Connect, Trino) the first run of the query in a new client session, on a
                    server that has already run SQL (the untimed warm-up of the round driver before the engine's turn);
    first_of_query  in one process, the first execution of a query after the first query (the engine is warmed up by
                    the earlier queries, this query's own data and plan are not);
    warm            the second and later repetitions of a query.

`status` of a line: `ok` (answer validated against the official answer), `invalid` (the answer differs), `unvalidated`
(no official answer for the scale, or `--no-validate`: the time is recorded but is NOT a validated timing), `error`.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TextIO

from flumendata_bench import __version__, catalogue, redact, util, validate
from flumendata_bench.engines import ENGINES, EXPERIMENTAL, engine_class
from flumendata_bench.measure import Meter, cgroup_memory_peak_mib
from flumendata_bench.provenance import provenance
from flumendata_bench.scenario import Scenario
from flumendata_bench.source import DataSource, S3Settings
from flumendata_bench.util import disable_daft_telemetry

GOOD_STATUSES = ("ok", "unvalidated")


def strip_otel_environment() -> None:
    """Remove every OTEL_* variable: daft 0.7.26 panics at import on a unix:// OTLP endpoint (BuildKit sets one)."""
    for key in [k for k in os.environ if k.startswith("OTEL_")]:
        del os.environ[key]


def register_environment_secrets() -> None:
    """Register the S3 key of the environment with `redact` before anything can print."""
    redact.register(*(os.environ.get(v, "") for v in ("BENCH_S3_ACCESS_KEY", "BENCH_S3_SECRET_KEY")))


@contextmanager
def _scrubbed_stderr() -> Iterator[None]:
    """Route file descriptor 2 through a pipe whose reader scrubs every line before writing it to the real stderr."""
    saved = os.dup(2)
    read_fd, write_fd = os.pipe()
    os.dup2(write_fd, 2)
    os.close(write_fd)

    def pump() -> None:
        with os.fdopen(read_fd, "rb") as source:
            for line in source:
                data = redact.scrub(line.decode("utf-8", errors="replace")).encode("utf-8", errors="replace")
                try:
                    os.write(saved, data)
                except OSError:
                    return

    reader = threading.Thread(target=pump, name="stderr-scrubber", daemon=True)
    reader.start()
    try:
        yield
    finally:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):  # the stream may be closed at interpreter shutdown
                stream.flush()
        # fd 1 still points at the pipe (`_claim_stdout`): release it, or the reader never sees end of file and the
        # join below would always wait out its timeout.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.close(devnull)
        os.dup2(saved, 2)  # the pipe's last write end here is gone; the reader ends at EOF unless a child holds it
        reader.join(timeout=5)
        if not reader.is_alive():  # never close a descriptor the reader may still write to
            os.close(saved)


def _install_scrubbing_excepthooks() -> None:
    """An exception that escapes everything is printed scrubbed too (the interpreter prints it after `main`)."""

    def hook(exc_type: Any, exc: BaseException | None, tb: Any) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        sys.stderr.write(redact.scrub(text))

    def thread_hook(args: Any) -> None:
        hook(args.exc_type, args.exc_value, args.exc_traceback)

    def unraisable(args: Any) -> None:
        # A destructor or a callback that fails after the `with` of the scrubbing pipe has ended: fd 2 is the real
        # stderr again, so the text is scrubbed here.
        head = f"Exception ignored in: {args.object!r}\n" if args.object is not None else ""
        text = head + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        sys.stderr.write(redact.scrub(text))

    sys.excepthook = hook
    threading.excepthook = thread_hook
    sys.unraisablehook = unraisable


def _claim_stdout() -> TextIO:
    """A private handle on the real stdout; fd 1 itself now points at stderr (the scrubbing pipe)."""
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    return out


def _emit(out: TextIO, record: dict[str, Any]) -> None:
    out.write(redact.scrub(json.dumps(record, default=str, sort_keys=True)) + "\n")
    out.flush()


def _source(args: argparse.Namespace) -> DataSource:
    if args.data_dir:
        return DataSource.local(args.scale, args.data_dir)
    return DataSource.rustfs(args.scale, S3Settings.from_env())


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scale", type=float, default=1, help="TPC-H scale factor (1 or 10; 0.01 for tests)")
    parser.add_argument("--queries", default="1-22", help="for example 1-22, 1,3,5-7 or all")
    parser.add_argument("--scenario", default="4x4", help="<CPUs>x<GiB>: 4x4 or 4x8")
    parser.add_argument("--data-dir", help="read local files <dir>/<table>/<table>.parquet instead of RustFS (tests)")
    parser.add_argument("--no-validate", action="store_true", help="skip the comparison with the official answers")
    parser.add_argument("--run-id", default=os.environ.get("FD_BENCH_RUN_ID") or uuid.uuid4().hex[:12])


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m flumendata_bench", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run queries on one engine")
    run.add_argument("--engine", required=True, choices=[*ENGINES, *EXPERIMENTAL])
    run.add_argument("--reps", type=int, default=1, help="repetitions per query (see run_kind in the module docstring)")
    run.add_argument("--isolate", action="store_true", help="one child process per query")
    run.add_argument("--timeout", type=float, default=0, help="seconds per query child (with --isolate; 0 = none)")
    _common(run)
    agree = sub.add_parser("agree", help="two engines against the official answers and against each other")
    agree.add_argument("--engines", default="duckdb,spark_connect", help="two engine names")
    _common(agree)
    sub.add_parser("engines", help="list the engines")
    rnd = sub.add_parser("round", help="run a round (bench/rounds/<name>.yaml): what the runner containers run")
    rnd.add_argument("round", help="the name of a file of bench/rounds, without .yaml")
    rnd.add_argument("--scenario", default="4x4", help="<CPUs>x<GiB>: the budget of THIS container")
    rnd.add_argument(
        "--round-id", default=os.environ.get("FD_BENCH_ROUND_ID"), help="default: <UTC time>-<round>-<scenario>"
    )
    rnd.add_argument(
        "--skip-preflight",
        action="store_true",
        help="tests only: do not check the container, the data and the servers",
    )
    rnd.add_argument(
        "--data-dir",
        help="tests only: read local files <dir>/<table>/<table>.parquet instead of RustFS (implies --skip-preflight)",
    )
    load = sub.add_parser("load", help="MERGE the result rows of the results volume into the Delta table bench.results")
    load.add_argument("--results-dir", default=os.environ.get("FD_BENCH_RESULTS", "/results"))
    load.add_argument(
        "--reload",
        action="store_true",
        help="read every round of the volume, also the ones the table already holds complete (default: only new or "
        "incomplete rounds)",
    )
    export = sub.add_parser("export", help="print bench.results as CSV on stdout")
    export.add_argument("--table", default="bench.results")
    sub.add_parser("reset", help="DROP the Delta table bench.results (`just bench-reset`)")
    return parser


def _validation(answers: Any, args: argparse.Namespace, query: int, result: Any) -> dict[str, Any]:
    if args.no_validate:
        return {"status": "skipped", "reference": "none", "detail": "--no-validate"}
    answer = answers.answer(args.scale, query)
    if answer is None:
        return {"status": "skipped", "reference": "none", "detail": f"no official answer for scale {args.scale}"}
    verdict = validate.compare(query, result.columns, result.rows, answer)
    return {"reference": "tpch_answers", **verdict.as_dict()}


def _base_record(args: argparse.Namespace, scenario: Scenario, engine: Any) -> dict[str, Any]:
    """The fields of every line, error lines included: who ran what, under which budget, with which code."""
    return {
        "type": "result",
        "run_id": args.run_id,
        "harness_version": __version__,
        **provenance(),
        "engine": args.engine,
        "scale": args.scale,
        **scenario.describe(),
        "data_access": engine.data_access,
        "money_type": engine.money_type,
        "source": engine.source.label,
        "scenario_applied": None,
        # memory.peak of the container cannot be reset from inside: the figure of a line is the peak since the
        # container started (the round driver reads it at the start and end of every engine, too).
        "cgroup_memory_peak_scope": "container_cumulative",
    }


def _emit_init_errors(
    out: TextIO, args: argparse.Namespace, queries: list[int], exc: BaseException, source_label: str | None
) -> None:
    """One error line per (query, repetition) when the run cannot even start. The fields that the engine CLASS knows
    are on the line; `source` and `scenario_applied` are null when they could not be determined."""
    engine = engine_class(args.engine)
    base = {"type": "result", "run_id": args.run_id, "harness_version": __version__, **provenance(),
            "engine": args.engine, "scale": args.scale, "scenario": args.scenario, "data_access": engine.data_access,
            "money_type": engine.money_type, "source": source_label, "scenario_applied": None}
    executions = 0
    for query in queries:
        for rep in range(1, args.reps + 1):
            _emit(out, {**base, "query": query, "query_variant": catalogue.variant_of(query, engine.sql_dialect),
                        "rep": rep, "run_kind": _run_kind(executions, rep), "status": "error", "stage": "init",
                        "error": redact.describe_error(exc)})
            executions += 1


def _run_kind(executions: int, rep: int) -> str:
    """`cold` for the first execution of the process, `first_of_query` for the first of a later query, else `warm`."""
    if executions == 0:
        return "cold"
    return "first_of_query" if rep == 1 else "warm"


def prefer_to_be_killed() -> None:
    """Ask the kernel's OOM killer to take THIS process first (`oom_score_adj` 1000, allowed without privileges). The
    process that runs a query is the one that should die when the budget is exceeded: its parent (the engine-level
    process, then the round driver) holds the results and must survive to record the kill as a result."""
    with contextlib.suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000")


def _run_in_process(args: argparse.Namespace, out: TextIO) -> int:
    scenario = Scenario.parse(args.scenario)
    scenario.apply_thread_environment()
    prefer_to_be_killed()
    queries = catalogue.parse_query_list(args.queries)
    failed = False
    executions = 0
    source_label: str | None = None

    try:
        source = _source(args)
        source_label = source.label
        answers = None
        if not args.no_validate:
            from flumendata_bench.reference import OfficialAnswers

            answers = OfficialAnswers()
        engine = engine_class(args.engine)(scenario, source)
        base = _base_record(args, scenario, engine)
    except Exception as exc:
        _emit_init_errors(out, args, queries, exc, source_label)
        return 1

    def fail_all(stage: str, exc: BaseException, timings: dict[str, float]) -> int:
        count = 0
        for query in queries:
            for rep in range(1, args.reps + 1):
                _emit(out, {**base, "query": query, "query_variant": engine.query_variant(query), "rep": rep,
                            "run_kind": _run_kind(count, rep), "status": "error", "stage": stage,
                            "error": redact.describe_error(exc), **timings})
                count += 1
        return 1

    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        engine.setup()
        timings["setup_s"] = round(time.perf_counter() - started, 3)
        started = time.perf_counter()
        engine.load()
        timings["load_s"] = round(time.perf_counter() - started, 3)
    except Exception as exc:
        stage = "setup" if "setup_s" not in timings else "load"
        _quietly(engine.teardown)
        _quietly(engine.cleanup_scratch)
        return fail_all(stage, exc, timings)

    try:
        versions = engine.versions()
        settings = util.without_process_ids(engine.settings())
    except Exception as exc:
        versions, settings = {}, {"error": redact.describe_error(exc)}
    try:
        applied: bool | None = engine.scenario_applied()
    except Exception:
        applied = None  # unknown: never True or False without evidence
    base = {**base, "engine_versions": versions, "settings": settings, "scenario_applied": applied, **timings}
    for query in queries:
        for rep in range(1, args.reps + 1):
            record = {**base, "query": query, "query_variant": engine.query_variant(query), "rep": rep,
                      "run_kind": _run_kind(executions, rep)}
            executions += 1
            result = None
            with Meter() as meter:
                try:
                    result = engine.run_query(query)
                except Exception as exc:
                    record.update(status="error", stage="query", error=redact.describe_error(exc))
            measurement = meter.result
            record.update(
                wall_s=round(measurement.wall_s, 4),
                cpu_s=round(measurement.cpu_s, 3),
                peak_rss_mib=measurement.peak_rss_mib,
                cgroup_memory_peak_mib=cgroup_memory_peak_mib(),
            )
            if result is not None:
                validation = _validation(answers, args, query, result)
                record.update(rows=len(result.rows), validation=validation)
                if validation["status"] == "fail":
                    record["status"] = "invalid"
                elif validation["status"] == "skipped":
                    record["status"] = "unvalidated"
                else:
                    record["status"] = "ok"
            if record["status"] not in GOOD_STATUSES:
                failed = True
            _emit(out, record)
    _quietly(engine.teardown)
    _quietly(engine.cleanup_scratch)
    return 1 if failed else 0


def _quietly(action: Any) -> None:
    try:
        action()
    except Exception as exc:
        print(f"cleanup failed: {redact.describe_error(exc)}", file=sys.stderr)


def _child_lines(text: str | bytes | None) -> list[dict[str, Any]]:
    """The JSON result lines of a child's stdout (what a killed child wrote before it died included)."""
    if text is None:
        return []
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    records = []
    for line in text.splitlines():
        if not line.startswith('{"'):
            continue
        try:
            record = json.loads(redact.scrub(line))
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def killed_row_applied(engine: Any) -> bool | None:
    """`scenario_applied` of a row whose child process was killed: for an engine that runs in THIS container the
    budget is this container's cgroup, so the row of the query that did not fit says that it ran under the scenario.
    For a server (Spark cluster, Trino) the round driver's checks decide, so None here."""
    if getattr(engine, "needs_stack", False):
        return None
    try:
        return engine.scenario_applied()
    except Exception:
        return None


def _run_isolated(args: argparse.Namespace, out: TextIO) -> int:
    scenario = Scenario.parse(args.scenario)
    queries = catalogue.parse_query_list(args.queries)
    source_label: str | None = None
    try:
        source = _source(args)
        source_label = source.label
        engine = engine_class(args.engine)(scenario, source)
        base = _base_record(args, scenario, engine)
    except Exception as exc:
        _emit_init_errors(out, args, queries, exc, source_label)
        return 1
    failed = False
    for query in queries:
        command = [sys.executable, "-m", "flumendata_bench", "run", "--engine", args.engine, "--scale", str(args.scale),
                   "--queries", str(query), "--reps", str(args.reps), "--scenario", args.scenario,
                   "--run-id", args.run_id]
        if args.data_dir:
            command += ["--data-dir", args.data_dir]
        if args.no_validate:
            command.append("--no-validate")
        records: list[dict[str, Any]] = []
        note = ""
        try:
            done = subprocess.run(command, stdout=subprocess.PIPE, text=True, timeout=args.timeout or None, check=False)
            records = _child_lines(done.stdout)
            if done.returncode not in (0, 1):
                note = f"the child process exited with code {done.returncode} (-9: killed, usually out of memory)"
        except subprocess.TimeoutExpired as exc:
            records = _child_lines(exc.stdout)
            note = f"the child process was killed after the timeout of {args.timeout:g} s"
        for record in records:
            failed = failed or record.get("status") not in GOOD_STATUSES
            _emit(out, record)
        seen = {record.get("rep") for record in records}
        missing = [rep for rep in range(1, args.reps + 1) if rep not in seen]
        if missing:
            failed = True
            # Every repetition that has no result is a row (a repetition after the one that killed the child never
            # ran: it says so), so a killed query is as visible in the table as a slow one.
            for rep in missing:
                if rep == missing[0]:
                    error = note or f"the child process produced no result for repetition {rep}"
                else:
                    error = f"not run: repetition {missing[0]} ended the child process ({note or 'no result'})"
                _emit(out, {**base, "query": query, "query_variant": engine.query_variant(query), "rep": rep,
                            "run_kind": "cold" if rep == 1 else "warm", "status": "error", "stage": "process",
                            "scenario_applied": killed_row_applied(engine), "error": error})
        elif note:
            failed = True
    return 1 if failed else 0


def _agree(args: argparse.Namespace, out: TextIO) -> int:
    from flumendata_bench.reference import OfficialAnswers

    names = [n.strip() for n in args.engines.split(",")]
    if len(names) != 2:
        raise SystemExit("agree takes exactly two engines")
    scenario = Scenario.parse(args.scenario)
    scenario.apply_thread_environment()
    source = _source(args)
    answers = OfficialAnswers()
    queries = catalogue.parse_query_list(args.queries)
    results: dict[str, dict[int, Any]] = {}
    for name in names:
        results[name] = {}
        engine = None
        try:
            engine = engine_class(name)(scenario, source)
            engine.setup()
            engine.load()
            for query in queries:
                try:
                    results[name][query] = engine.run_query(query)
                except Exception as exc:
                    results[name][query] = redact.describe_error(exc)
        except Exception as exc:
            for query in queries:
                results[name].setdefault(query, redact.describe_error(exc))
        finally:
            if engine is not None:
                _quietly(engine.teardown)
                _quietly(engine.cleanup_scratch)
    bad = 0
    for query in queries:
        record: dict[str, Any] = {"type": "agreement", "run_id": args.run_id, "harness_version": __version__,
                                  **provenance(), "scale": args.scale, "query": query, "engines": names}
        answer = answers.answer(args.scale, query)
        pair = [results[n][query] for n in names]
        for name, res in zip(names, pair, strict=True):
            if isinstance(res, str):
                record[name] = {"status": "error", "detail": res}
            elif answer is None:
                record[name] = {"status": "skipped", "reference": "none"}
            else:
                verdict = validate.compare(query, res.columns, res.rows, answer)
                record[name] = {"reference": "tpch_answers", **verdict.as_dict()}
        if all(not isinstance(r, str) for r in pair):
            first, second = pair
            record["agree"] = validate.compare_results(
                query, first.columns, first.rows, second.columns, second.rows
            ).as_dict()
        else:
            record["agree"] = {"status": "error", "detail": "an engine failed"}
        bad += any(record[k]["status"] in ("fail", "error") for k in (*names, "agree"))
        _emit(out, record)
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    strip_otel_environment()
    disable_daft_telemetry()
    args = _build_parser().parse_args(argv)
    if args.command == "engines":
        for name in [*ENGINES, *EXPERIMENTAL]:
            print(name)
        return 0
    register_environment_secrets()
    _install_scrubbing_excepthooks()
    with _scrubbed_stderr():
        out = _claim_stdout()
        try:
            if args.command == "round":
                from flumendata_bench.runner import run_round

                return run_round(args, out)
            if args.command in ("load", "export", "reset"):
                from flumendata_bench import load

                handler = {"load": load.load_command, "export": load.export_command, "reset": load.reset_command}
                return handler[args.command](args, out)
            if args.command == "agree":
                return _agree(args, out)
            if args.isolate:
                return _run_isolated(args, out)
            return _run_in_process(args, out)
        except Exception:
            # Printed while the scrubbing pipe is live, so a key in the message never reaches the terminal.
            traceback.print_exc()
            return 2
