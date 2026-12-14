"""Bronze layer: ingest the raw orders exactly as delivered.

The file is committed with the example (data/orders_raw.csv, 312 lines: 300 orders, 12 of
them delivered twice, a few with a bad quantity, price or customer). The client reads it
and hands the rows to the server as a small local relation (Spark Connect limit: 64 MiB,
see docs/reference/known-limitations.md#local-data). For real data, read from S3 here
instead: spark.read.csv("s3a://lakehouse/landing/orders/", header=True).

Bronze keeps every column as STRING and adds no quality rule: it is the replayable copy
of the source. The same input always gives the same table, so a second run changes
nothing.
"""

import csv
from pathlib import Path

from pyspark import pipelines as dp
from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

SOURCE = Path(__file__).resolve().parent.parent / "data" / "orders_raw.csv"
# A StructType, not a DDL string: parsing a DDL string asks the server, and a query function
# of a pipeline may not trigger any analysis (ATTEMPT_ANALYSIS_IN_PIPELINE_QUERY_FUNCTION).
COLUMNS = ["order_id", "customer_id", "country", "product", "quantity", "unit_price", "order_ts", "status"]
SCHEMA = StructType([StructField(name, StringType()) for name in COLUMNS])


@dp.materialized_view(
    name="medallion_bronze.orders_raw",
    comment="Raw orders as delivered (all columns STRING)",
)
def orders_raw():
    with SOURCE.open(newline="") as handle:
        rows = [tuple(row.values()) for row in csv.DictReader(handle)]
    return spark.createDataFrame(rows, schema=SCHEMA).withColumn("_source_file", F.lit(SOURCE.name))  # noqa: F821
