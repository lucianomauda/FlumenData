"""DAG of the smoke tests (tests/test_11_airflow.py): NOT an example for users.

It proves that the Airflow service can run a task and that the task reaches Spark Connect
(sc://spark-connect:15002, the same endpoint as JupyterLab). It is paused when it is created, has no
schedule and writes nothing: the task only runs a query that touches no table. The user DAGs are in dags/.
"""

from __future__ import annotations

import os

import pendulum
from airflow.sdk import dag, task


@dag(
    dag_id="fdsmoke_connect",
    schedule=None,
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    tags=["fdsmoke"],
    dag_display_name="fdsmoke_connect (smoke test: used by `just test`, not an example)",
    description=(
        "Used by `just test` (tests/test_11_airflow.py) to prove that a task runs and reaches Spark Connect. "
        "Not an example; leave it paused."
    ),
    doc_md=__doc__,
)
def fdsmoke_connect():
    @task
    def spark_connect() -> dict:
        import pyspark
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.remote(os.environ.get("SPARK_REMOTE", "sc://spark-connect:15002")).getOrCreate()
        try:
            total = spark.range(1, 11).selectExpr("sum(id) AS total").collect()[0]["total"]
            # toPandas() uses Arrow and pandas: the path a PySpark DAG takes for a small result.
            frame = spark.range(3).toPandas()
            # spark_version is the SERVER's; client_version is the pyspark-client installed in the Airflow image.
            return {
                "spark_version": spark.version,
                "client_version": pyspark.__version__,
                "sum_1_to_10": int(total),
                "pandas_rows": len(frame),
            }
        finally:
            spark.stop()

    spark_connect()


fdsmoke_connect()
