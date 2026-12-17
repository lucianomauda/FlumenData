"""Start the benchmark runner container, watch it, copy its log, and fail with its exit code.

**PLACEHOLDER: task 4.3 replaces the runner.** Today the runner is a tiny container of the profile `bench`
(compose/orchestration.yaml, service `bench-runner`) that prints a line a second for 20 seconds and exits. It
proves the path end to end; the real benchmark (phase 4) takes its place, and this DAG stays.

**Airflow does not create containers.** Compose creates the runner: run `just bench-create` first, and again
after every `just down` (which removes it) or when its image or configuration changed (the recipe replaces an
out-of-date container). This DAG only starts the container `flumendata-bench-runner-1`, inspects it, reads its
log and, when it must, stops it, through `docker-socket-proxy`, which allows exactly those four calls on that name
and refuses everything else. When the container does not exist the task is SKIPPED (not failed) with a message
that names the recipe.

**No parameters.** A start call carries none, and the DAG run's `conf` is never read: what a round does is
described by a file in the repository (phase 4), not by whoever triggers the DAG.

**The runner is not a child of Airflow.** If the Airflow service stops or crashes while a round runs, the runner
goes on; the task runs again by itself (even with `retries=0`) and ATTACHES to the running container instead of
starting a second round. If a person marks the task failed or clears it, or the time limit of the round passes
(`timeout_seconds` below, counted from the start of the round), the task stops the runner. The log of the container
is copied into the task log, only the lines since this round started.

**Safe to run again.** Starting the DAG again never starts a second round while one runs (the task attaches to
the running container), and a round that was stopped is simply run again from its beginning: the round is
described by a file of the repository, so a second round is the same round.

**One writer at a time.** The task runs in the pool `fd_writer` (one slot), together with every DAG that writes
tables, so no other DAG writes while the task follows a round. (After a crash of Airflow the runner goes on, and the
slot is free until the new try attaches.) A notebook that writes at the same time is your responsibility.

Paused when created, no schedule (a trigger by hand, or `just dag-run example_benchmark_trigger`).
"""

from __future__ import annotations

import pendulum
from airflow.sdk import dag
from fd_lib.benchmark import BenchmarkRunnerOperator
from fd_lib.spark import POOL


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
    # The time limit of a round is written here. container= names another runner (the default is the one above).
    BenchmarkRunnerOperator(task_id="run_benchmark", pool=POOL, retries=0, timeout_seconds=6 * 3600)


example_benchmark_trigger()
