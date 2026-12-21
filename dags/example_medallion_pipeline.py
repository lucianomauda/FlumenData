"""Run the medallion Spark Declarative Pipeline (`pipelines/medallion`), then check its tables.

**What it writes:** the databases `medallion_bronze`, `medallion_silver` and `medallion_gold` (managed Delta
tables in the warehouse, `s3a://lakehouse/warehouse/<database>.db/`, no explicit LOCATION), through Spark
Connect (`SPARK_REMOTE`). Nothing else. The same pipeline runs with `just pipeline-run`.

**Tasks:**
1. `run_pipeline` runs `pipelines/run.py run` (the client of `just pipeline-run`, read-only in
   `/opt/airflow/pipelines`). It creates the three databases if they are missing, then `spark-pipelines run`
   rebuilds the four tables.
2. `check_gold` reads the tables and fails when one is empty, has a repeated key, or the two gold tables
   disagree (it writes nothing).

**Safe to run again.** A run rebuilds the tables from the same input, so the same input gives the same tables,
however many times it runs. Airflow runs a task again by itself after a stop or a crash (even with `retries=0`,
days later too, at the next `just up orchestration`). A table (a materialized view) is rebuilt in two commits:
`TRUNCATE`, then an append. Between them a reader sees an empty table, and a run that is cut off and never
repeated can leave one empty (or half-built); the next run repairs it. If the first run was cut off, the next
task that writes starts by cancelling what it left running on the Spark Connect server, releasing that session
and waiting 30 s (see `fd_lib/spark.py`). The limit: a flow that needs longer than that wait can still commit
after the new run started. `check_gold` then fails on a repeated key in silver or gold (it does not look at
bronze, whose duplicates silver removes), and a rerun repairs the tables.

**One writer at a time.** `run_pipeline` runs in the pool `fd_writer` (one slot), so no other DAG of this stack
writes tables while it runs. The pool does not see a notebook that writes at the same time: that is your
responsibility.

Paused when created, no schedule (a trigger by hand, or `just dag-run example_medallion_pipeline`). To run it every
day, put `"@daily"` in place of `None` in `schedule=None` and unpause the DAG.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import pendulum
from airflow.sdk import dag, task
from fd_lib.spark import POOL, claim_writer_session, connect_url, finish_writer, spark_session

PIPELINES = "/opt/airflow/pipelines"
SPEC = f"{PIPELINES}/medallion/spark-pipeline.yml"

#: table -> the columns of its key (one row per key)
KEYS = {
    "medallion_silver.orders": ["order_id"],
    "medallion_gold.daily_sales": ["order_date"],
    "medallion_gold.sales_by_country_product": ["country", "product"],
}


@dag(
    dag_id="example_medallion_pipeline",
    schedule=None,  # every day: replace None with "@daily" (and unpause the DAG)
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    tags=["example"],
    doc_md=__doc__,
)
def example_medallion_pipeline():
    # retries=0: Airflow's retry would repeat any error.
    @task(pool=POOL, retries=0)
    def run_pipeline() -> None:
        sid = claim_writer_session()
        # The child gets only what pipelines/run.py needs, not the secrets of the Airflow service.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
        env.update(SPARK_REMOTE=connect_url(sid), PYTHONUNBUFFERED="1")  # unbuffered: the log arrives line by line
        child = subprocess.Popen([sys.executable, f"{PIPELINES}/run.py", "run", "--spec", SPEC], env=env)

        def stop_child(signum, frame):  # the task is stopped from outside: stop the CLI too, then leave
            child.terminate()
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGTERM, stop_child)
        code = child.wait()
        if code != 0:
            raise RuntimeError(f"pipelines/run.py exited with code {code}")
        finish_writer(sid=sid)  # ended well: the CLI released its session; the writer's Variable is deleted

    @task
    def check_gold() -> dict:
        spark = spark_session()
        for table, key in KEYS.items():
            n = spark.table(table).count()
            distinct = spark.table(table).select(*key).distinct().count()
            print(f"{table}: {n} rows, {distinct} distinct {'/'.join(key)}")
            if not n:
                raise RuntimeError(f"{table} is empty")
            if distinct != n:
                raise RuntimeError(f"{table} has {n} rows but {distinct} distinct {'/'.join(key)}: a repeated key")
        totals = "SELECT sum(revenue) AS revenue, sum(units) AS units FROM "
        a = spark.sql(totals + "medallion_gold.daily_sales").collect()[0]
        b = spark.sql(totals + "medallion_gold.sales_by_country_product").collect()[0]
        print(f"gold: revenue {a['revenue']} and {b['revenue']}, units {a['units']} and {b['units']}")
        if (a["revenue"], a["units"]) != (b["revenue"], b["units"]):
            raise RuntimeError("the two gold tables disagree on revenue or units")
        return {"units": int(a["units"])}

    run_pipeline() >> check_gold()


example_medallion_pipeline()
