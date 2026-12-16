# Known limitations

Behaviours of the phase 1 stack that can surprise you, with the reason and what to do about each. The first two items can interrupt work or leave files behind, and the pipelines item can leave a table stale or empty without an error.

| Limitation | Affects | Short answer |
|---|---|---|
| [Local data through Spark Connect](#local-data) | `createDataFrame` and `VALUES` above 64 MiB; very many narrow rows | Load bigger data through S3 and Parquet |
| [Databases with an explicit `LOCATION`](#explicit-location) | Drop, rename and re-create of managed tables | Create databases without `LOCATION`, or use external tables |
| [Tables created before task 1.7](#pre-1-7-tables) | Rename and `TRUNCATE` | Copy the table, or accept that it can be neither renamed nor truncated |
| [`just test` on a busy stack](#busy-stack-tests) | Other people's Spark sessions | Run on an idle stack, or with `-m "not large"` |
| [Pipelines that transform an upstream dataset (SPARK-62332)](#pipelines-dependency) | Declarative Pipelines reruns on Spark 4.2.x and 4.3.0 | Use `select` instead of `withColumn`, and keep `withColumnRenamed`, `na.*`, `to`, `withWatermark` and similar calls out of flows that read another dataset of the pipeline |
| [Findings in the tests image](#tests-image-findings) | Vulnerability scan | Accepted, with conditions |
| [Findings in the JupyterLab image](#jupyterlab-image-findings) | Vulnerability scan | Accepted, with conditions; do not clone untrusted repositories |

## Local data through Spark Connect {#local-data}

Data that you build in the client (`spark.createDataFrame(pandas_frame)`, a Python list, or SQL with a long `VALUES` list) travels to the Spark Connect driver and is held in its 1280 MB heap, which every session shares. An upload costs about **8 times its size** in heap while it is loaded.

What the stack does:

- `spark.sql.session.localRelationSizeLimit` is 64 MiB. A larger local relation is rejected before anything is loaded, with the error `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, and the driver stays up.
- The limit counts bytes, but the heap cost also grows with rows (about 100 bytes per row). Millions of narrow rows can exhaust the heap while staying under 64 MiB: a single `int64` column of about four million rows, only 32 MB, is enough.
- When the heap runs out, the driver exits (`ExitOnOutOfMemoryError`) and Docker restarts `spark-connect`. **Every session then fails with `SESSION_NOT_FOUND`** and the clients must reconnect.
- A client can raise the limit for its own session (`spark.conf.set("spark.sql.session.localRelationSizeLimit", ...)`). It is a guard against accidents, not a security boundary, and raising it brings the restart above back within reach.

What to do: put bigger data in RustFS and read it from there. Write Parquet or Delta files with any tool that talks to S3 (a job, `rclone`, the console upload) and read them with `spark.read.parquet("s3a://lakehouse/...")`. Results flowing back have a different limit: they pass through the same shared driver, and `spark.driver.maxResultSize` is 512 MiB of serialized results per action, so a larger `collect()`, `toPandas()` or `show()` is aborted. Aggregate on the cluster and bring back only the summary, or write big results to S3 and read them from there.

## Databases with an explicit LOCATION {#explicit-location}

A database created with `CREATE DATABASE name LOCATION 's3a://...'` does not get working managed tables. Spark records the table path as `<database location>/<table>`, while the Hive Metastore picks `<warehouse>/<database>.db/<table>` for the table's directory, and Spark has no way to give a database a separate managed location. In a database **without** an explicit `LOCATION` the two agree and everything works. The metadata transformer was switched off to fix the general case ([ADR-002](../adr/0002-hive-metastore-catalog.md)); this case is a limitation of the Hive release, and three strict `xfail` tests in `tests/test_04_catalog.py` pin it.

In such a database:

| Operation on a managed table | What happens |
|---|---|
| `DROP TABLE` | The table disappears from the catalog, but its files stay in the bucket |
| `ALTER TABLE ... RENAME TO` | The renamed table reads as empty; the data files are not deleted and stay under the old path |
| `CREATE TABLE` again with a dropped name | Blocked by the leftover files: Delta fails with `DELTA_CREATE_TABLE_WITH_NON_EMPTY_LOCATION`, Parquet with `LOCATION_ALREADY_EXISTS` |

Creating, reading, inserting, updating, deleting, `OPTIMIZE` and `VACUUM` work normally.

### Workarounds

- **Create databases without `LOCATION`.** `CREATE DATABASE sales` places its tables under `s3a://lakehouse/warehouse/sales.db/`, and drop, rename and re-create all work.
- **Or use external tables** with an explicit table location: `CREATE TABLE sales.orders USING delta LOCATION 's3a://lakehouse/sales/orders'`. An external table is never moved or deleted by the catalog. `DROP TABLE` removes only the registration, so to start over you delete the files yourself, as below.

### Recovering a blocked re-CREATE

The leftover files are at `<database location>/<table>/`. Find the database location in a Spark session (`DESCRIBE DATABASE sales`), then delete everything under that path with S3 tooling and the workload key. The commands below run the pinned `S3_CLI_IMAGE` (rclone) on the client network, read the workload credentials from `.env` into environment variables (no config file) and need the stack to be up. Replace `lakehouse/sales/orders/` with your bucket and path.

```bash
export RCLONE_CONFIG_FD_ACCESS_KEY_ID="$(sed -n 's/^S3_ACCESS_KEY=//p' .env)"
export RCLONE_CONFIG_FD_SECRET_ACCESS_KEY="$(sed -n 's/^S3_SECRET_KEY=//p' .env)"
fd_rclone() {
  docker run --rm --user 65534:65534 --network flumendata_net \
    -e RCLONE_CONFIG_FD_TYPE=s3 -e RCLONE_CONFIG_FD_PROVIDER=Other \
    -e RCLONE_CONFIG_FD_ENDPOINT=http://rustfs:9000 -e RCLONE_CONFIG_FD_NO_CHECK_BUCKET=true \
    -e RCLONE_CONFIG_FD_ACCESS_KEY_ID -e RCLONE_CONFIG_FD_SECRET_ACCESS_KEY \
    "$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)" "$@"
}
fd_rclone lsf -R fd:lakehouse/sales/orders/
fd_rclone delete --dry-run fd:lakehouse/sales/orders/
```

List first (`lsf`), then run `delete --dry-run` and check that every file it names is one you mean to remove: `delete` has no undo, and the workload key can delete objects in any bucket of `S3_BUCKETS`. Run the next block in the same shell, only after checking the output above:

```bash
fd_rclone delete fd:lakehouse/sales/orders/
unset RCLONE_CONFIG_FD_ACCESS_KEY_ID RCLONE_CONFIG_FD_SECRET_ACCESS_KEY; unset -f fd_rclone
```

The last line removes the credentials from your shell. Afterwards, `CREATE TABLE` with the same name works again. The RustFS console, signed in as root, can delete the same objects by hand.

## Tables created before task 1.7 {#pre-1-7-tables}

Before the metadata transformer was switched off (task 1.7), the metastore stored Spark's managed tables as external ones. Such a table refuses `ALTER TABLE ... RENAME TO` with the error "New location ... already exists", and keeps all its data when it does. It also refuses `TRUNCATE TABLE` (`CANNOT_TRUNCATE_EXTERNAL_TABLE`). A stack created from this release on has no such tables; you only meet them in a metastore that was restored from an older install, for example one of a 1.x installation ([Upgrading from 1.x](../getting-started/upgrade-from-1x.md)). To rename one, create the new table with `CREATE TABLE ... AS SELECT` and drop the old one.

## Running the tests on a busy stack {#busy-stack-tests}

`just test` runs against the stack that is up. Its `large` module (`tests/test_90_large_data.py`) moves tens to hundreds of MB through the shared Spark Connect driver, uploads a payload close to the limit and lets the driver reach most of its heap; it also caches about 2.9 GB, which fills the storage memory of the executor that every session shares. On a stack that people are using, that can slow their queries down or, in the worst case, restart the driver and end their sessions.

Run `just test` on an idle stack. If the stack is in use, skip the module:

```bash
just test -m "not large"
```

The suite creates objects only under the `fdsmoke/` prefix and in databases named `fdsmoke_*`, and removes them, so it does not touch your data. See [Testing and CI](../development/testing.md).

## Pipelines that transform an upstream dataset (SPARK-62332) {#pipelines-dependency}

In Spark Declarative Pipelines (the `just pipeline-run` example), a flow that reads another dataset of the same pipeline and then applies calls such as `withColumn`, `withColumnRenamed`, any `na.*` method, `to` or `withWatermark` (among others) loses its dependency on that dataset when the pipeline runs again. The downstream table can then end up stale or empty, **and no error is raised**; a dry run does not show it. The issue is [SPARK-62332](https://issues.apache.org/jira/browse/SPARK-62332), open on 2026-12-15, and it affects Spark 4.2.x and 4.3.0.

The medallion example in `pipelines/` does call `withColumn` (`pipelines/medallion/transformations/bronze.py`), but only on local data built with `createDataFrame`, never on another dataset of the pipeline, so it is not affected. If you write your own pipeline, use `select` instead of `withColumn` (the workaround given in the issue) and keep the other calls out of flows that read from another dataset of the pipeline until the issue is fixed. If you cannot avoid one, check the downstream table after a rerun.

## Accepted findings in the tests image {#tests-image-findings}

The vulnerability scan of the `tests` image reports Debian packages that have no fix yet (`mount` and `nsenter` from util-linux, `infocmp` from ncurses, SQLite, systemd libraries, Perl, and others). They are accepted under hard condition **H7**: the image runs only on demand and only through its Compose service `tests` (`just test`, its documented Compose equivalent, or the quickstart client exactly as written, never with extra `run` flags such as `-p`, `-v`, `--user`, `--cap-add`, `--privileged` or `--network`), with interactive sessions running only the operator's own code, as a non-root user, on the client network only, with no published port, a read-only root filesystem, no capabilities and `no-new-privileges`, and it starts none of the affected tools. The exceptions are scoped to that image. Publishing a port, mounting the Docker socket, adding a capability or running it as root reopens them. The accepted-risk table, with the identifiers and the recheck date, is on the [compatibility page](compatibility.md).

## Accepted findings in the JupyterLab image {#jupyterlab-image-findings}

The vulnerability scan of the `jupyter` image reports Debian packages that have no fix yet: the same ones as the tests image (util-linux, ncurses, SQLite, systemd libraries, Perl, acl, dpkg) plus `git`, `libcurl` and `libexpat`, which the image installs for jupyterlab-git and the terminal. They are accepted under hard condition **H8**: the port is published only because every request needs the password; the container runs as the host user (never root) on the client network only, with a read-only root filesystem, no capabilities and `no-new-privileges`; and the image has no setuid file. The exceptions are scoped to that image. Adding a capability, mounting the Docker socket or running as root reopens them.

What this asks of you, because notebook and terminal code runs with the permissions of the container:

- **Do not clone untrusted repositories into JupyterLab, and do not merge, pull or `git fast-import` content you do not trust.** The `git` findings are reachable only that way: `git clone --recurse-submodules` from an attacker's server (CVE-2026-111760), merging or pulling attacker content (CVE-2026-105437), `git fast-import` of attacker data (CVE-2026-114466).
- Do not feed untrusted input (databases, archives) to `sqlite3`, Perl or `infocmp`, and do not parse untrusted XML (Python's `xml` modules use CPython's own copy of expat, which has the same CVEs).

The worst realistic outcome is the same as for a logged-in notebook user: code running in the container (1 GiB memory limit) with the workload S3 key (read-write on the lakehouse) and the ability to run jobs on the cluster through Spark Connect. The accepted-risk table is on the [compatibility page](compatibility.md).
