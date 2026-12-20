"""Shared fixtures of the smoke tests.

The tests run in the `tests` container on the client network and only use what any
client has: Spark Connect (SPARK_REMOTE) and the S3 API with the workload key.

Safety on a stack that holds user data: every object a test creates lives in a database
named `fdsmoke_<run id>` (location s3a://<bucket>/fdsmoke/<run id>/), in a second one,
`fdsmoke_<8 hex>`, at the default location (s3a://<bucket>/warehouse/<name>.db/), or under
the S3 prefix `fdsmoke/<run id>/`. Teardown removes only those. Leftovers of a crashed
earlier run are removed only when they match the strict name pattern AND carry the marker
database property this suite writes.
"""

from __future__ import annotations

import os
import re
import time
import uuid
import warnings

import boto3
import pytest
from botocore.config import Config
from pyspark.sql import SparkSession

MARKER_PROPERTY = "flumendata.smoke"
DB_PATTERN = re.compile(r"^fdsmoke_[0-9a-f]{8}$")
WAREHOUSE_DB_PREFIX = re.compile(r"^warehouse/fdsmoke_[0-9a-f]{8}\.db/$")
# A run prefix, `fdsmoke/<8 hex>/`, and the sub-prefixes a module may own below it (`.../s3/`).
RUN_PREFIX = re.compile(r"^fdsmoke/[0-9a-f]{8}/([a-z0-9_]+/)*$")
STALE_AFTER_SECONDS = 3600


def pytest_collection_modifyitems(config, items):
    """Name order is the run order (pytest keeps file order, this makes it explicit).

    The gateway probe (GATEWAY_PROBE=1, container `gateway-probe` of compose/tests.yaml) is on the `edge` network only
    and runs test_15_gateway.py alone: whatever else a command line names (`just test test_03_delta.py`) is
    deselected there instead of failing on a service the probe cannot reach."""
    if os.environ.get("GATEWAY_PROBE") == "1":
        keep = [item for item in items if item.path.name == "test_15_gateway.py"]
        dropped = [item for item in items if item.path.name != "test_15_gateway.py"]
        if dropped:
            config.hook.pytest_deselected(items=dropped)
        items[:] = keep
    items.sort(key=lambda item: item.path.name)


@pytest.fixture(scope="session")
def run_id() -> str:
    return uuid.uuid4().hex[:8]


@pytest.fixture(scope="session")
def bucket() -> str:
    return os.environ["S3_BUCKET"]


@pytest.fixture(scope="session")
def s3():
    """boto3 client with the workload identity (never the root account)."""
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        config=Config(
            s3={"addressing_style": "path"},
            # RustFS does not need the SDK's default CRC32 trailer on every request.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            retries={"max_attempts": 3},
        ),
    )


def delete_prefix(s3_client, bucket: str, prefix: str) -> int:
    """Delete every object under PREFIX, which must be run-owned: `fdsmoke/<8 hex>/` (or a
    sub-prefix of it) or the warehouse directory of a smoke database, `warehouse/fdsmoke_<8 hex>.db/`."""
    assert RUN_PREFIX.match(prefix) or WAREHOUSE_DB_PREFIX.match(prefix), f"refusing to delete {prefix!r}"
    deleted = 0
    for page in s3_client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            s3_client.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
            deleted += len(keys)
    return deleted


@pytest.fixture(scope="session")
def spark() -> SparkSession:
    """One Spark Connect session for the whole run (SPARK_REMOTE = sc://spark-connect:15002).

    The first query waits for an executor (dynamicAllocation.minExecutors=0), so the
    session is warmed up here once instead of inside the first test's timeout.
    """
    session = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
    session.sql("SELECT 1").collect()
    session.range(8, numPartitions=2).selectExpr("sum(id)").collect()
    yield session
    session.stop()


def _drop_database(spark: SparkSession, name: str) -> None:
    assert DB_PATTERN.match(name), f"refusing to drop {name!r}: not a smoke-test database"
    spark.sql(f"DROP DATABASE IF EXISTS {name} CASCADE")


