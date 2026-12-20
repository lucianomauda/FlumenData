# Known limitations

Behaviours of the stack that can surprise you, with the reason and what to do about each. The first two items can interrupt work or leave files behind, and the pipelines item can leave a table stale or empty without an error.

| Limitation | Affects | Short answer |
|---|---|---|
| [Local data through Spark Connect](#local-data) | `createDataFrame` and `VALUES` above 64 MiB; very many narrow rows | Load bigger data through S3 and Parquet |
| [Databases with an explicit `LOCATION`](#explicit-location) | Drop, rename and re-create of managed tables | Create databases without `LOCATION`, or use external tables |
| [Tables created before task 1.7](#pre-1-7-tables) | Rename and `TRUNCATE` | Copy the table, or accept that it can be neither renamed nor truncated |
| [`just test` on a busy stack](#busy-stack-tests) | Other people's Spark sessions | Run on an idle stack, or with `-m "not large"` |
| [Pipelines that transform an upstream dataset (SPARK-62332)](#pipelines-dependency) | Declarative Pipelines reruns on Spark 4.2.x and 4.3.0 | Use `select` instead of `withColumn`, and keep `withColumnRenamed`, `na.*`, `to`, `withWatermark` and similar calls out of flows that read another dataset of the pipeline |
| [Findings in the tests image](#tests-image-findings) | Vulnerability scan | Accepted, with conditions |
| [Findings in the JupyterLab image](#jupyterlab-image-findings) | Vulnerability scan | Accepted, with conditions; do not clone untrusted repositories |
| [Superset: the row-number column and the maps](#superset-display) | The SQL Lab result table and charts on a map | Cosmetic: the data is not affected; nothing to do |
| [Findings in the Superset image](#superset-image-findings) | Vulnerability scan | Accepted, with conditions; keep the guards of Superset and add no results backend or special connection kinds |
| [Findings in the Airflow image](#airflow-image-findings) | Vulnerability scan | Accepted, with conditions; keep the login guard, the sealed container and the DAGs you trust |
| [Unity Catalog (experimental)](#unity-catalog) | Profile `uc` | Off by default; Spark only, not seen by Trino or Superset, grants not enforced in storage |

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

## Behind the gateway {#gateway}

Behaviours of the Caddy gateway (profile `gateway`, [Remote access](../getting-started/remote-access.md#gateway)).

- **The Spark UIs work through the gateway only.** In gateway mode every Spark role writes its links under the relative `/spark` (`spark.ui.reverseProxyUrl`), which only the gateway serves. The master UI reached directly (loopback port 8080) or through an SSH tunnel renders without styles and its links answer 404. Use `https://<PUBLIC_HOST>:8443/spark/` in this mode. The History Server is served under `/history/` and is not affected.
- **No lockout on the gateway user, and a wrong password costs CPU.** Caddy's basic authentication has no login throttle. The password (`GATEWAY_PASSWORD`) is long and random; do not replace it with a short one. Each wrong password costs one bcrypt check (cost 10); the `caddy` CPU limit (`GATEWAY_CPUS`, default 1) bounds the effect to a slower gateway.
- **JupyterLab has no login throttle** either (port 8447 and port 8888). Keep its password random or a long passphrase (`just jupyter-password` requires 16 characters or more).
- **Superset, Airflow and the Spark UIs share one browser origin** (`https://<PUBLIC_HOST>:8443`), so a script in one of them can act with your session in the others. JupyterLab, Trino and the RustFS console have origins of their own. Accepted risk, recorded in [ADR-008](../adr/0008-remote-access.md).
- **Clients type `PUBLIC_HOST`.** The gateway does not rewrite the `Host` header, and Superset and Airflow accept only `localhost`, an IP address or `PUBLIC_HOST` (a 400 otherwise). The certificate names `localhost`, `gateway` and `PUBLIC_HOST`; `127.0.0.1` is not a name of it.
- **Port 443 is untested.** `GATEWAY_PORT=443` changes only the host side of the mapping (the container keeps 8443), and it was not tried.
- **The Docker network is as trusted as before.** The gateway authenticates what comes from the LAN. A container on the client network still reaches Spark Connect and Trino without a token and with any Trino user name.

## Accepted findings in the tests image {#tests-image-findings}

The vulnerability scan of the `tests` image reports Debian packages that have no fix yet (`mount` and `nsenter` from util-linux, `infocmp` from ncurses, SQLite, systemd libraries, Perl, and others). They are accepted under hard condition **H7**: the image runs only on demand and only through its Compose service `tests` (`just test`, its documented Compose equivalent, or the quickstart client exactly as written, never with extra `run` flags such as `-p`, `-v`, `--user`, `--cap-add`, `--privileged` or `--network`), with interactive sessions running only the operator's own code, as a non-root user, on the client network only, with no published port, a read-only root filesystem, no capabilities and `no-new-privileges`, and it starts none of the affected tools. The exceptions are scoped to that image. Publishing a port, mounting the Docker socket, adding a capability or running it as root reopens them. The accepted-risk table, with the identifiers and the recheck date, is on the [compatibility page](compatibility.md).

## Accepted findings in the JupyterLab image {#jupyterlab-image-findings}

The vulnerability scan of the `jupyter` image reports Debian packages that have no fix yet: the same ones as the tests image (util-linux, ncurses, SQLite, systemd libraries, Perl, acl, dpkg) plus `git`, `libcurl` and `libexpat`, which the image installs for jupyterlab-git and the terminal. They are accepted under hard condition **H8**: the port is published only because every request needs the password; the container runs as the host user (never root) on the client network only, with a read-only root filesystem, no capabilities and `no-new-privileges`; and the image has no setuid file. The exceptions are scoped to that image. Adding a capability, mounting the Docker socket or running as root reopens them.

What this asks of you, because notebook and terminal code runs with the permissions of the container:

- **Do not clone untrusted repositories into JupyterLab, and do not merge, pull or `git fast-import` content you do not trust.** The `git` findings are reachable only that way: `git clone --recurse-submodules` from an attacker's server (CVE-2026-111760), merging or pulling attacker content (CVE-2026-105437), `git fast-import` of attacker data (CVE-2026-114466).
- Do not feed untrusted input (databases, archives) to `sqlite3`, Perl or `infocmp`, and do not parse untrusted XML (Python's `xml` modules use CPython's own copy of expat, which has the same CVEs).

The worst realistic outcome is the same as for a logged-in notebook user: code running in the container (1 GiB memory limit) with the workload S3 key (read-write on the lakehouse) and the ability to run jobs on the cluster through Spark Connect. The accepted-risk table is on the [compatibility page](compatibility.md).

## Superset: the row-number column and the maps {#superset-display}

Two things in the Superset interface look broken and are not, or are not worth fixing:

- **The row-number column of the SQL Lab result table is empty.** The table fills that column by evaluating a string in the browser, and Superset's Content-Security-Policy does not allow that (`script-src` without `unsafe-eval`, which is also Superset's own default policy). The rows and values are not affected. FlumenData keeps the policy because it is also what stops the browser from loading anything from outside the Superset server.
- **Maps have no background tiles.** The policy lets the browser load images, scripts and fonts only from the Superset server itself, so the map services that Superset normally uses for backgrounds (Mapbox, OpenStreetMap, Carto) are not reached, and neither is the usage-statistics pixel that Superset would send to its vendor. Charts that draw on a map show their data over a blank background. Superset itself never calls out, and nothing is downloaded at run time. Allowing a tile service means changing `TALISMAN_CONFIG` in `conf/superset/superset_config.py`, which opens the browser to that third party.

## Accepted findings in the Superset image {#superset-image-findings}

The vulnerability scan of the `superset` image (Debian 12, the base of the upstream image) reports packages that have no fix yet in Debian 12: the MIT Kerberos libraries, `curl`, SQLite, zlib, OpenLDAP, ncurses, systemd libraries, `dpkg`, `acl`, `gzip` and `perl-base`, and a few Python packages that Superset 6.1.0 does not allow to move (`msgpack`, `pyarrow`, and the copies of `wheel` and `jaraco.context` inside `setuptools`). Some wheels also carry their own copies of libraries that the scanner cannot see: the PostgreSQL driver (libpq, OpenSSL, Kerberos, OpenLDAP), `apsw` (SQLite) and `pyarrow` (libcurl, OpenSSL). They are accepted under hard condition **H9**, which says the code behind each finding is not reached while Superset is run as shipped. The exceptions are scoped to that image, and the full table with the identifiers and the reason for each row is on the [compatibility page](compatibility.md#accepted-trivy-findings-in-the-built-images).

What this asks of you, in plain words, because adding any of it brings code into use that the findings assume is idle:

- **Keep every request authenticated.** Superset is published on `BIND_ADDRESS` only because no page works without a login. Do not make dashboards public, and keep self-registration off.
- **Keep the guards of the connections.** Do not turn off `PREVENT_UNSAFE_DB_CONNECTIONS` (it keeps users from pointing a connection at a SQLite file), and leave file upload off.
- **Add only the connection kinds that exist.** The provisioned Trino connection and the PostgreSQL metadata database are all it uses. Do not add connections that run on `apsw` (Google Sheets `gsheets://`, `shillelagh+safe://`, `metricflow://`): they use a SQLite copy that no row covers.
- **Add no results backend and no Redis.** Superset's caches stay in memory, and that is why the `msgpack` and `pyarrow` findings never see data from outside the process.
- **Do not configure Kerberos, LDAP, SAML or OAuth.** The findings in the Kerberos and LDAP libraries assume nobody negotiates them.
- **Keep the proxy-header setting off** (`ENABLE_PROXY_FIX`): it would trust the header from every container. Gateway mode (`just gateway-on`) uses a narrower rule instead, a `ProxyFix` that applies only to requests whose TCP peer is the gateway's fixed address, and Superset publishes no port there.
- **Do not run the container as root, add a capability, or mount the Docker socket.**

The image has no compiler, no `pip`, no `uv` and no `-dev` package, and the build fails if a setuid file or the `dpkg-source` script is left in it, so there is nothing for you to remove.

## Accepted findings in the Airflow image {#airflow-image-findings}

The vulnerability scan of the `airflow` image (Debian 13, the base that Apache publishes) reports 45 HIGH findings (on 2026-12-19; it was 43 on 2026-12-16, before the vulnerability database added two SQLite FTS5 findings), none CRITICAL, in 18 Debian packages that have no fix yet: the MIT Kerberos libraries, util-linux, ncurses, SQLite, systemd libraries, acl, dpkg, expat, `gpgv`, `perl-base` and a few more. The build already removes 85 packages that nothing here needs (`git`, `curl`, `wget`, OpenSSH, `sudo`, the Docker CLI, GnuPG, the database clients, compilers and headers), which took the first scan from 516 findings to these. They are accepted under hard condition **H10**: the port is published only because every request needs the login; the container runs as uid 50000 (never root) on the client network and on `internal` (shared only with `docker-socket-proxy`), with a read-only root filesystem, no capabilities, `no-new-privileges` and no Docker socket; and the image has no pip, no uv and no setuid file. The exceptions are scoped to that image, and the full table with the identifiers and the reason for each row is on the [compatibility page](compatibility.md#accepted-trivy-findings-in-the-built-images).

What this asks of you:

- **Keep every request authenticated, and keep the login guard.** Airflow is published on `BIND_ADDRESS` only because no page works without a login. Do not switch to the default login of Airflow 3 (it keeps passwords in plain text), do not add an anonymous role, and do not edit `conf/airflow/flumendata_auth.py`: the service refuses to start without it.
- **Whoever can add a DAG is an administrator.** A DAG is code with the rights of the service and the environment of the container (the database password, the Fernet key). Do not feed untrusted input (SQLite databases, XML, archives) to code in a DAG: the findings in SQLite and expat assume nobody does.
- **Keep the container sealed.** Do not run it as root, add a capability, publish another port or mount the Docker socket.
- **Do not configure Kerberos, LDAP or OAuth.** The findings in the Kerberos libraries assume nobody negotiates them.
- **Keep the proxy-header setting off** while port 8085 is published; only the gateway may be that proxy, and gateway mode (`just gateway-on`) turns it on and removes the port together.
- **Read the security advisories of Airflow by hand.** The scan sees Debian packages, not the Python libraries of Airflow and its providers, so a published vulnerability in them shows up only in the Apache Airflow security page (<https://security.apache.org/projects/airflow/>) and in the CVE records, before a new release moves the lock.

## Unity Catalog (experimental) {#unity-catalog}

The `uc` profile is a proof of concept and the Hive Metastore stays the catalog ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)). Within the profile:

- **Trino and Superset do not see it.** `uc` is not a Trino catalog (`Catalog 'uc' not found`), and Superset reads only through Trino. Use Spark Connect.
- **Managed tables are read only through the catalog.** They are catalog-managed Delta tables (reader version 3), and Delta blocks path access to them: registering one in the Hive Metastore from Spark fails with `DELTA_PATH_BASED_ACCESS_TO_CATALOG_MANAGED_TABLE_BLOCKED`, so it cannot be registered there for Trino. Trino's own `register_table` is switched off in this stack, so Trino was not tested on a managed path. To give Trino the data, copy it with `CREATE TABLE spark_catalog... AS SELECT`, or use an external table and register its location in the Hive Metastore. Read that registration through Trino's read-only `delta_ro` catalog and write the table only through `uc`: an external table also commits through `_delta_log/_staged_commits/`, and one writer per table is the rule.
- **Create managed tables without `LOCATION`.** The server chooses the path under `s3://lakehouse/uc/`.
- **Create external tables only under `s3://lakehouse/uc-external/`.** The server refuses a path outside any external location, but it wrongly accepts one under the managed root `s3://lakehouse/uc/`: do not use it.
- **A dropped managed table frees its files about three minutes later**, when the server's cleanup worker runs. An external table's files are never touched.
- **The catalog has no `default` schema**, and `DROP SCHEMA` needs `CASCADE` when the schema has tables.
- **Grants are not enforced in storage.** The server sends only the endpoint (`static-key-vending=endpoint-only`) and Spark keeps its own workload S3 key, so anyone who holds that key reads every object whatever Unity Catalog says.
- **There is no authorization.** The API has no login: only the `cluster` network protects it, it is never published and the gateway never routes it. Turning authorization on needs a stable signing key, tokens for the healthcheck, the bootstrap and Spark, and an external identity provider for per-user tokens; none of it is set up.
- **Findings in the image.** The scan of the `unitycatalog` image reports 8 HIGH findings in jars of the server's own classpath (Jackson, guava, snappy-java), accepted under hard condition **H13**: internal network only, no published port, not routed by the gateway. The table is on the [compatibility page](compatibility.md#accepted-trivy-findings-in-the-built-images). Publishing the port or routing it through the gateway reopens them.
