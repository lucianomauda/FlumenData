# ADR-003: Spark, Delta Lake and Spark Connect

| | |
|---|---|
| Status | Accepted; decision 5 superseded, decision 2 kept as the operating rule with a changed reason and, for Trino, relaxed after a race test (see the [amendment of 2026-12-15](#amendment-2026-12-15) and its [note](#note-spark-trino)) |
| Date | 2026-12-11 (amended 2026-12-15) |
| Tasks | 1.5 (image), 1.6 (cluster), 1.7 (smoke tests, local-data guard), 2.1 (notebooks), 2.6 (Spark 4.3.0 and Delta 4.5.0), 2.5 (Spark and Trino race test) |

!!! note "Read the amendment first"
    The text below is the decision as it was taken on 2026-12-11, for Spark 4.2.1 and Delta 4.4.1. Decision 5 no longer applies; decision 2 stays as the operating rule, but its reason changed and Trino is now an exception. What holds today is in the [amendment](#amendment-2026-12-15).

## Context

The stack has to offer a Databricks-like workflow: notebooks, pipelines, SQL and benchmark jobs that all talk to one Spark cluster and share Delta tables. Three constraints shape the design:

- **Many clients, one cluster.** Notebooks, Airflow jobs and the benchmark harness should not each bring a Spark distribution and a JVM.
- **Delta on S3 serializes commits only inside one driver JVM.** Delta's S3 log store has no cross-process coordination. Two Spark drivers that write the same table at the same time can lose a commit. *(True for Delta 4.4; Delta 4.5 with conditional writes changes it, see the amendment.)*
- **The cluster is small.** A shared driver has a fixed heap. One client that loads too much data into it affects every session.

## Decision

1. **Spark with Delta Lake, clients on Spark Connect.** Clients use the thin `pyspark-client` package and talk to `sc://spark-connect:15002`. The Spark cluster is a standalone master with workers; the Spark Connect server is the session driver, running with dynamic allocation (shuffle tracking, `minExecutors=0`) so idle executors are released and the first query waits for new ones.
2. **Shared Delta tables have one writer: the Spark Connect server.** *(Still the operating rule; its reason changed on 2026-12-15, and for Trino it was relaxed the same day after a race test, see the amendment.)* Notebooks, pipelines, Airflow jobs and benchmark result writes go through Spark Connect. Any other writer (a second Spark driver, Trino, a benchmark engine) may write a shared table only when nothing else writes that table at the same time.
3. **The server refuses uploads above 64 MiB.** `spark.sql.session.localRelationSizeLimit` makes the server reject a local relation (`createDataFrame` from pandas or a list, `VALUES` with client data) larger than 64 MiB with `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, before anything is loaded.
4. **Python clients use SQL for Delta.** Delta Connect (the `DeltaTable` Python API over Spark Connect) is not adopted. `MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM` and `VERSION AS OF` are SQL. The reason is dependency resolution: `delta-spark` on PyPI requires the full `pyspark` distribution, which installs the same import package as `pyspark-client`, so the two cannot be locked together. The `DeltaTable` API is in the backlog.
5. **Spark stays one minor version behind the newest.** *(Superseded on 2026-12-15: the stack runs Spark 4.3.0.)* The newest Spark minor is released, but Delta has no stable release for it yet (only a release candidate) and the Unity Catalog connector needs that Delta release. The move is in the backlog.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Each client runs its own Spark session (classic `pyspark`) | Many drivers write the same tables, which Delta's S3 log store cannot serialize, and every client needs a JVM and the cluster's jars |
| Spark one minor ahead | No stable Delta release supported it on 2026-12-11 (adopted on 2026-12-15, see the amendment) |
| Delta Connect now | Dependency conflict between `delta-spark` and `pyspark-client`; SQL covers the operations the stack needs |
| Raising the upload limit or the driver heap | The heap is shared by every session, so the guard protects all of them. A larger driver heap, which would allow a higher limit, is in the backlog until memory allows it |

## Consequences

Positive:

- One JVM serializes every Delta commit on shared tables, so there is no lost update from concurrent drivers. (With Delta 4.5 the object store does it; see the amendment.)
- Clients are small: `pyspark-client` plus the client's own Python.
- Dynamic allocation returns worker memory when nobody queries.

Negative:

- **Spark Connect is a single point of failure.** A driver out-of-memory error restarts the container (`ExitOnOutOfMemoryError`), and every session then gets `SESSION_NOT_FOUND`.
- **The first query after idle is slower**, because executors start on demand. The History Server shows the Connect application only after its first 10 MB event-log roll.
- **Local data is limited.** An upload costs about eight times its size in driver heap while it is loaded: 96 MB worked on a fresh driver and killed one that had served the test suite. Millions of narrow rows can still exhaust the heap below 64 MiB. A client can raise the limit for its own session, so the guard protects against accidents and is not a security boundary. Bigger data goes through S3 and Parquet. See [Known limitations](../reference/known-limitations.md#local-data).
- **Restart `spark-connect` after restarting `spark-master`.** The Spark Connect driver is a long-lived application of the master; see the [Spark service page](../services/spark.md).
- Python UDFs need the client and the server to use the same Python minor (ADR-011).
- Writers other than Spark Connect need care: the rule above is an operating rule, not a technical block.

## Amendment 2026-12-15 (task 2.6): Spark 4.3.0, Delta 4.5.0 and conditional commits {#amendment-2026-12-15}

### What changes for you

- The stack runs **Spark 4.3.0 and Delta 4.5.0** (it ran 4.2.1 and 4.4.1). The versions are in `versions.env`.
- **Among Spark drivers, Spark Connect stays the one writer of shared tables; that is the operating rule.** What changes is the protection when a second Spark driver writes anyway: its commit collides, the object store refuses it, and Delta retries it, instead of losing a commit. Between two Spark drivers only concurrent appends were tested, not concurrent `UPDATE`, `MERGE` or `OPTIMIZE`.
- **Trino may write a shared table that Spark also writes (see the note of 2026-12-15 below). It is the only exception: every other writer (a second Spark driver, deltalake, polars, DuckDB and the other benchmark engines, any engine without conditional writes) writes a shared table only when nothing else writes it.** Trino 484 also commits with S3 conditional writes (`delta.s3.transaction-log-conditional-writes.enabled`, true by default), and its documentation calls that compatible with other engines that do the same. This amendment first kept the rule as a precaution because no race between Spark and Trino had been tested; the test has since been done. Never turn that Trino property off: without it, a collision with another engine is not detected. The `delta` catalog sets it explicitly and leaves `delta.enable-non-concurrent-writes` at its default (false), so turning it off makes Trino refuse to write.
- **Never let Delta 4.5 and an older Delta writer that uses the single-driver store write the same table.** Delta's 4.5 release notes forbid running clients that commit with the conditional write next to older single-driver writers. In this stack that means: do not run a second stack, or an older FlumenData image, against the same `DATA_DIR`. **Before an upgrade or a rollback between Delta 4.4 and 4.5, stop every writer** (`just down`, and any other client that writes), so that a 4.5 writer and an older single-driver writer never write the same table.
- Existing tables keep working. Delta 4.5.0 enables no new table feature by default (checks below).
- **Delta 4.5 behaviour changes to know** (from its [release notes](https://github.com/delta-io/delta/releases/tag/v4.5.0); read them for the exact wording): invalid `CHECK` constraints now fail; `CREATE TABLE` over an existing path fails if the column order differs; `CREATE OR REPLACE TABLE` keeps the existing comments.
- **`REORG TABLE ... APPLY (PURGE)` works.** It failed on the cluster with 4.4.1 and works since 4.5.0. It rewrites the files that carry deletion vectors; run `VACUUM` afterwards to delete the old files.

### Why the reason behind decision 2 changes

Delta 4.4 committed to S3 with `S3SingleDriverLogStore`, which orders commits only inside one JVM. Delta 4.5 can commit with `io.delta.storage.S3LogStore` instead: each commit file is created with a conditional PUT (`If-None-Match: *`), and the object store refuses the second writer of the same version with HTTP 412. This works only if the object store really enforces the condition. Delta checks that the S3A client can do the conditional create, not that the store enforces it, and a store that accepts the header and ignores it would lose commits silently. Only `tests/test_01_storage.py` detects a store that ignores the condition, so run it after any change of object store or of `RUSTFS_IMAGE`, and before another S3-compatible endpoint is used.

RustFS 1.0.7 enforces it. This was measured before the change (400 rounds of single `PUT` and 60 rounds of `CompleteMultipartUpload` with 32 writers on the same new key: exactly one success per round, and the stored object was the winner's; the same again after a RustFS restart, with 100 rounds of `PUT` and 20 of multipart). Two separate Spark drivers, the Connect server and a local-mode `spark-submit`, each appended 30 single-row commits to one path-based table at the same time: all 60 commits and rows were there, with versions 0 to 60 contiguous. The log of the second driver shows three commits (versions 2, 8 and 21) that the store refused and Delta retried, so the collisions did happen and were handled. The test ran once, as a session of the task, and is not part of `just test`; the permanent tests are listed below.

The class is **set explicitly** in `conf/spark/spark-defaults.conf` (`spark.delta.logStore.s3a.impl=io.delta.storage.S3LogStore`). Left to itself, Delta picks the log store from the capabilities of the S3A client, and when it does not detect them it logs a warning and falls back to the single-driver store, which is safe for one driver only. With the explicit class, a client that cannot do the conditional write, or a store that rejects the request, makes the commit fail instead; a store that ignores the condition is caught only by `tests/test_01_storage.py`.

### Why decision 5 goes away

Delta 4.5.0 supports Spark 4.3, and its Unity Catalog client is 0.8.0, so the reason to stay one minor behind no longer exists. The pins are in `versions.env`; the version constraints of the new pair are in the [compatibility matrix](../reference/compatibility.md).

### What still holds

- Decisions 1, 3 and 4 are unchanged.
- **Decision 2 is still the operating rule: Spark Connect is the main writer of shared tables.** Notebooks, pipelines, Airflow jobs and benchmark result writes go through it. The conditional commits are the protection if a second Spark driver writes anyway, not a license to do it.
- Spark Connect remains a single point of failure with a shared heap (consequences above).
- The rule of decision 2 stays for every writer other than Spark Connect and Trino, because only that pair was tested. For Trino it changed on the same day: see the note below.

### Note 2026-12-15: Spark and Trino writing one table {#note-spark-trino}

The precaution above (Trino writes a shared table only while nothing else writes it) was kept until the race was tested. It was tested the same day, with Spark 4.3.0, Delta 4.5.0, Trino 484 and RustFS 1.0.7, and **the rule for Trino is relaxed**: Spark Connect stays the main writer of shared tables (decision 2 is kept), and Trino may write a table that Spark also writes. The text of the rule, for readers, is in [Apache Spark](../services/spark.md#two-rules).

Evidence:

- **Method.** Several Spark Connect sessions (of the one Connect driver) and several Trino connections wrote the same tables at once, in rounds that start together and in free-running floods of 90 to 150 seconds, with up to ten writers. Each table was checked three ways: Spark, Trino and a direct read of the Parquet files by replaying every commit of the log from version 0. The checks were ids of successful writes missing or duplicated, ids of failed writes present, row counts, gaps in the log and the engine of each commit.
- **Appends.** About 6,000 append commits on the verified tables, none lost, none duplicated, no gap in the log. All of them were plain `INSERT ... VALUES`; an `INSERT` that reads the table it writes was not tested. On these tables RustFS refused at least 234 commit files with HTTP 412 (about 330 in all the tests), and every refused commit was retried and landed at a later version. With exactly one Spark and one Trino writer per table, the 44 refusals could only be Spark against Trino. There were no "Unknown outcome" errors.
- **`UPDATE`, `DELETE` and `MERGE`.** They can fail with a conflict error when they collide, and nothing fails silently: the final state always matched the statements that succeeded. Conflicts are per file, so changing different rows of the same files does not avoid them. In each test with rounds that start together, 15 or 16 of 90 Spark statements succeeded. In the free-running case none of 36 did, although three Spark writers kept trying for 90 seconds against three Trino writers. Retrying is not enough next to Trino writers that do not pause: pause them.
- **Maintenance.** `OPTIMIZE` from either engine every round while four sessions appended, and checkpoints written alternately by Spark and Trino, left every reader in agreement.
- **Table features.** Deletion vectors, column mapping and the change data feed worked from both engines, one engine at a time; concurrent writes to such tables were not tested. Trino refuses to write a table with row tracking (nothing is written), and Trino never changed a table's protocol.

How sure this is: strong for concurrent appends, logical conflicts, `OPTIMIZE` and checkpoints between Spark Connect sessions and Trino on one RustFS node. Not covered: a second Spark driver next to Trino, network faults or restarts during a commit (so the "Unknown outcome" path was not exercised), partitioned or large tables, concurrent writes to tables with deletion vectors, column mapping or the change data feed, `VACUUM`, `RESTORE`, `REORG` and `ALTER` during writes, a soak test, and any other object store. Most configurations ran once. **Outside what was tested, keep one writer at a time:** run `VACUUM`, `RESTORE`, `REORG` and `ALTER` (schema or property changes, not Trino's `ALTER TABLE ... EXECUTE optimize`, which was tested) only while nothing else writes the table, and let every writer other than Spark Connect and Trino write a table only when nothing else writes it. Repeat the test when Spark, Delta, Trino or RustFS changes. It ran on 2026-12-15, in four stack sessions of task 2.5, and is not part of `just test`; bringing it into the repository is in the backlog.

### Checks behind the change

- `tests/test_01_storage.py`: a conditional `PUT` and a conditional `CompleteMultipartUpload` on an existing key get 412 and leave the first object unchanged; 8 writers race for the same new key over 25 rounds, with exactly one winner per round. It runs in every `just test`.
- `tests/test_03_delta.py`: it checks that a real commit was written by the conditional log store, and `REORG TABLE ... APPLY (PURGE)` rewrites a file that has a deletion vector.
- Tables created by 4.2.1 and 4.4.1 (plain, partitioned with update and delete, with deletion vectors, with 12 commits and checkpoints) were read by Spark 4.3.0 and by Trino, time-travelled into a 4.4.1 commit, and written by 4.5.0 (insert, update, delete, `OPTIMIZE`); both engines still read them. Tables created by 4.5.0 are read by Spark and Trino, and a Trino insert was visible to Spark.
- Rollback: Delta 4.4.1 read every table that 4.5.0 wrote or created and inserted into one. Tables created by 4.5.0 have protocol reader 1 and writer 2, or reader 3 and writer 7 with `deletionVectors` when deletion vectors are on. After going back to 4.2.1 and 4.4.1, do not run the two versions together (stop every writer first, as above).

## Implementation

- `images/spark/`: the image (Delta jars, `hadoop-aws` equal to the bundled Hadoop and checked at build time, the Hive client, CPython from ADR-011, a non-root runtime user).
- `conf/spark/spark-defaults.conf`: Delta extension and catalog, `spark.delta.logStore.s3a.impl`, dynamic allocation, `spark.sql.session.localRelationSizeLimit`, memory caps, event-log rolling, `spark.authenticate`.
- `compose/spark.yaml`: master, workers, `spark-connect` and `spark-history`; `images/spark/entrypoint.sh` adds the RPC secret at start.
- `tests/test_01_storage.py`, `tests/test_03_delta.py`, `tests/test_90_large_data.py`: the conditional-write checks, Delta create, insert, update, time travel, `REORG`, the log store setting, and the oversized-upload test.
- Version constraints (Delta, Hadoop, AWS SDK, Python) are in the [compatibility matrix](../reference/compatibility.md).

## References

- Spark Connect overview: <https://spark.apache.org/docs/latest/spark-connect-overview.html>
- Delta Lake storage configuration (S3 log store): <https://docs.delta.io/latest/delta-storage.html>
- [Plan, section 3 and task 1.7](../roadmap/v2-plan.md)
- [Compatibility matrix](../reference/compatibility.md)
- [Service page: Spark](../services/spark.md)
