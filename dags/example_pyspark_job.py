"""A PySpark job through Spark Connect: generate data, write one partitioned Delta table, check the row count.

**What it writes:** the table `example_pyspark.daily_events` (database `example_pyspark`, managed Delta table in
the warehouse, no explicit LOCATION), partitioned by `event_date`. 70,000 generated rows, 10 days.

**Safe to run again.** The write replaces the whole table (`mode("overwrite")`) with the same rows every time,
so a second run, or a rerun after a stop or a crash (Airflow runs a task again by itself, even with `retries=0`),
leaves one copy of the data, never two. If the first try was cut off, the next task that writes starts by
cancelling what it left running on the Spark Connect server (see `fd_lib/spark.py`). A Delta conflict (another
writer committed first) is repeated up to 3 times; any other error fails the task.

**One writer at a time.** `write_events` runs in the pool `fd_writer` (one slot). The pool does not see a
notebook that writes at the same time: that is your responsibility.

Paused when created, no schedule (a trigger by hand, or `just dag-run example_pyspark_job`). To run it every
day, put `"@daily"` in place of `None` in `schedule=None` and unpause the DAG.
"""

from __future__ import annotations

import pendulum
from airflow.sdk import dag, task
from fd_lib.spark import POOL, finish_writer, retry_on_delta_conflict, spark_session

DATABASE = "example_pyspark"
TABLE = f"{DATABASE}.daily_events"
DAYS, PER_DAY = 10, 7000


@dag(
    dag_id="example_pyspark_job",
    schedule=None,  # every day: replace None with "@daily" (and unpause the DAG)
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    tags=["example"],
    doc_md=__doc__,
)
def example_pyspark_job():
    @task(pool=POOL, retries=0)
    def write_events() -> int:
        spark = spark_session(writer=True)
        spark.sql(f"CREATE DATABASE IF NOT EXISTS {DATABASE} COMMENT 'Example DAG example_pyspark_job'")
        # The same rows every time: ids from range(), the day and the kind computed from the id.
        events = spark.range(DAYS * PER_DAY).selectExpr(
            "id AS event_id",
            f"date_add(DATE'2026-01-01', CAST(id % {DAYS} AS INT)) AS event_date",
            "CASE id % 3 WHEN 0 THEN 'view' WHEN 1 THEN 'click' ELSE 'buy' END AS kind",
            "CAST(id % 97 AS DOUBLE) AS value",
        )

        def write() -> None:
            events.write.format("delta").mode("overwrite").option("overwriteSchema", "true").partitionBy(
                "event_date"
            ).saveAsTable(TABLE)

        retry_on_delta_conflict(write)
        finish_writer(spark)  # ended well: the session is released and the writer's Variable deleted
        return DAYS * PER_DAY

    @task
    def check_count(expected: int) -> None:
        spark = spark_session()
        count = spark.table(TABLE).count()
        partitions = spark.sql(f"SELECT count(DISTINCT event_date) FROM {TABLE}").collect()[0][0]
        print(f"{TABLE}: {count} rows in {partitions} partitions (expected {expected} rows, {DAYS} partitions)")
        if count != expected or partitions != DAYS:
            raise RuntimeError(f"{TABLE} has {count} rows in {partitions} partitions, expected {expected} in {DAYS}")

    check_count(write_events())


example_pyspark_job()
