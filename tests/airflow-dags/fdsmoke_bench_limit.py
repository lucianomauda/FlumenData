"""DAG of scripts/ci/airflow-cutoff.sh: NOT an example for users.

The benchmark operator with a time limit of 25 seconds, so that the cut-off script can show what happens when a
round runs over its limit (the runner is stopped, the task fails) without waiting for the 6 hours of
`example_benchmark_trigger`. It starts the same container, so it only does something when `just bench-create` made
one. Paused, tagged `fdsmoke`; nothing but the script triggers it.
"""

from __future__ import annotations

import sys

import pendulum
from airflow.sdk import dag

sys.path.insert(0, "/opt/airflow/dags")  # this bundle is not the folder of dags/: fd_lib lives there
from fd_lib.benchmark import BenchmarkRunnerOperator  # noqa: E402
from fd_lib.spark import POOL  # noqa: E402


@dag(
    dag_id="fdsmoke_bench_limit",
    schedule=None,
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    tags=["fdsmoke"],
    dag_display_name="fdsmoke_bench_limit (used by scripts/ci/airflow-cutoff.sh, not an example)",
    description="Used by scripts/ci/airflow-cutoff.sh: the benchmark operator with a 25 s time limit. Leave it paused.",
    doc_md=__doc__,
)
def fdsmoke_bench_limit():
    BenchmarkRunnerOperator(task_id="run_benchmark", pool=POOL, retries=0, timeout_seconds=25)


fdsmoke_bench_limit()