def _cleanup_stale(spark: SparkSession, s3_client, bucket: str) -> None:
    """Remove databases of crashed earlier runs: strict name AND marker property AND old enough
    AND a Location that is exactly one of the two this suite creates (anything else is left alone
    with a warning: it is not ours, whatever it is called)."""
    now = time.time()
    for row in spark.sql("SHOW DATABASES LIKE 'fdsmoke_*'").collect():
        name = row[0]
        if not DB_PATTERN.match(name):
            continue
        props = {r[0]: r[1] for r in spark.sql(f"DESCRIBE DATABASE EXTENDED {name}").collect()}
        # Spark prints the properties as "((key,value), (key,value))".
        marker = props.get("Properties", "")
        suffix = name.removeprefix("fdsmoke_")
        location = str(props.get("Location", "")).rstrip("/")
        if location not in (f"s3a://{bucket}/fdsmoke/{suffix}/db", f"s3a://{bucket}/warehouse/{name}.db"):
            warnings.warn(f"not removing database {name}: unexpected location {location!r}", stacklevel=2)
            continue
        created = re.search(r"flumendata\.created,(\d+)", marker)
        if f"{MARKER_PROPERTY},true" in marker and created and now - int(created.group(1)) > STALE_AFTER_SECONDS:
            _drop_database(spark, name)
            delete_prefix(s3_client, bucket, f"fdsmoke/{suffix}/")
            delete_prefix(s3_client, bucket, f"warehouse/{name}.db/")


@pytest.fixture(scope="session")
def db(spark, s3, bucket, run_id) -> str:
    """A database of this run, at s3a://<bucket>/fdsmoke/<run id>/ ; dropped (CASCADE) at the end."""
    _cleanup_stale(spark, s3, bucket)
    name = f"fdsmoke_{run_id}"
    spark.sql(
        f"CREATE DATABASE {name} COMMENT 'FlumenData smoke tests' "
        f"LOCATION 's3a://{bucket}/fdsmoke/{run_id}/db' "
        f"WITH DBPROPERTIES ('{MARKER_PROPERTY}'='true', 'flumendata.created'='{int(time.time())}')"
    )
    spark.sql(f"USE {name}")
    yield name
    try:
        _drop_database(spark, name)
    finally:
        delete_prefix(s3, bucket, f"fdsmoke/{run_id}/")
        # Where the metastore puts the directories of managed tables (see the `mdb` fixture).
        delete_prefix(s3, bucket, f"warehouse/{name}.db/")


@pytest.fixture(scope="session")
def mdb(spark, s3, bucket) -> str:
    """A database of this run at the DEFAULT location (s3a://<bucket>/warehouse/<name>.db), for the
    tests of managed-table semantics (rename, drop, truncate).

    The metastore (Hive 4) puts a managed table in <warehouse>/<db>.db, while Spark writes it under the
    location of its database: the two agree only for a database without an explicit LOCATION, which is
    this one. See test_04_catalog.py (custom-location database) and
    docs/reference/known-limitations.md#explicit-location.
    """
    name = f"fdsmoke_{uuid.uuid4().hex[:8]}"
    spark.sql(
        f"CREATE DATABASE {name} COMMENT 'FlumenData smoke tests (default location)' "
        f"WITH DBPROPERTIES ('{MARKER_PROPERTY}'='true', 'flumendata.created'='{int(time.time())}')"
    )
    yield name
    try:
        _drop_database(spark, name)
    finally:
        delete_prefix(s3, bucket, f"warehouse/{name}.db/")


@pytest.fixture(scope="session")
def base_path(bucket, run_id) -> str:
    """s3a:// prefix for path-based data written by tests (removed with the run prefix)."""
    return f"s3a://{bucket}/fdsmoke/{run_id}/data"


@pytest.fixture(scope="session", autouse=True)
def _final_s3_cleanup(s3, bucket, run_id):
    """Even a run that never created the database leaves nothing under its prefix."""
    yield
    delete_prefix(s3, bucket, f"fdsmoke/{run_id}/")
