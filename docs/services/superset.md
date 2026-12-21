# Superset

Apache Superset is the BI tool of the stack: SQL Lab to explore, charts and dashboards to share. It reads the lakehouse only through [Trino](trino.md), as a user that cannot write. One image, `flumendata.local/superset:<SUPERSET_VERSION>`, built by `just up bi` from `images/superset`, runs it: the pinned upstream image (Superset 6.1.0, see the [compatibility page](../reference/compatibility.md)) plus the Trino and PostgreSQL drivers from a lock file. The exposure decision is in [ADR-008](../adr/0008-remote-access.md).

## Starting it {#starting}

```bash
just up bi
```

`bi` starts Superset and, because Superset needs it, Trino too: you do not name `sql`. The first run builds the Superset image. Then `superset-init`, a one-shot that runs on every `just up bi` and exits when it is done, prepares Superset's own database (`superset db upgrade`, `superset init`), creates the `admin` user if it does not exist and provisions the connection, the sample datasets and the [Engine lab dashboard](#engine-lab). `superset` starts only after it succeeded.

| Aspect | Value |
|---|---|
| URL | `http://localhost:8088` on the host that runs the stack |
| Port | 8088 (`SUPERSET_PORT`) |
| Published on | `BIND_ADDRESS` (`127.0.0.1` by default): Superset authenticates by itself, so it follows the rule of the services with native authentication |
| Networks | The client network only; it reaches PostgreSQL (its own database `superset`) and Trino, and has no route to the metastore or to Spark RPC |
| Memory | Limit of 1 GiB for `superset` (gunicorn with 2 processes of 4 threads); 768 MiB for the `superset-init` one-shot |
| Healthcheck | The `/health` page answers once the application is up |

## Signing in and the password {#password}

