"""Delta maintenance: OPTIMIZE, then VACUUM, on the tables of the other example DAGs.

**Tables:** `medallion_bronze.orders_raw`, `medallion_silver.orders`, `medallion_gold.daily_sales`,
`medallion_gold.sales_by_country_product` (example_medallion_pipeline) and `example_pyspark.daily_events`
(example_pyspark_job). A table that does not exist is skipped, with a line in the log; if none exists the task
is skipped. Edit `TABLES` below for your own tables.

**What it does, per table, and writes to the task log:** the number of files and bytes before; `OPTIMIZE`
(compacts small files into larger ones; the old files stay until VACUUM); `VACUUM` with the default retention
(7 days: the files of the last 7 days stay, so time travel and readers of an older version keep working; the
retention is never shortened here); the number of files and bytes after, and how many files VACUUM deleted (read
from the history of the table, where VACUUM writes it because the task sets a session option for that). Measured
on this stack (task 3.2): with the file-listing parallelism lowered to 8 (see the task) VACUUM takes about 5 seconds
per table instead of 19 to 39.

**What it writes:** only to the tables above: OPTIMIZE adds a commit, and VACUUM deletes files that no version of the
last 7 days uses and adds two entries to the history of the table ('VACUUM START' and 'VACUUM END', which is where
the number of deleted files comes from). No data changes.

**Safe to run again.** A second run finds nothing left to compact and nothing old enough to delete. A run that
is cut off (Airflow runs a task again by itself after a stop or a crash, even with `retries=0`) is finished by the next
task that writes, which starts by cancelling what it left running on the Spark Connect server (see
`fd_lib/spark.py`). A Delta conflict is repeated up to 3 times; any other error fails the task.

**One writer at a time.** The task runs in the pool `fd_writer` (one slot), so no DAG of this stack writes
while it runs. The pool does not see a notebook that writes at the same time: that is your responsibility.

Paused when created, no schedule (a trigger by hand, or `just dag-run example_delta_maintenance`). To run it every
week, put `"@weekly"` in place of `None` in `schedule=None` and unpause the DAG.
"""

from __future__ import annotations

import pendulum
from airflow.sdk import dag, task
from airflow.sdk.exceptions import AirflowSkipException
from fd_lib.spark import POOL, finish_writer, retry_on_delta_conflict, spark_session

TABLES = [
    "medallion_bronze.orders_raw",
    "medallion_silver.orders",
    "medallion_gold.daily_sales",
    "medallion_gold.sales_by_country_product",
    "example_pyspark.daily_events",
]


def size(spark, table: str) -> tuple[int, int]:
    detail = spark.sql(f"DESCRIBE DETAIL {table}").collect()[0]
    return int(detail["numFiles"]), int(detail["sizeInBytes"])


def deleted_by_vacuum(spark, table: str) -> int | str:
    """Files the last VACUUM deleted, from the history of the table ('VACUUM END': see the session setting), or
    "unknown": a number for a log line must not fail the maintenance."""
    from pyspark.sql.functions import col

    rows = (
        spark.sql(f"DESCRIBE HISTORY {table}")
        .where("operation = 'VACUUM END'")
        .orderBy(col("version").desc())
        .selectExpr("operationMetrics['numDeletedFiles'] AS deleted")
        .limit(1)
        .collect()
    )
    return int(rows[0]["deleted"]) if rows and rows[0]["deleted"] is not None else "unknown"


@dag(
    dag_id="example_delta_maintenance",
    schedule=None,  # every week: replace None with "@weekly" (and unpause the DAG)
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    tags=["example"],
    doc_md=__doc__,
)
def example_delta_maintenance():
    @task(pool=POOL, retries=0)
    def maintain() -> list[dict]:
        spark = spark_session(writer=True)
        # Without this setting VACUUM leaves no trace in the history of the table, and nothing says what it deleted.
        spark.conf.set("spark.databricks.delta.vacuum.logging.enabled", "true")
        # VACUUM lists the files of a table with this many tasks (default 10000, almost all of them empty). Measured
        # on this stack, one small table: VACUUM 19 to 39 s with the default, 5 s with 8; this session only.
        spark.conf.set("spark.sql.sources.parallelPartitionDiscovery.parallelism", "8")
        report = []
        for table in TABLES:
            if not spark.catalog.tableExists(table):
                print(f"{table}: does not exist, skipped")
                continue
            files, nbytes = size(spark, table)
            retry_on_delta_conflict(lambda t=table: spark.sql(f"OPTIMIZE {t}").collect())
            # No RETAIN: the default retention (7 days). Never less.
            retry_on_delta_conflict(lambda t=table: spark.sql(f"VACUUM {t}").collect())
            files2, nbytes2 = size(spark, table)
            deleted = deleted_by_vacuum(spark, table)
            print(
                f"{table}: {files} files, {nbytes} bytes before; OPTIMIZE; VACUUM deleted {deleted} file(s) older "
                f"than the retention; {files2} files, {nbytes2} bytes after"
            )
            report.append({"table": table, "files": [files, files2], "bytes": [nbytes, nbytes2], "vacuumed": deleted})
        finish_writer(spark)  # ended well: the session is released and the writer's Variable deleted
        if not report:
            raise AirflowSkipException(
                "none of the tables exists yet: run example_medallion_pipeline or example_pyspark_job first"
            )
        return report

    maintain()


example_delta_maintenance()
