# Apache Spark

Spark is the compute engine. One image, `flumendata.local/spark:<SPARK_VERSION>`, built by `just build` from `images/spark`, runs every role below. It includes Delta Lake and the S3A connector, and a Python that clients must match (see the [compatibility page](../reference/compatibility.md) for every version). The decisions behind this layout are in [ADR-003](../adr/0003-spark-delta-connect.md) and [ADR-007](../adr/0007-spark-workers.md).

## Roles

| Service | Role | Profile | Port | Published on |
|---|---|---|---|---|
| `spark-master` | Standalone master and its web UI | core | 8080 (`SPARK_MASTER_UI_PORT`) | `LOCAL_BIND_ADDRESS` |
| `spark-worker-1` | Worker with one executor slot | core | none | not published |
| `spark-worker-2` | Second worker | `scale` | none | not published |
| `spark-connect` | The Spark Connect server: the session driver and the entry point for every client | core | 15002 (`SPARK_CONNECT_PORT`) | `LOCAL_BIND_ADDRESS` |
| `spark-history` | History Server | core | 18080 (`SPARK_HISTORY_PORT`) | `LOCAL_BIND_ADDRESS` |

The master UI, Spark Connect and the History Server have no authentication of their own (whoever reaches Spark Connect can run code with the workload's S3 key), so they publish only on `LOCAL_BIND_ADDRESS`, loopback by default. From another machine, use an SSH tunnel ([Remote access](../getting-started/remote-access.md#ssh-tunnel)) or the authenticated TLS gateway (profile `gateway`, `just gateway-on`: [Remote access](../getting-started/remote-access.md#gateway)), which serves the master UI at `/spark/`, the History Server at `/history/` and Spark Connect with a bearer token. Spark RPC (7077), the workers (8081), the driver (7078) and block managers (7079), the application UI (4040) and the master's REST submission server (6066, switched off) are never published. The master UI proxies the worker and application UIs, so they need no port of their own, and its kill buttons are disabled. In gateway mode, Spark's UIs write their links under the relative path `/spark` (`spark.ui.reverseProxyUrl=/spark`, set for the master, the workers and Spark Connect by `images/spark/entrypoint.sh` only when the mode file sets `SPARK_UI_REVERSE_PROXY_URL`), because that is what the gateway serves. The consequence: in that mode the master UI reached directly (`http://localhost:8080` or an SSH tunnel to it) renders without styles and its links answer 404. Use the gateway for it; the History Server is not affected.

Clients connect to `sc://localhost:15002` from the host and to `sc://spark-connect:15002` from containers on the client network. The [quick start](../getting-started/quickstart.md) has a first session. Spark Connect is the only Spark role on both networks: the client network for clients, and the `cluster` network, under the alias `spark-driver`, for the executors, which reach its driver there. A client container has no route to the master, the workers or the driver.

## Startup order

`up --wait` brings the services up in dependency order: PostgreSQL, RustFS and their one-shots; then the Hive Metastore and the master; then worker 1; then Spark Connect, which waits for the master, worker 1, the metastore and `storage-init`. The History Server waits for `storage-init`. Healthchecks report real readiness: the master is `ALIVE`, a worker is registered and `ALIVE` at the master, Spark Connect answers a gRPC request that creates a session, and the History Server answers its REST API.

## Dynamic allocation

Spark Connect starts with no executors. Dynamic allocation with shuffle tracking (`minExecutors=0`) starts them on demand and releases them after 60 seconds idle (120 seconds when they hold cached Delta state or live shuffle data). **The first query after an idle period therefore waits a few seconds for an executor to start**; that is expected, not a fault. Each worker offers exactly one executor of `SPARK_EXECUTOR_MEMORY` and `SPARK_WORKER_CORES` cores; see [Environment variables](../configuration/environment.md) for the sizing rule and example pairs. With `just scale-on`, a second worker is available and a large enough query gets a second executor. What a second worker or more cores per worker buy, measured at three data sizes, is on [Cluster size and data growth](../guides/cluster-size.md).

## Delta commits on S3

A Delta table is a folder of Parquet files plus a log, `_delta_log`, with one numbered file per change (a commit). When two programs write the same table at the same time, both try to create the next number. Up to Delta 4.4 the second one could silently overwrite the first one's file, and that change was lost. Now the object store refuses the second one, and Delta tries again with the next number.

Spark 4.3.0 runs Delta 4.5.0, which commits to `s3a://` with `io.delta.storage.S3LogStore`, set explicitly in `conf/spark/spark-defaults.conf` (`spark.delta.logStore.s3a.impl`). Each commit file is created with a conditional PUT (`If-None-Match: *`) and RustFS refuses the second writer of the same version with HTTP 412. A second Spark driver that writes the same table anyway therefore collides, is refused and retries, instead of losing a commit. Spark Connect stays the main writer of shared tables (the operating rule) and the entry point; nothing about how you connect changes. A conflicting `UPDATE`, `DELETE` or `MERGE` can still end with a concurrency error, and must be run again; what was tested, with Trino as the other writer, is below.

### Two rules to keep {#two-rules}

- **Spark Connect is the main writer of shared tables, and Trino may write a table that Spark also writes.** Both commit with S3 conditional writes: RustFS refuses the second writer of a version, and the loser either retries by itself (appends) or fails with a clear conflict error that you run again (`UPDATE`, `DELETE`, `MERGE`). In tests with both engines at once (appends with up to ten writers, `UPDATE`, `DELETE` and `MERGE` with six, `OPTIMIZE` next to four appending writers), no commit was lost or duplicated. What to expect and do:
    - **Appends** from both engines at once all committed in the tests. Spark appends get slower next to Trino writers that do not pause: a mean of about 5 seconds next to one and 9 to 15 next to four or more, against 2.5 without Trino. The tests used plain `INSERT ... VALUES`; an `INSERT` that reads the table it writes was not tested and may fail with a conflict error.
    - **`UPDATE`, `DELETE` and `MERGE`** can fail with a conflict error (Spark: `DELTA_CONCURRENT_APPEND`; Trino: `Conflicting concurrent writes found`). Run the statement again. Against Trino writers that do not pause, that is not enough: in a 90-second test with three writers of each engine on the same rows, none of the 36 Spark `UPDATE` and `MERGE` statements succeeded. Pause the Trino writes to that table while the Spark statement runs. Conflicts are detected per file, so changing different rows of the same files does not help. In a job, repeat conflict errors only: a task-level retry (such as Airflow's `retries`) repeats every failure, and after an "Unknown outcome" error the write may already be in the table.
    - **Never turn off `delta.s3.transaction-log-conditional-writes.enabled`** in Trino: without it a collision with another engine is not detected.
    - **After an "Unknown outcome" error**, look at `DESCRIBE HISTORY` before you run the write again (see below).
    - **Trino refuses to write a table with row tracking** (`delta.enableRowTracking`). It writes nothing, and Spark carries on.

    This was tested on 2026-12-15 with Spark 4.3.0, Delta 4.5.0, Trino 484 and RustFS 1.0.7, and the test is to be repeated when one of them changes. It did not cover a second Spark driver next to Trino, network faults or restarts during a commit, partitioned or large tables, concurrent writes to tables with deletion vectors, column mapping or the change data feed, and `VACUUM`, `RESTORE`, `REORG` and `ALTER` during writes. **Outside what was tested, keep one writer at a time:** run `VACUUM`, `RESTORE`, `REORG` and `ALTER` (schema or property changes, not Trino's `ALTER TABLE ... EXECUTE optimize`, which was tested) only while nothing else writes the table, and let every writer other than Spark Connect and Trino (a second Spark driver, `deltalake`, polars, DuckDB, the other benchmark engines, any engine without conditional writes) write a table only when nothing else writes it. On partitioned or large tables, and on tables with deletion vectors, column mapping or the change data feed, let only one of Spark and Trino write at a time: the commit works in the same way, so the same behaviour is expected, but it was not tested. Network faults and restarts during a commit were not tested either: that is when an "Unknown outcome" error can appear.

- **Delta 4.5 must never write next to older single-driver writers on the same table**, so do not point an older FlumenData checkout at the same `DATA_DIR`. Before an upgrade or a rollback between Delta 4.4 and 4.5, stop every writer. The reasons, the checks and the rollback results are in the [ADR-003 amendment](../adr/0003-spark-delta-connect.md#amendment-2026-12-15).

### Checks and failure modes

The store must really enforce the condition: Delta checks that the S3A client can do the conditional create, not that the store enforces it, and a store that ignores the header would lose commits silently. Only `tests/test_01_storage.py` detects that, so run it after any change of object store or of `RUSTFS_IMAGE`. `just test -k conditional` runs the three tests that cover it (two against the object store, one that checks that a real commit was written by the conditional log store).

**"Unknown outcome of conditional S3 write"** is a new kind of error. It means the commit may have succeeded, because the store did not answer clearly. Look at `DESCRIBE HISTORY` of the table before you run the write again, or you may write it twice.

`REORG TABLE ... APPLY (PURGE)` works since Delta 4.5.0 (it failed on the cluster with 4.4.1). It rewrites the files that carry deletion vectors; run `VACUUM` afterwards to delete the old files. Delta 4.5 also changed some behaviour (see the [ADR-003 amendment](../adr/0003-spark-delta-connect.md#amendment-2026-12-15)): invalid `CHECK` constraints now fail, `CREATE TABLE` over an existing path fails if the column order differs, and `CREATE OR REPLACE TABLE` keeps comments.

## Spark 4.3 behaviour you may notice

- The master, worker, application and History Server pages are served with a Content-Security-Policy, and actions in the UI need a POST with a CSRF token. The pages answer 200 with the header (checked with `curl`, not in a browser); the kill buttons were already disabled.
- Errors of a Spark Connect session carry SQLSTATE `08003` (they were `HY000`). A client that matches on the state, not on the message, must accept both.
- The other defaults that changed in 4.3 were checked and kept; the list is in `conf/spark/spark-defaults.conf`.

## Event logs and the History Server

Spark Connect writes event logs to `s3a://spark-events/`, rolled in files of at most 10 MB. S3 publishes an object only when its stream closes, so the History Server shows the Spark Connect application only after the **first 10 MB roll** (a few busy queries), not when the application starts; finished or short-lived applications appear sooner. It keeps at most 10 applications in memory and deletes event logs older than 14 days.

## Authentication of Spark RPC

`spark.authenticate=true` in `conf/spark/spark-defaults.conf`. The shared secret is `SPARK_AUTH_SECRET` in `.env`, generated by `just init`. The image's entrypoint writes it into a mode-0600 copy of the configuration on the container's `/tmp` tmpfs and unsets the variable, so it is never on a command line and not in the daemon JVMs' environment (a worker hands it to its executors itself). `docker inspect` still shows it, and the UIs redact it. The History Server does no RPC and runs without a secret. Rotation is described in [Environment variables](../configuration/environment.md).

## Storage on disk

The root filesystem of every Spark container is read-only. Each service has its own named volume at `/opt/spark/work-dir`, the only place it writes besides `/tmp`: logs, the worker directory, and `spark.local.dir` for shuffle and spill files, plus S3A upload buffers, always on disk and never on a tmpfs. `/tmp` is a size-capped tmpfs mounted `exec`, because the JVM extracts native libraries there. The Spark Connect driver's `java.io.tmpdir` is on its work-dir volume, so uploaded artifacts are staged on disk. Finished applications' directories on the workers are cleaned after a day. Volumes survive `just down`; `just clean --data` removes them.

## Memory settings

Standalone mode does not account for off-heap memory, so the configuration bounds it and the container limits (in the [plan](../roadmap/v2-plan.md)) are sized from measurements:

- **Daemon JVMs** (master, workers, History Server): `-XX:+ExitOnOutOfMemoryError`, metaspace, code cache and direct memory capped, and the master and workers see two CPUs, so thread pools do not scale with the host.
- **Driver and executors**: the same exit-on-OOM flag and caps on direct memory, metaspace and code cache. The driver heap is 1280 MB; Python workers spill above 256 MB. `spark.driver.maxResultSize` is 512m: an action whose serialized results exceed it is aborted, and every result passes through the shared driver, so aggregate on the cluster or write big results to S3.
- **`MALLOC_ARENA_MAX=2` on every JVM role.** glibc creates up to eight malloc arenas per core; on a many-CPU host the native memory of Spark Connect and of the workers kept growing across test runs although the JVM's own accounting stayed flat. Two arenas keep it flat.

When a JVM runs out of heap it exits and Docker restarts the container. That is the safe failure, and for Spark Connect it ends every session (see the first item of [Known limitations](../reference/known-limitations.md#local-data)).

## Caching {#caching}

**What to do:** use `df.cache()`. For a table much larger than memory, try `persist(StorageLevel.DISK_ONLY)`, which was the fastest to read in the runs below. Nothing needs to be configured.

`cache()` and the `*_AND_DISK` levels write what does not fit in an executor's storage memory to its local disk, so a cached table larger than memory works, only slower (`MEMORY_ONLY` does not: it recomputes what does not fit). For this to hold on the default 3 GB executor, `conf/spark/spark-defaults.conf` sets `spark.storage.unrollMemoryThreshold` to 262144 (256 KiB; Spark's default is 1 MiB). An executor reads this setting once, when it starts, from the Spark Connect driver's configuration, so a session cannot change it for executors that are running, and an edit of the file needs `docker compose restart spark-connect`.

**The symptom, if you override it or run an older checkout.** Caching a large table with a serialized storage level on an executor of 4 GB or less keeps killing executors: each one exits with code 3 about every 30 seconds and the master starts a new one at once. The job then either goes on without end or aborts with `Task N failed 4 times ... Command exited with code 3`, depending on which tasks happen to be running when each executor dies (both were recorded: a 1 GB executor aborted after 128 s, a 3 GB executor with 120 million rows after 44.5 s, and 150 million rows kept going until a time limit). `just logs` shows only the exit code 3. The line `java.lang.OutOfMemoryError: Java heap space` is in the executor's `stdout` (not `stderr`; checked in the logs of earlier crashed executors): in the master UI, open the worker, then the executor's `stdout` link. In PySpark and Spark Connect, `StorageLevel.MEMORY_AND_DISK` (and `MEMORY_ONLY`, ...) is the **serialized** level; `df.cache()` and `StorageLevel.MEMORY_AND_DISK_DESER` are not, and are not affected.

**Why.** A serialized block is written in chunks of `spark.storage.unrollMemoryThreshold`. A 1 MiB chunk plus its 16-byte header is more than half of a G1 region (1 MiB regions up to a 2 GB heap, 2 MiB at 3-4 GB, 4 MiB from 5 GB), so the JVM treats it as a *humongous* object and gives it a whole region: at 3 GB each chunk costs 2 MiB of heap while Spark counts 1 MiB. The heap is full when Spark believes it holds about 1.4 GiB of its 1.62 GiB storage limit, so Spark never evicts or spills, and the executor dies. With 256 KiB chunks a chunk is never humongous at any heap size.

**Why Spark does not stop by itself.** The tasks that finished on a dead executor are run again without counting as failures (their shuffle output died with it and there is no external shuffle service), so a task reaches `spark.task.maxFailures` only if it happens to be among the two running at four deaths: luck. The master removes an application only after 10 failed executors in a row, but every replacement registers before the counter gets there and resets it. Nothing standard ends the loop; section 12 of the stress-test notebook (`04_stress_test`) keeps a time limit for that reason. If you change the setting, keep it at or below 256 KiB unless every executor has 5 GB or more.

**Measured** (one run each, so differences of a few seconds are within the noise of a single run; Spark 4.3.0, one executor of 3 GB with 2 cores, 150 million rows, the notebook's query; seconds from Delta / filling the cache / from the cache):

| Case | Result |
|---|---|
| serialized, Spark's default 1 MiB | fails: 5 executors lost in 4 minutes, stopped at the 240 s limit |
| serialized, 256 KiB (this default) | 46.7 / 38.2 / 37.7 |
| `cache()` (deserialized) | 49.6 / 38.4 / 34.5, 1.96 GiB spilled to disk, no executor lost |
| `DISK_ONLY` | 50.1 / 38.3 / 28.4, the lowest heap use (peak 1.3 GiB) |

On a 1 GB executor (45 million rows) the 256 KiB setting kept 404 MiB in memory and spilled 202 MiB without losing an executor.

## Local data through Spark Connect

A local relation (`spark.createDataFrame(...)` from pandas or a list, or SQL with `VALUES` built on the client) travels to the Spark Connect driver and is held in its heap. `spark.sql.session.localRelationSizeLimit` is set to 64 MiB, and a larger upload is rejected with `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. Load bigger data through S3 and Parquet. Details, and the narrow-rows case that still exhausts the heap, are in [Known limitations](../reference/known-limitations.md#local-data).

## Configuration and restarts

`conf/spark/` is mounted read-only at `/opt/spark/conf` over the copy in the image, so an edit applies when the service restarts:

```bash
docker compose restart spark-connect
```

Settings that depend on the role or on `.env` (master URL, driver host and ports, executor memory and cores) are in the service commands in `compose/spark.yaml`, which override the file. The files in `conf/` must be world-readable (the containers run as uid 10002); `just init` and `just up` check it. No setting downloads anything at runtime: `spark.jars.packages` and a Maven metastore client are forbidden, and the CI `conf` check enforces it.

**Restart Spark Connect after the master restarts.** A master that restarts forgets its applications, and the Connect driver does not register again by itself. Restarting the master through Compose restarts Spark Connect too; if the master restarted on its own (a crash, `docker restart`), run `docker compose restart spark-connect`. Sessions started before are lost either way.