Open `http://localhost:8088` and sign in as `admin`. The first password is the value of `SUPERSET_ADMIN_PASSWORD` in `.env`, which `just init` generated at random. To choose your own **before** the first `just up bi`, write it in `.env` yourself (12 or more printable characters, no spaces, none of `$ # ' " \` or the backtick).

`superset-init` creates the `admin` user only when it does not exist, and never touches the password of an existing one. So the value in `.env` is only the initial password: a change you make later survives every `just up`.

To change the password afterwards, with Superset running:

```bash
just superset-password
```

It asks twice, with a hidden prompt, sets the new password inside the running application and writes it to `.env` as `SUPERSET_ADMIN_PASSWORD`. The change is immediate, needs no restart and does not end open sessions. It needs no old password, so it also recovers a forgotten one. The Superset menu (**Settings**, top right, **User**, **Info**, "Reset my password") changes it too, but then `.env` keeps the old value, which the smoke tests use to sign in: update it by hand. The rules and the recipe are in [Commands](../configuration/commands.md#superset-password).

Sign-ins last 12 hours. Self-registration is off and nothing is public: the `admin` user creates other users in the Superset settings.

## What is provisioned {#provisioned}

Nothing is downloaded and `superset load-examples` is never run. Instead, `superset-init` creates:

| What | Name | Notes |
|---|---|---|
| Database connection | `FlumenData Trino` | `trino://superset@trino:8080/delta_ro`: Trino as the user `superset`, in the read-only catalog `delta_ro`. It has no password. SQL Lab is on; DML, `CREATE TABLE AS`, `CREATE VIEW AS`, file upload and asynchronous queries are off |
| Dataset | `tpch_orders` | The orders of Trino's generated `tpch` catalog (schema `tiny`, 15000 rows), with `orderkey`, `custkey`, `orderstatus`, `totalprice`, `orderdate` and `orderpriority` |
| Dataset | `tpch_revenue_by_nation` | Orders and revenue per nation and region, from the same data |
| Dataset | `daily_sales` | The table `medallion_gold.daily_sales` of the example pipeline. It exists only after `just pipeline-run`, and appears at the next `just up bi` |
| Datasets | `bench_runs`, `bench_query_engine` | Virtual, over the Delta table `bench.results` (read through `delta_ro`), for the engine lab: the scale factor 1 rounds (`full-sf1`), the latest complete round of each scenario. They are created even when the table does not exist yet |
| Charts and dashboard | Seven charts and the dashboard "Engine lab" (`engine-lab`) | Described in [The engine-lab dashboard](#engine-lab) |
| Colour schemes | "FlumenData categorical" and "FlumenData blue" | Three categorical colours and one blue ramp, the palette of the notebook `05_engine_lab`, defined in `conf/superset/superset_config.py` |

The two `tpch` datasets are virtual: Superset stores the query and runs it on Trino for every chart. Superset itself holds only its metadata (users, connections, datasets, charts and dashboards), in the `superset` database of PostgreSQL. Back that database up if your dashboards matter ([PostgreSQL](postgres.md#backup)).

The connection and the queries of the two `tpch` datasets go back to the provisioned values on every `just up bi`. To change one, make a copy. If you turn a switch on in the Superset settings (for example DML), the next start turns it off again. Datasets and charts you create yourself are never touched; the engine-lab objects are the exception, because they are rebuilt every time ([below](#engine-lab)).

## The engine-lab dashboard {#engine-lab}

The dashboard **Engine lab** shows the results of the [engine benchmark](../benchmark/methodology.md): nine engines on the same 22 queries, derived from TPC-H, under one CPU and memory budget per scenario. It reads the table `bench.results` that `just bench` and the benchmark DAG fill, and it shows the scale factor 1 rounds. Open it at `http://localhost:8088/superset/dashboard/engine-lab/` on the host that runs the stack; on a headless server on the LAN, through the SSH tunnel of [Use from the LAN](#lan).

| Chart | What it shows |
|---|---|
| Warm time per query and engine | A grid of the warm time (the median of repetitions 2 and 3), one cell per query and engine |
| Ratio to the fastest engine | The same grid as a ratio to the fastest engine on each query |
| Total warm time by engine | The sum over the queries, both scenarios side by side |
| Cold against warm | The cold time (repetition 1) against the warm time of each engine |
| Memory: engines inside the runner | The peak resident memory of the process tree of the engines that run inside the runner container |
| Memory: servers | A different figure for each server: the sampled JVM memory of Trino, the cumulative cgroup peak of the Spark workers (the driver is not counted) |
| Failed, timed-out and invalid runs | Every run that is not a validated time, including `ok, scenario not confirmed` |

Four things to know:

- **The Scenario filter** is required and starts on the first scenario in name order (`4x4` before `4x8`) when nothing is picked. It applies to the two grids and to "Cold against warm"; the total and memory charts show both scenarios side by side, and the failures table lists both. An empty heatmap cell is a query with no validated warm time in a confirmed scenario; the failures table says why.
- **It uses the same selection rule as the notebook**: the latest complete `full-sf1` round of each scenario, failures always shown, and a validated run whose scenario limits were not confirmed listed but never charted as a time. How to read the numbers, and where the comparison is not fair, is on the [methodology](../benchmark/methodology.md#read-results) page. The dashboard repeats the exact TPC fair-use sentence in its first panel.
- **It is rebuilt on every `just up bi`.** Edits to its charts and datasets, calculated columns and charts you add to it are lost. To keep a change, use "Save as" on a chart, or duplicate the chart or the dashboard, and edit the copy. The charts use the colour schemes "FlumenData categorical" and "FlumenData blue". Chart data is cached for 5 minutes, so refresh the dashboard after a new round.
- **Before the first round,** the charts show Trino's error that the table does not exist (the first panel says so). Produce a round (`just bench-data 1`, `just bench-scenario 4x4`, `just bench full-sf1 4x4`, see [Commands](../configuration/commands.md#bench)); the charts work as soon as the loader has created the table, with no second `just up bi`. On a 16 GB host, run the round without `bi` (see [Methodology](../benchmark/methodology.md#scenarios)).

The notebook `05_engine_lab` shows the same data in more detail ([Example notebooks](../guides/example-notebooks.md#notebook-05)). The dashboard and the notebook are in English in every language of this documentation: the names above are the names you will see.

## Why writes are refused {#read-only}

Superset connects to Trino as its own user, `superset`, and the connection points at the **read-only** catalogs `delta_ro` and `hive_ro`. Two layers hold:

- the connectors of those catalogs refuse every write and every table procedure (`CREATE`, `DROP`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `OPTIMIZE`, ...);
- the access rules of Trino give the user `superset` no access at all to the writable catalogs `delta` and `hive`, and no right to change catalog settings.

So `CREATE TABLE`, `INSERT` or `DROP` in SQL Lab fails with an error from Trino, and a query that names `delta.<schema>.<table>` is refused. This is on purpose: a dashboard tool should not be able to damage the tables. It is a guard against mistakes and against people who use Superset but are not its administrators. It is not a security boundary: Trino has no authentication and an administrator of Superset can edit the connection ([Trino](trino.md#catalogs)).

**To write, use Spark.** Notebooks and pipelines write through Spark Connect ([JupyterLab](jupyterlab.md), `just pipeline-run`), which is the main writer of shared Delta tables. Trino's own writes, with a SQL client or `just trino`, are possible too, and what to expect when both write one table is in [Apache Spark](spark.md#two-rules). Superset then shows what was written, because it reads the same tables.

## First query and first chart {#first-chart}

The menu names below are those of Superset 6.1.0; they may differ slightly in another version.

1. Open **SQL Lab** (the **SQL** menu, **SQL Lab**) and choose the database `FlumenData Trino`.
2. Run this query (Ctrl+Enter or Cmd+Enter):

    ```sql
    SELECT orderstatus, count(*) AS orders, sum(totalprice) AS revenue
    FROM tpch.tiny.orders
    GROUP BY orderstatus
    ORDER BY orderstatus
    ```

    It returns three rows: `F`, `O` and `P`, with 7304, 7333 and 363 orders. Your own Spark tables are in the same connection: `SELECT * FROM delta_ro.demo.people` reads the table of the [quick start](../getting-started/quickstart.md). Other catalogs are reached by naming them in the query.

3. For a chart, open **Datasets**, click `tpch_orders`, and the chart builder opens on that dataset. Choose a chart type (for example a bar chart), set `orderstatus` as the dimension and `COUNT(*)` as the metric, run it (**Update chart**) and save it. A saved chart can then be added to a dashboard.

The results of a SQL Lab query are limited to 20000 rows, a chart asks for 10000 rows unless it sets a limit, a SQL Lab query is stopped after 90 seconds and a web request after 100. Chart data is cached in the memory of each server process for 5 minutes, so a repeated chart can show the previous answer for a short time.

## Use from the LAN {#lan}

Superset publishes on `BIND_ADDRESS`, which also publishes RustFS and JupyterLab, and the traffic is plain HTTP: the password and the session cookie cross the network in clear. From another machine, prefer an SSH tunnel and keep the default bind address:

```bash
ssh -N -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

Then open `http://localhost:8088` on your own computer. [Remote access](../getting-started/remote-access.md#ssh-tunnel) has the command for several services at once and the notes for WSL2, bare-metal Linux and a headless server.

To publish Superset on the LAN instead, set `BIND_ADDRESS` to the server's address and `PUBLIC_HOST` to the name you will type, in `.env`, then run `just up bi`. Three behaviours to know:

- **An unknown host name gets `400 Bad Request`.** Superset refuses requests whose `Host` header is not `localhost`, `superset`, an IP address or `PUBLIC_HOST`, as a defence against DNS rebinding (a web page that points its own name at your server). The answer says what to do: set `PUBLIC_HOST` in `.env` to the name you use and run `just up bi` (Compose recreates Superset and, unless `RUSTFS_CORS_ORIGINS` is set, RustFS too: do it when no job is running), or open Superset by the IP address, which always works.
- **Ten failed sign-ins lock the sign-in for a minute.** After 10 wrong passwords from one client address within 60 seconds, the next attempts get `429 Too Many Requests` until the minute passes (the count is per server process, and there are two, so the real ceiling is twice that). Behind Docker's port mapping every client on the same host shares one address, so one person's failed attempts can lock the others out for a minute.
- **Do not turn on a proxy header setting to "fix" that shared address.** While port 8088 is published, any client could then forge the headers and walk around both guards. Only the gateway may be that proxy: in gateway mode (`just gateway-on`, [Remote access](../getting-started/remote-access.md#gateway)) Superset publishes no port at all, is served at `https://<PUBLIC_HOST>:8443/superset/` (also `https://localhost:8443/superset/` on the host itself) and trusts the forwarded client address only from the gateway's fixed address, so both guards count the real client. The Host guard still sees the name the browser used, so the name must be `localhost`, an IP address or `PUBLIC_HOST`.

## Before you change `SUPERSET_SECRET_KEY` {#secret-key}

`SUPERSET_SECRET_KEY` signs the session cookies and encrypts the passwords of the database connections stored in Superset. `just init` generates it. Changing it ends every session and API token, and the passwords already stored become unreadable. The provisioned connection has no password, so it is not affected. Any connection you added with a password is. So:

1. Note which connections have a password (the list of database connections is under **Settings**) and delete them.
2. Change the key as described in [Environment variables](../configuration/environment.md#rotating-secrets) and run `just up bi`.
3. Create those connections again.

## Memory {#memory}

`superset` has a 1 GiB limit. It used about 430 MiB at rest and 454 MiB at most during the full smoke tests (the kernel's peak was 651 MiB), and `superset-init` peaked at 246 MiB of its 768 MiB. Trino, which `bi` also starts, has its own 3 GiB limit. The limits of the core with `bi` add up to 16 GiB; the measured use is far lower (about 4.6 GiB at rest, JupyterLab included), and CI runs the example pipeline and `just test -m "not large"` on the core with `bi` on a 16 GB runner on every push (green since 2026-12-16). So it fits a 16 GB host without `orchestration` or `scale` next to it; run the `large` module of the tests with `bi` stopped. The table is in the [memory budget](../getting-started/host-setup.md#memory-and-profiles).

Superset has no Redis and no Celery: caches live in the memory of each server process, there is no results backend and asynchronous queries are off. That keeps it small, and it means alerts and reports are not set up.

## What you will notice {#display}

- **The row-number column of the SQL Lab result table is empty.** The data is not affected. The reason and the details are in [Known limitations](../reference/known-limitations.md#superset-display).
- **Maps have no background tiles.** Charts that draw on a map show their data without the street or satellite background, because the browser may load nothing from outside the Superset server. The same policy keeps Superset's usage statistics pixel from reaching a third party. See [Known limitations](../reference/known-limitations.md#superset-display).

## Problems and fixes {#problems}

| Symptom | Cause | What to do |
|---|---|---|
| `400 Bad Request: unknown Host header` | You opened Superset by a name that is not `PUBLIC_HOST` | Set `PUBLIC_HOST` in `.env` and run `just up bi`, or use the IP address |
| `429 Too Many Requests` at sign-in | 10 failed sign-ins within a minute | Wait a minute |
| The password of `.env` does not work | The admin password was changed in the Superset menu, or `.env` was edited after the first start; `.env` is only the initial value | Run `just superset-password` to set a new one in both places |
| `just superset-password` says Superset is not running | `bi` is off | `just up bi` |
| `just up bi` fails at `superset-init` | A wrong value in `.env` (for example `SUPERSET_ADMIN_PASSWORD` shorter than 12 characters) or Trino not healthy | `just logs superset-init` shows which step stopped; if it never started, `just logs trino` |
| There is no `daily_sales` dataset | The pipeline has not run yet | `just pipeline-run`, then `just up bi` (`just logs superset-init` says "does not exist yet") |
| The Engine lab charts say that the table does not exist | No benchmark round has been loaded yet, or `just bench-reset` deleted the results | `just bench-data 1`, `just bench-scenario 4x4`, `just bench full-sf1 4x4`; the charts work once the rows are loaded; on a 16 GB host, run the round without `bi` |
| My edits to the Engine lab dashboard are gone | The dashboard is rebuilt on every `just up bi` | Edit a copy ("Save as", or duplicate the chart or the dashboard) |
| A statement that writes fails | The connection is read-only on purpose | Write with Spark ([why](#read-only)) |
| A query stops after 90 seconds, or a result stops at 20000 rows | The limits above | Filter or aggregate in the query, or run it in Spark |
| Superset restarts, or the page stops answering after a heavy chart | The 1 GiB limit was reached | Narrow the query; `docker stats` shows the use |

## Security notes {#security}

Superset publishes on `BIND_ADDRESS` only because every request needs the login. The accepted scan findings of its image, and what they ask of you (above all, no results backend, no extra database connection kinds, no changes to the guards), are in [Known limitations](../reference/known-limitations.md#superset-image-findings).
