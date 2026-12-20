# Trino

Trino is the SQL engine over the lakehouse. It reads the Delta tables that Spark creates, through the same Hive Metastore and the same RustFS storage, so a table made in a notebook can be queried from a SQL client with no copy. Superset ([Superset](superset.md)) reads the lakehouse through it. The image is the upstream Trino image, pinned in `versions.env` as `TRINO_IMAGE` (version 484, see the [compatibility page](../reference/compatibility.md)); everything specific to FlumenData is configuration under `conf/trino/`.

## Starting it {#starting}

```bash
just up sql
```

`sql` adds Trino to the core. `just up bi` starts it too, because Superset needs it, so you never have to name both profiles. Trino starts after the Hive Metastore and the storage one-shot are ready and can take a minute or more to answer after it is created.

| Aspect | Value |
|---|---|
| Port | 8082 (`TRINO_PORT`), HTTP |
| Published on | `LOCAL_BIND_ADDRESS` (`127.0.0.1`), never on `BIND_ADDRESS` |
| Authentication | None: any user name is accepted |
| Networks | The client network (for JupyterLab, the tests and Superset) and the engine network (to reach the metastore) |
| Storage access | The workload S3 key, never the RustFS root account |
| Memory | Limit of 3 GiB; the JVM heap is fixed at 1536 MiB and one query may use 640 MB |
| Healthcheck | The image's own check: the server finished loading its catalogs and accepts queries |

For a quick look, open the Trino command-line client in the container:

```bash
just trino
just trino --execute "SHOW CATALOGS"
just trino --catalog delta --execute "SHOW SCHEMAS"
```

