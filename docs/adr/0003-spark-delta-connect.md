# ADR-003: Spark, Delta Lake and Spark Connect

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-11 |
| Tasks | 1.5 (image), 1.6 (cluster), 1.7 (smoke tests, local-data guard), 2.1 (notebooks) |

## Context

The stack has to offer a Databricks-like workflow: notebooks, pipelines, SQL and benchmark jobs that all talk to one Spark cluster and share Delta tables. Three constraints shape the design:

- **Many clients, one cluster.** Notebooks, Airflow jobs and the benchmark harness should not each bring a Spark distribution and a JVM.
- **Delta on S3 serializes commits only inside one driver JVM.** Delta's S3 log store has no cross-process coordination. Two Spark drivers that write the same table at the same time can lose a commit.
- **The cluster is small.** A shared driver has a fixed heap. One client that loads too much data into it affects every session.

## Decision

1. **Spark with Delta Lake, clients on Spark Connect.** Clients use the thin `pyspark-client` package and talk to `sc://spark-connect:15002`. The Spark cluster is a standalone master with workers; the Spark Connect server is the session driver, running with dynamic allocation (shuffle tracking, `minExecutors=0`) so idle executors are released and the first query waits for new ones.
2. **Shared Delta tables have one writer: the Spark Connect server.** Notebooks, pipelines, Airflow jobs and benchmark result writes go through Spark Connect. Any other writer (a second Spark driver, Trino, a benchmark engine) may write a shared table only when nothing else writes that table at the same time.
3. **The server refuses uploads above 64 MiB.** `spark.sql.session.localRelationSizeLimit` makes the server reject a local relation (`createDataFrame` from pandas or a list, `VALUES` with client data) larger than 64 MiB with `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, before anything is loaded.
4. **Python clients use SQL for Delta.** Delta Connect (the `DeltaTable` Python API over Spark Connect) is not adopted. `MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM` and `VERSION AS OF` are SQL. The reason is dependency resolution: `delta-spark` on PyPI requires the full `pyspark` distribution, which installs the same import package as `pyspark-client`, so the two cannot be locked together. The `DeltaTable` API is in the backlog.
5. **Spark stays one minor version behind the newest.** The newest Spark minor is released, but Delta has no stable release for it yet (only a release candidate) and the Unity Catalog connector needs that Delta release. The move is in the backlog.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Each client runs its own Spark session (classic `pyspark`) | Many drivers write the same tables, which Delta's S3 log store cannot serialize, and every client needs a JVM and the cluster's jars |
| Spark one minor ahead | No stable Delta release supports it yet |
| Delta Connect now | Dependency conflict between `delta-spark` and `pyspark-client`; SQL covers the operations the stack needs |
| Raising the upload limit or the driver heap | The heap is shared by every session, so the guard protects all of them. A larger driver heap, which would allow a higher limit, is in the backlog until memory allows it |

## Consequences

Positive:

- One JVM serializes every Delta commit on shared tables, so there is no lost update from concurrent drivers.
- Clients are small: `pyspark-client` plus the client's own Python.
- Dynamic allocation returns worker memory when nobody queries.

Negative:

- **Spark Connect is a single point of failure.** A driver out-of-memory error restarts the container (`ExitOnOutOfMemoryError`), and every session then gets `SESSION_NOT_FOUND`.
- **The first query after idle is slower**, because executors start on demand. The History Server shows the Connect application only after its first 10 MB event-log roll.
- **Local data is limited.** An upload costs about eight times its size in driver heap while it is loaded: 96 MB worked on a fresh driver and killed one that had served the test suite. Millions of narrow rows can still exhaust the heap below 64 MiB. A client can raise the limit for its own session, so the guard protects against accidents and is not a security boundary. Bigger data goes through S3 and Parquet. See [Known limitations](../reference/known-limitations.md#local-data).
- **Restart `spark-connect` after restarting `spark-master`.** The Spark Connect driver is a long-lived application of the master; see the [Spark service page](../services/spark.md).
- Python UDFs need the client and the server to use the same Python minor (ADR-011).
- Writers other than Spark Connect need care: the rule above is an operating rule, not a technical block.

## Implementation

- `images/spark/`: the image (Delta jars, `hadoop-aws` equal to the bundled Hadoop and checked at build time, the Hive client, CPython from ADR-011, a non-root runtime user).
- `conf/spark/spark-defaults.conf`: Delta extension and catalog, dynamic allocation, `spark.sql.session.localRelationSizeLimit`, memory caps, event-log rolling, `spark.authenticate`.
- `compose/spark.yaml`: master, workers, `spark-connect` and `spark-history`; `images/spark/entrypoint.sh` adds the RPC secret at start.
- `tests/test_03_delta.py`, `tests/test_90_large_data.py`: Delta create, insert, update and time travel, and the oversized-upload test.
- Version constraints (Delta, Hadoop, AWS SDK, Python) are in the [compatibility matrix](../reference/compatibility.md), including why the newest Spark minor is not used yet.

## References

- Spark Connect overview: <https://spark.apache.org/docs/latest/spark-connect-overview.html>
- Delta Lake storage configuration (S3 log store): <https://docs.delta.io/latest/delta-storage.html>
- [Plan, section 3 and task 1.7](../roadmap/v2-plan.md)
- [Compatibility matrix](../reference/compatibility.md)
- [Service page: Spark](../services/spark.md)
