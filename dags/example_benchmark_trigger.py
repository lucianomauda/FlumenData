"""The engine-lab benchmark: start the runner container of a scenario, watch it, then load its results into
`bench.results` (a Delta table) through Spark Connect.

**Three tasks, in this order.** `run_benchmark` runs the round on the runner of scenario 4x4 (container
`flumendata-bench-runner-1`), `run_benchmark_4x8` on the runner of scenario 4x8 (`flumendata-bench-runner-2-1`), and
`load_results` loads what the runners wrote. A runner whose container does not exist is SKIPPED, not failed.
`just bench-create <round> <scenario>` creates the container of ONE scenario (and removes the other), so a DAG run runs
exactly the scenario you created. The loader runs after the runners whatever their outcome, because the rows of a round
that ended with an invalid answer, or with an engine that had no good result, are results (`just bench` loads them
too); it is skipped when no runner ran, and when a runner failed it loads first and then FAILS, so that the DAG run is
not green for a round that failed.

**Airflow does not create containers.** Compose creates the runner: run `just bench-create` first, and again after
every `just down` (which removes it) or when its image or round changed (the recipe replaces an out-of-date container).
The round it runs is a file of the repository (`bench/rounds/<name>.yaml`), the command of the container. This DAG only
starts the container, inspects it, reads its log and, when it must, stops it, through `docker-socket-proxy`, which
allows exactly those four calls on the two runners' names and refuses everything else. When the container does not
exist the task is SKIPPED with a message that names the recipe.

**The DAG never changes the cluster.** The runner reads the live Spark cluster and Trino and REFUSES a round whose
servers are not at the scenario's budget (exit code 2, the reason in the task log): `just bench-scenario <4x4|4x8>`
applies the scenario first.

**No parameters.** A start call carries none, and the DAG run's `conf` is never read: what a round does is described by
a file in the repository, not by whoever triggers the DAG.

**The runner is not a child of Airflow.** If the Airflow service stops or crashes while a round runs, the runner goes
on; the task runs again by itself (even with `retries=0`) and ATTACHES to the running container instead of starting a
second round. If a person marks the task failed or clears it, or the time limit of the round passes (`TIME_LIMIT`
below, counted from the start of the round), the task stops the runner. The log of the container is copied into the
task log, only the lines since this round started. The runner writes only to its named volumes, results and scratch
(no write key; its results reach the table only through the loader), so a cut round leaves partial rows that the
next load marks `round_complete = false`.

**Results.** The runner writes `<round id>/{round.json, results.jsonl, DONE}` into the named volume `bench-results`
(Airflow mounts it read-only at `/bench-results`). `load_results` MERGEs the rounds that are new, or not complete in
the table yet, into `bench.results` on (round_id, engine, scale, query, rep): loading twice never duplicates a row, so
it is safe to run again. `just bench` runs the same round and the same loader without Airflow, and gives the same rows
apart from times. `just bench-export` writes the table as CSV.

**One writer at a time.** `run_benchmark`, `run_benchmark_4x8` and `load_results` run in the pool `fd_writer` (one
slot), together with every DAG that writes tables, so no other DAG writes while a round is measured or loaded. A
notebook that writes at the same time is your responsibility. `bench/` is imported by this DAG's loader inside
Airflow's own task process: whoever can write `bench/` is an Airflow administrator, like `dags/` and `pipelines/`.

Paused when created, no schedule (a trigger by hand, or `just dag-run example_benchmark_trigger`).
"""

from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException, AirflowSkipException
from fd_lib import docker_api
from fd_lib.benchmark import BenchmarkRunnerOperator
from fd_lib.spark import POOL, finish_writer, spark_session

#: Where Airflow mounts the harness code (read-only; only `flumendata_bench.load` is imported) and the results volume.
HARNESS = "/opt/airflow/bench"
RESULTS = os.environ.get("FD_BENCH_RESULTS", "/bench-results")
#: The time limit of a round, counted from its start (a full SF10 round takes hours).
TIME_LIMIT = 6 * 3600
#: The loader reads a volume that a runner wrote: it must end (a hung read keeps the one writer slot).
LOAD_TIME_LIMIT = timedelta(minutes=30)
RUNNER_TASKS = ("run_benchmark", "run_benchmark_4x8")


@dag(
    dag_id="example_benchmark_trigger",
    schedule=None,  # every week: replace None with "@weekly" (and unpause the DAG)
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    tags=["example"],
    doc_md=__doc__,
)
def example_benchmark_trigger():
    run_4x4 = BenchmarkRunnerOperator(task_id="run_benchmark", pool=POOL, retries=0, timeout_seconds=TIME_LIMIT)
    # "none_failed": a skipped 4x4 runner (no container) does not skip this one.
    run_4x8 = BenchmarkRunnerOperator(
        task_id="run_benchmark_4x8",
        container=docker_api.RUNNER_2,
        pool=POOL,
        retries=0,
        timeout_seconds=TIME_LIMIT,
        trigger_rule="none_failed",
    )

    # "all_done": the loader runs after the runners whatever they ended with (a round that exits 1 has rows that are
    # results) and decides inside whether a runner ran at all.
    @task(pool=POOL, retries=0, trigger_rule="all_done", execution_timeout=LOAD_TIME_LIMIT)
    def load_results() -> dict:
        ti = get_current_context()["ti"]
        states = ti.get_task_states(dag_id=ti.dag_id, task_ids=list(RUNNER_TASKS), run_ids=[ti.run_id])[ti.run_id]
        if not any(str(getattr(state, "value", state)) in ("success", "failed") for state in states.values()):
            raise AirflowSkipException(
                "no runner ran in this DAG run (no container: run `just bench-create <round> <scenario>` first), "
                "so there is nothing to load"
            )
        if HARNESS not in sys.path:
            sys.path.insert(0, HARNESS)
        from flumendata_bench.load import TABLE, load_rounds

        spark = spark_session(writer=True)
        skipped: list[str] = []
        merged = load_rounds(spark, Path(RESULTS), skipped=skipped)
        table_rows = spark.table(TABLE).count()
        print(f"{TABLE}: {merged} rows merged from {RESULTS}, {table_rows} rows in the table")
        finish_writer(spark)  # ended well: the session is released and the writer's Variable deleted
        problems = []
        if skipped:
            problems.append(f"the rounds {', '.join(skipped)} could not be read or merged and were skipped")
        failed = sorted(task for task, state in states.items() if str(getattr(state, "value", state)) == "failed")
        if failed:
            # The rows of a round that ended with exit code 1 are results and are loaded above; the DAG run must not be
            # green for it (the loader is the leaf, and a leaf that succeeded would make the run succeed).
            # Only when no round was skipped: a skipped round may be the very round of the failed runner.
            problems.append(
                f"{', '.join(failed)} failed"
                + ("" if skipped else "; the rows that its round wrote were loaded")
            )
        if problems:
            raise AirflowFailException("; ".join(problems))
        return {"rows_merged": merged, "table_rows": table_rows}

    # The loader depends on BOTH runners (not only on the second).
    loader = load_results()
    run_4x4 >> run_4x8
    [run_4x4, run_4x8] >> loader


example_benchmark_trigger()