Arguments go to the Trino CLI ([Commands](../configuration/commands.md#trino)). `just trino` needs `sql` or `bi` to be running. The check that Trino itself works, without touching storage or the catalog, is `just trino --catalog tpch --schema tiny --execute "SELECT count(*) FROM orders"` (15000 rows).

## Catalogs {#catalogs}

A Trino catalog is a named connection to a data source. A Spark database is a Trino schema, so the table `demo.people` of the [quick start](../getting-started/quickstart.md) is `delta.demo.people` here.

| Catalog | What it is | Who may use it |
|---|---|---|
| `delta` | The Delta tables of the lakehouse, the ones Spark creates | Every user, to read and to write (see [Writing](#writing)); **not** the user `superset` |
| `hive` | Hive-style tables of the same metastore (Parquet, ORC, CSV). A Delta table found through it is served by `delta`, so `hive.demo.people` and `delta.demo.people` both work | Every user, to read and to write what Trino manages itself; **not** the user `superset` |
| `delta_ro` | The same tables as `delta`, read-only: the connector refuses every write and every table procedure such as `OPTIMIZE` | Every user. It is the only Delta catalog that the user `superset` may use |
| `hive_ro` | The same tables as `hive`, read-only | Every user. The user `superset` may use it |
| `tpch` | Data generated on the fly (schemas `tiny`, `sf1`, `sf100`, ...), with no storage behind it | Every user, to read |

Trino's own `system` catalog (nodes, queries, metadata) also exists; the user `superset` may read it, which is what lets the "Stop" button of SQL Lab end a query. The rules are in `conf/trino/rules.json` and `conf/trino/access-control.properties`, which explain every line. Trino reads these files when it starts: after an edit, run `docker compose --profile sql restart trino`.

The user name is whatever the client sends, and Trino does not check it. The rule that keeps `superset` out of the writable catalogs is therefore a guard against mistakes and against other people using Superset, not a security boundary: anybody who can reach port 8082 (or the Docker network) can send another name. Through the gateway the identity is not the client's choice: see [the gateway](#gateway).

## Connecting a SQL client {#client}

Any client with the Trino driver works (DBeaver, the Trino CLI, a JDBC or Python client). Use:

| Setting | Value |
|---|---|
| Host and port | `localhost` and 8082 |
| User | Any name you like (it appears in Trino's query list) |
| Password | None; leave it empty |
| TLS | Off (plain HTTP) |
| JDBC URL | `jdbc:trino://localhost:8082/delta` |

From Python on your own machine, with the `trino` package:

```python
import trino

connection = trino.dbapi.connect(host="localhost", port=8082, user="me", catalog="delta", schema="demo")
cursor = connection.cursor()
cursor.execute("SELECT * FROM people")
print(cursor.fetchall())
```

The JupyterLab image has no Trino client; use Spark SQL in notebooks. From another machine, use the gateway ([below](#gateway)) or open an SSH tunnel first ([Remote access](../getting-started/remote-access.md#ssh-tunnel)); `localhost:8082` on your own computer is then the server's Trino, on WSL2, bare-metal Linux and a headless server alike.

## Why it has no password {#no-password}

Trino accepts passwords only over TLS, and Trino itself serves plain HTTP. Its own port is therefore published only on `LOCAL_BIND_ADDRESS`, which `scripts/check-pins.sh` forces to stay on loopback, and it never reaches the LAN directly. SQL tools run on the same machine as the stack, through a tunnel, or through the gateway.

## Through the gateway {#gateway}

With the `gateway` profile on ([Remote access](../getting-started/remote-access.md#gateway)), Trino is at `https://<PUBLIC_HOST>:8444/` (its own gateway port, because its client protocol and its web UI cannot live under a path): the CLI, JDBC (`jdbc:trino://<PUBLIC_HOST>:8444/delta?SSL=true&...`), DBeaver and the web UI sign in with the gateway user (`GATEWAY_USER`, `GATEWAY_PASSWORD`) over TLS, after the client trusts the gateway's root certificate. The gateway sets the Trino user itself, to the gateway user, and discards the headers that could name another user or pass credentials, so a client cannot choose its identity there and the access rules of `conf/trino/rules.json` apply to the gateway user. `http-server.process-forwarded=true` in `conf/trino/config.properties` makes the links of a query's answers point back at the gateway. A container on the Docker network still reaches `trino:8080` with any user name, as before.

!!! warning "Stop Trino when you are not using it"
    Trino runs any SQL it receives, including `DROP` and `DELETE` on every lakehouse table, and it does not check the `Host` header. A web page in your browser could, in principle, reach `localhost:8082` through DNS rebinding and send queries (on WSL2 the Windows browser also reaches ports that are bound to the loopback of the distro). This was not tried here. The advice is to run `sql` only while you use it, and to keep the tunnel and the default bind address for LAN use. To stop only Trino: `docker compose --profile sql stop trino` (Superset needs it: with `bi` running, stop both with `docker compose --profile bi stop superset trino`, or `just down` stops everything). Superset has its own Host check; Trino does not.

## Writing {#writing}

Spark Connect is the main writer of shared Delta tables, and Trino may write a table that Spark also writes: the combination was tested and no commit was lost. What to expect, above all that `UPDATE`, `DELETE` and `MERGE` can fail with a conflict error and must be run again, is in one place: [Apache Spark, two rules to keep](spark.md#two-rules). Trino creates and fills tables in `delta` and `hive` normally; Trino refuses to write a table with row tracking. The smoke tests create a table in Spark and read it in Trino, then create one in Trino and read it in Spark.

Trino commits to S3 with conditional writes. `conf/trino/catalog/delta.properties` sets `delta.s3.transaction-log-conditional-writes.enabled=true` explicitly: never turn it off. `delta.enable-non-concurrent-writes` stays at its default (false), so without conditional writes Trino refuses to write instead of risking a lost commit.

## Memory and limits {#memory}

The container has a 3 GiB limit. The JVM heap is fixed at 1536 MiB, a query may use 640 MB of it per node, and 512 MB of the heap stays free for what Trino does not track. There is no spilling to disk (the root filesystem is read-only), so a query that needs more memory fails with a clear error instead of filling a disk. Measured: about 1.3 to 2 GiB at rest and about 2.2 GiB during the full smoke tests, and the kernel's peak after a suite was 2.4 GiB. The table is in the [memory budget](../getting-started/host-setup.md#memory-and-profiles). The settings are in `conf/trino/config.properties` and `conf/trino/jvm.config`, with the arithmetic in `compose/sql.yaml`.

The catalogs are static: add or change one by editing the files in `conf/trino/catalog/` and restarting Trino. `CREATE CATALOG` is not available.

## Problems and fixes {#problems}

| Symptom | Cause | What to do |
|---|---|---|
| `just trino` says the service is not running | `sql` and `bi` are off | `just up sql` |
| The client gets "server is still initializing" for a while after `just up` | Trino loads its catalogs on start | Wait; `just up` waits for the health check |
| `Query exceeded per-node memory limit` | The query needs more than 640 MB on this single node | Filter or aggregate earlier, or use Spark for it |
| A table that Spark just created is not listed | Wrong catalog or schema | `SHOW SCHEMAS FROM delta`, then `SHOW TABLES FROM delta.<schema>` |
| A client on another machine cannot connect | Trino is on the loopback of the server | Use an SSH tunnel |
