# Airflow

Apache Airflow is the orchestrator of the stack: it runs your jobs on a schedule or on demand, in the order you declare, and shows every run, its logs and its failures in a web page. A job is a DAG, a Python file that lists tasks and which task waits for which. Here the tasks talk to Spark through [Spark Connect](spark.md), the same entry point that [JupyterLab](jupyterlab.md) and the pipelines use. One image, `flumendata.local/airflow:<AIRFLOW_VERSION>`, built by `just up orchestration` from `images/airflow`, runs it: the pinned slim upstream image (Airflow 3.4.1, see the [compatibility page](../reference/compatibility.md)) plus the FAB, PostgreSQL and standard providers and the PySpark Spark Connect client, all from a lock file. Four example DAGs come with it ([Your DAGs](#dags)). The reasons for this shape are in [ADR-004](../adr/0004-airflow-orchestration.md); the exposure decision is in [ADR-008](../adr/0008-remote-access.md).

## Starting it {#starting}

```bash
just up orchestration
```

The first run builds the Airflow image. Then `airflow-init`, a one-shot that runs on every `just up orchestration` and exits when it is done, migrates Airflow's own database (`airflow db migrate`, which also creates the tables of the login) and creates the `admin` user if it does not exist. `airflow` starts only after it succeeded. A migration cannot be undone, which matters when you upgrade ([Upgrading Airflow](#upgrade)).

| Aspect | Value |
|---|---|
| URL | `http://localhost:8085` on the host that runs the stack |
| Port | 8085 (`AIRFLOW_PORT`); the web server listens on 8080 inside the container |
| Published on | `BIND_ADDRESS` (`127.0.0.1` by default): Airflow authenticates by itself, so it follows the rule of the services with native authentication |
| Networks | The client network, where it reaches PostgreSQL (its own database `airflow`) and Spark Connect, and the `internal` network, shared only with `docker-socket-proxy`. It has no route to the metastore or to Spark RPC, and it never gets the Docker socket: it reaches Docker only through the proxy ([Docker through the socket proxy](#docker-proxy)) |
| Memory | Limit of 1.5 GiB for `airflow` (the four processes and the tasks share it); 768 MiB for the `airflow-init` one-shot; 64 MiB for `docker-socket-proxy` |
| Healthcheck | Healthy only when the web server answers and the database, the scheduler, the DAG processor and the triggerer all report healthy with a heartbeat newer than the start of the container |

Give it about two minutes on a slow host: the health check has a start period of 120 seconds, and `just up` waits for it. On the development host (task 3.1), `just up orchestration` took about a minute with the image already built.

## Signing in and the password {#password}

Open `http://localhost:8085` and sign in as `admin`. The first password is the value of `AIRFLOW_ADMIN_PASSWORD` in `.env`, which `just init` generated at random. To choose your own **before** the first `just up orchestration`, write it in `.env` yourself (12 or more printable characters, no spaces, none of `$ # ' " \` or the backtick). A shorter value makes `airflow-init` fail.

`airflow-init` creates the `admin` user only when it does not exist, and never touches the password of an existing one. So the value in `.env` is only the initial password: a change you make later survives every `just up`.

To change the password afterwards:

```bash
just airflow-password
```

It asks twice, with a hidden prompt, sets the new password in Airflow's database and writes it to `.env` as `AIRFLOW_ADMIN_PASSWORD`. It needs PostgreSQL running (any `just up`), not Airflow itself, and it needs no old password, so it also recovers a forgotten one. The new password works at once, and every browser session and API token issued before it ends within about 2 seconds. The change inside Airflow (the user menu, "Reset my password") works too, but `.env` then keeps the old value, which the smoke tests use to sign in: update it by hand. The rules and the recipe are in [Commands](../configuration/commands.md#airflow-password).

A sign-in, in the browser or through the API, lasts 12 hours. Self-registration is off and no page is public. Other users are managed by the FAB auth manager of Airflow ([its documentation](https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/access-control.html) explains the roles); `admin` has the `Admin` role.

## Your DAGs {#dags}

DAG files go in the folder `dags/` of the repository, which the container sees read-only at `/opt/airflow/dags`. Airflow looks for new and changed files every 30 seconds, so a saved file shows up in the DAG list within a minute, with no restart. The files must be readable by other users (`just init` and `just up` check it, and `chmod -R a+rX dags` fixes it), because the container runs as uid 50000.

A first DAG, saved as `dags/hello.py`:

```python
import pendulum
from airflow.sdk import dag, task


@dag(schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), catchup=False)
def hello():
    @task
    def say():
        print("hello from Airflow")

    say()


hello()
```

In the UI the DAG `hello` appears in the DAG list. Turn it on, trigger it with the run button, and open the run to see the state of each task and its log. `schedule=None` means it runs only when you trigger it; a cron string such as `"0 6 * * *"` runs it every day at 06:00 UTC (`default_timezone` is `utc`).

The DAG list also holds the DAGs tagged `fdsmoke` (`fdsmoke_connect` and others) from `tests/airflow-dags`. They are fixtures of `just test` (a task that runs a trivial query on Spark Connect, probes of the Docker proxy), not examples: leave them paused. The examples that come with the stack are the four DAGs tagged `example` ([below](#example-dags)).

To reach Spark from a task, open a Spark Connect session on the endpoint the container already has in `SPARK_REMOTE`:

```python
import os
from pyspark.sql import SparkSession

spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
```

`SPARK_REMOTE` is `sc://spark-connect:15002`. The image has the PySpark client (the version of `SPARK_VERSION`), no Java and no Spark distribution, so the work runs on the cluster. Three rules for a task:

- **Make it idempotent.** Airflow runs a task again from the beginning when a stop or a crash cuts it off, even with `retries=0` ([what happens when the container stops](#failure), and [why every write of the examples can run again](#rerun)). Running it twice must give the same tables as running it once.
- **Write shared Delta tables through Spark Connect only**, as [Apache Spark](spark.md#two-rules) explains, and never create a schema with an explicit `LOCATION`. If a task writes with `UPDATE`, `DELETE` or `MERGE`, retry only on Delta conflict errors, a limited number of times: a task-level retry repeats every failure.
- **Do not count on installing packages.** The image has no pip and no uv, so `PythonVirtualenvOperator` cannot build its environment. The Spark provider (a wrapper over `spark-submit`) is not installed either, because the stack has no `spark-submit` path: use Spark Connect. The Docker provider is not installed either: Airflow creates no containers, and the one DAG that touches Docker goes through [a restricted proxy](#docker-proxy).

`parallelism` is 2, so at most two tasks run at the same time (`max_active_tasks_per_dag` and `max_active_runs_per_dag` are 2 too). A third waits. Airflow's own example DAGs are off.

### The example DAGs {#example-dags}

Four DAGs in `dags/` are ready to run. Each is created paused, has no schedule and carries the tag `example`; its documentation (the DAG's "Docs" in the UI, the `doc_md` in the file) has the details. The times are one run on the development host (WSL2, task 3.2), started with `just dag-run`.

| DAG | What it does | What it writes | Time |
|---|---|---|---|
| `example_pyspark_job` | Generates 70,000 rows through Spark Connect, writes one Delta table partitioned by day and checks the row count | `example_pyspark.daily_events` | 33 s |
| `example_medallion_pipeline` | Runs the medallion pipeline of `pipelines/medallion`, the one `just pipeline-run` runs, then checks the tables | The databases `medallion_bronze`, `medallion_silver` and `medallion_gold` | 43 s |
| `example_delta_maintenance` | `OPTIMIZE`, then `VACUUM` with the default retention of 7 days, on the tables of the two DAGs above; logs the files and bytes before and after | Compacts files and deletes old unused ones; no data changes. A table that does not exist is skipped, so run the other two first | 77 s |
| `example_benchmark_trigger` | Starts the engine-lab runner of the scenario you created, follows it to the end and then loads its results ([The benchmark trigger](#benchmark)) | The Delta table `bench.results`, one row per engine, query and repetition | 927 s for the full SF1 round at `4x4` (the reference round); a short `smoke` round takes minutes |

To run one to the end and see the result in the terminal, with `just up orchestration` running:

```bash
just dag-run example_pyspark_job
```

The recipe unpauses the DAG if it is paused, triggers a run, waits, prints the state of each task and puts the pause back. Its exit codes are in [Commands](../configuration/commands.md#dag-run). In the UI the same thing is: turn the DAG on, press the run button, open the run. To run a DAG on a schedule, replace `None` in the line `schedule=None` of its file, for example with `"@daily"`, and turn the DAG on.

### Why every write can run again {#rerun}

- **Every write is an overwrite or a `MERGE`.** A task that a stop or a crash cut off runs again by itself at the next start, even with `retries=0` ([above](#failure)), so running a task twice must leave the same tables as running it once. The examples never append.
- **One writer at a time: the pool `fd_writer`.** It has one slot (`airflow-init` sets it on every `just up orchestration`, and puts it back if someone changed it). Every task that writes tables, the `VACUUM` and the benchmark trigger run in it, so Airflow does not start two of them together. Your own DAG is protected only if its writing task has `pool=POOL`. A notebook, `just pipeline-run` and Trino are outside the pool: a notebook or `just pipeline-run` that writes the same tables at the same time is your responsibility. After a crash the slot can be free while the old work still runs.
- **After a writing task that failed or was cut off, the next writer waits 30 seconds.** The Variable `fd_writer_session` marks this (do not delete it by hand). The next writer cancels what the old session left running on Spark Connect, releases it, and waits 30 s so that a write already in progress can finish. The limit, in plain words: a flow that needs longer than that can still commit after the new run started. Only the medallion DAG checks for that: `check_gold` fails on a repeated key in silver or gold, and running the DAG again repairs the tables.
- **A cut-off pipeline can leave a gold table empty** until the next run: Spark rebuilds a table in two commits, `TRUNCATE` and then an append, and a reader that looks between them sees nothing.
- **`VACUUM` leaves two lines in the history of each table** (`VACUUM START` and `VACUUM END`), because the task asks for them: that is where the number of deleted files in its log comes from.

### Your own DAG from an example {#own-dag}

Copy `dags/example_pyspark_job.py` to a new name in `dags/`, change the `dag_id`, the database and table, and the rows. Keep the shape: the task has `pool=POOL` and `retries=0`, opens its session with `spark_session(writer=True)`, writes by overwrite or `MERGE` inside `retry_on_delta_conflict`, and ends with `finish_writer(spark)`. The helpers are in `dags/fd_lib/` (Airflow does not read that folder as DAGs). Give the file the same permissions as the others (`chmod -R a+rX dags`). The folder `pipelines/` is mounted read-only into the container for the medallion DAG and is as sensitive as `dags/` ([Security notes](#security)).

## The benchmark trigger {#benchmark}

`example_benchmark_trigger` runs the engine lab ([methodology](../benchmark/methodology.md)) in three tasks, in this order: `run_benchmark` starts the runner of the scenario `4x4` (the container `flumendata-bench-runner-1`), watches it, copies its log into the task log and fails with its exit code; `run_benchmark_4x8` does the same for the runner of `4x8` (`flumendata-bench-runner-2-1`); and `load_results` loads what the runners wrote into the Delta table `bench.results` through Spark Connect. `just bench-create` creates the container of one scenario only, so a DAG run runs exactly that scenario: the task of the other one is skipped, not failed. The loader runs after the runners whatever they ended with, because the rows of a round that ended with an invalid answer are results too; it is skipped when no runner ran, and when a runner failed it loads first and then fails, so that the DAG run is not green for a round that failed.

The DAG has no parameters: nothing in a trigger changes what a round does. A round is a file of the repository (`bench/rounds/<name>.yaml`), the command of the container, and the scenario is the container's own limits. Choosing another round or scenario means running `just bench-create` again, which is a command on the host and not a DAG parameter. The DAG never changes the cluster either: the runner reads the live Spark cluster and Trino and refuses a round whose servers are not at the budget of the scenario (exit code 2, the reason in the task log), so run `just bench-scenario` first.

Airflow cannot create containers, so Compose creates the runner and the DAG only starts it. With the data in place (`just bench-data`):

```bash
just up sql orchestration
just bench-scenario 4x4
just bench-create full-sf1 4x4
just dag-run example_benchmark_trigger
```

Run `just bench-create` after `just up orchestration` and again after every `just down`, which removes the container; apply the scenario after `just up`, which puts every default back. Without the container, the tasks are skipped, not failed, with a message that names the recipe (and `just dag-run` exits with 3). The time limit of a round is the `timeout_seconds` argument of the operator in the DAG file (6 hours); when it passes, the task stops the runner and fails. The exit codes of the runner are in [Commands](../configuration/commands.md#bench). To make the DAG run every week, replace `None` in its `schedule=None` by `"@weekly"` and turn it on; the runner container must exist when it fires. A weekly round has a cost: the scenario must stay applied all week, so Spark Connect runs at 1 CPU and 1280 MiB (heap 512 MiB) at `4x4` for every notebook and pipeline user and Trino stays resized, and the cold times of such a round have a different history from the reference rounds ([Methodology](../benchmark/methodology.md#cold-warm)).

The runner is not a child of Airflow. If Airflow stops or crashes during a round, the runner goes on; the task runs again by itself and attaches to the running container, instead of starting a second round. Marking the task failed stops the runner; clearing it stops the runner and starts a new round. If the container is removed during a round (a `just down`), the task fails with "the round was lost"; it is not skipped.

## Docker through the socket proxy {#docker-proxy}

Airflow has no Docker socket and no Docker provider. The one container that mounts the socket of the host is `docker-socket-proxy` (`wollomatic/socket-proxy`, profile `orchestration`), which answers `airflow` and nobody else, on the `internal` network that only the two share, and publishes no port. It allows exactly four calls, each on one of the two exact container names `flumendata-bench-runner-1` (scenario `4x4`) and `flumendata-bench-runner-2-1` (scenario `4x8`), never a pattern:

| Allowed | Call |
|---|---|
| Read | `GET /containers/<runner>/json` (inspect) and `GET .../logs` |
| Change | `POST .../start` and `POST .../stop` |

Everything else is refused: creating, removing or exec in a container, `wait`, building, images, volumes, networks, any other container (an id or another name never matches) and any path with an API version prefix. So a DAG, even a hostile one, can start and stop the runner, read its log and see its environment, and cannot start a container of its own choice. Note that it is the allowlist, not the read-only mount of the socket, that limits the calls.

- **`DOCKER_SOCKET`** is the path of the socket on the host (default `/var/run/docker.sock`, where a rootful Docker has it). Set it in `.env` when yours is elsewhere; it must be an absolute path ending in `.sock`. A rootless Docker is not supported.
- **What it costs.** The proxy runs as root with no capability, because the owner of the socket can open it without one and that needs no group id of the host, so it is the same on WSL2, bare metal and a LAN server. A bug in it would reach the Docker of the host, which is why it has the narrowest possible allowlist, a read-only root filesystem and one client. A user-namespace remap or an enforcing SELinux host is not supported: the proxy could not open the socket and would fail closed. The conditions are H11 in the [compatibility page](../reference/compatibility.md#security-notes-and-accepted-risks), and the decision is in [ADR-004](../adr/0004-airflow-orchestration.md).
- **If the proxy does not answer,** Airflow and every other DAG go on working; only the benchmark DAG fails. At the start the task fails at once ("docker-socket-proxy did not answer"); in the middle of a round it tries for 5 minutes, then fails and warns that the runner may still be running.
- **The proxy limits which container Airflow reaches, not what that container can do.** The engine-lab runner therefore holds no credential that Airflow should not have (only a read-only key for `s3://bench/tpch/`), prints no secret (its output becomes a task log), and never gets the socket, `privileged`, root or a writable host mount. It does reach Spark Connect and Trino, which have no authentication of their own on the Docker network (H11; the gateway authenticates only what comes from the LAN).

## Logs and retention {#logs}

The log of each task is in the UI, in the page of the task. The files are in the named volume `airflow-logs`. Nothing in Airflow bounds them, so the container deletes the files older than `AIRFLOW_LOG_RETENTION_DAYS` days (14 by default; set it in `.env`, then run `just up orchestration`) once at start and then every hour, and removes the empty directories. A non-numeric value makes the container exit at start with a message. `just down` keeps the volume; `just clean --data` deletes it. The history of the runs (states, dates, durations) is not in that volume: it is in the `airflow` database, and the retention does not touch it.

The log of the services themselves, with the start and the stop of each process, is `just logs airflow` (and `just logs airflow-init` for the one-shot). Docker rotates it.

## What runs inside the container {#processes}

One container, `airflow`, runs the four processes that a single-node Airflow needs, started by a small supervisor script (`images/airflow/serve.sh`):

| Process | What it does |
|---|---|
| `api-server` | The web page, the public REST API (`/api/v2`) and the endpoint that tasks use to report back |
| `scheduler` | Decides what to run and, with the LocalExecutor, starts each task as a child process of itself |
| `dag-processor` | Reads the DAG files |
| `triggerer` | Runs the deferrable operators |

The executor is the LocalExecutor: no Celery, no Redis and no Kubernetes, so the tasks run inside this container, under its 1.5 GiB limit ([ADR-004](../adr/0004-airflow-orchestration.md) has the reasons). Splitting the four processes into one container each, with the same image and the commands `airflow api-server`, `airflow scheduler`, `airflow dag-processor` and `airflow triggerer`, is possible, but it is not the default: each container would need its own memory limit, and the 16 GB budget has room for the one shared limit, not for four.

`airflow standalone`, the command Airflow documents for trying it out, is not used: it accepts only a development login and keeps running when one of its processes dies.

## When a process dies, and when the container stops {#failure}

- **A process exits.** The supervisor logs `airflow: <process> exited`, stops the others and exits with an error, and Docker restarts the container. In the tests of task 3.1, killing the scheduler brought the container back in about a second and healthy again after 12 seconds.
- **A process hangs.** It stops sending heartbeats and the container turns `unhealthy` after about 70 seconds. Docker does not restart an unhealthy container by itself: run `docker compose --profile orchestration restart airflow`.
- **The container stops** (`just down`, `docker stop`, a new `just up` that recreates it). Docker gives it 30 seconds. The scheduler is stopped first and has up to 18 seconds to let the running tasks finish and report, then the others stop. A task still running after that is killed with the container.
- **A cut-off task runs again.** The scheduler resets it and runs it again from the beginning as a new try, even with `retries=0`: about 20 seconds after the next start after a clean stop, and after about a minute when the scheduler was killed (an out-of-memory kill, `kill -9`). The first try may already have written part of its output, which is why a task must be idempotent.

## Use from the LAN {#lan}

Airflow publishes on `BIND_ADDRESS`, which also publishes RustFS, JupyterLab and Superset, and the traffic is plain HTTP: the password, the session cookie and the API tokens cross the network in clear. From another machine, prefer an SSH tunnel and keep the default bind address:

```bash
ssh -N -L 127.0.0.1:8085:127.0.0.1:8085 user@server
```

Then open `http://localhost:8085` on your own computer. [Remote access](../getting-started/remote-access.md#ssh-tunnel) has the command for several services at once and the notes for WSL2, bare-metal Linux and a headless server.

To publish Airflow on the LAN instead, set `BIND_ADDRESS` to the server's address and `PUBLIC_HOST` to the name you will type, in `.env`, then run `just up orchestration`. Three behaviours to know:

- **An unknown host name gets `400 Bad Request`.** Airflow itself checks no `Host` header, so the login guard of the stack (`conf/airflow/flumendata_auth.py`) accepts only `localhost`, `airflow`, an IP address or `PUBLIC_HOST`, as a defence against DNS rebinding. Set `PUBLIC_HOST` in `.env` to the name you use and run `just up orchestration` (when no job is running: Compose recreates Airflow, and RustFS too unless `RUSTFS_CORS_ORIGINS` is set), or open Airflow by the IP address, which always works.
- **The sign-in is limited.** The login form refuses more than five POSTs in 40 seconds from one address, correct sign-ins included, and answers `429 Too Many Requests` until the time passes. The token and API sign-in routes allow five failed attempts in 40 seconds as well, and the guard lets at most four password checks run at the same time. Behind Docker's port mapping every client on the same host shares one address, so one person's attempts can lock the others out for a short time.
- **Do not turn on a proxy header setting to "fix" that shared address.** While port 8085 is published, any client could then forge the headers and walk around the limits. Only the gateway may be that proxy: in gateway mode (`just gateway-on`, [Remote access](../getting-started/remote-access.md#gateway)) Airflow publishes no port at all, is served at `https://<PUBLIC_HOST>:8443/airflow/` (also `https://localhost:8443/airflow/` on the host itself; `[api] base_url` is always `https://<PUBLIC_HOST>:<GATEWAY_PORT>/airflow/`) and runs with `--proxy-headers` limited to the gateway's fixed address, so the login guard counts the real client. The Host guard still sees the name the browser used, so the name must be `localhost`, an IP address or `PUBLIC_HOST`. The tasks keep reaching the Execution API on `localhost`, under the `/airflow` path.

## Before you change the Airflow secrets {#secrets}

`just init` generates four secrets for Airflow, besides the admin password. What each one protects decides what a change costs:

| Secret | What it protects | What a change does |
|---|---|---|
| `AIRFLOW_FERNET_KEY` | The passwords of connections and the variables stored in Airflow's database, encrypted with it | The stored ones become **unreadable**. Note which connections have a password and which variables you use, delete them, change the key and create them again |
| `AIRFLOW_API_SECRET_KEY` | The browser session | Every session ends |
| `AIRFLOW_JWT_SECRET` | The API tokens (the browser also uses one) | Every token ends |
| `AIRFLOW_DB_PASSWORD` | The `airflow` role of PostgreSQL | `postgres-init` sets the new value and Airflow is recreated with it |

After any change run `just up orchestration`: a plain `just up` does not touch the inactive profile, so Airflow would keep the old value. Recreating `airflow` cuts off the running tasks, which then run again ([above](#failure)). The full procedure is in [Environment variables](../configuration/environment.md#rotating-secrets). The Airflow database holds no connection with a password until you add one, so a fresh install loses nothing by rotating the Fernet key; an install in use does.

## Memory {#memory}

`airflow` has a 1.5 GiB limit. In task 3.1 (Airflow 3.4.1, WSL2, one worker) the process memory of the container was about 730 to 830 MiB at rest and 883 to 893 MiB after three full runs of `just test` in a row, without swap; the kernel's peak, page cache included, was 1239 MiB. Two PySpark tasks at once took it to 1129 MiB, and three to 1247 MiB with the page cache squeezed out, which is why `parallelism` is 2. With the example DAGs, measured in task 3.2 with `docker stats`, the container used 924 MiB at rest and 949 MiB during a benchmark round. `docker-socket-proxy` has a 64 MiB limit and used 3.0 MiB at rest, 5.3 MiB during a round and 7.1 MiB after two full `just test` runs (same measurement). The `airflow-init` one-shot peaked at 183 MiB on an empty database, with its own limit of 768 MiB. The limits of the core with `orchestration` add up to about 13.6 GiB (12 GiB + 1.5 GiB + 64 MiB), so it fits a 16 GB host without `bi`, `sql` or `scale` next to it. The limits come from the [memory budget](../roadmap/v2-plan.md#41-services-profiles-and-memory-budget) and the measured table is in [Host setup](../getting-started/host-setup.md#memory-and-profiles).

If you raise `parallelism` in `conf/airflow/airflow.cfg`, raise `mem_limit` of `airflow` in `compose/orchestration.yaml` too: every running PySpark task adds about 90 MiB. When memory runs out the kernel kills a process: a task then fails, and the loss of one of the four processes restarts the container and cuts off every running task.

## Upgrading Airflow {#upgrade}

The metadata migration of a new Airflow release runs at the next `just up orchestration` and cannot be undone, so take a dump of the `airflow` database first. In order:

1. Stop Airflow, so that nothing writes while the dump runs:

    ```bash
    docker compose --profile orchestration stop airflow
    ```

2. Dump the database, outside the repository and readable only by you ([PostgreSQL](postgres.md#backup) has the same recipe for the other databases):

    ```bash
    (umask 077; mkdir -p ~/flumendata-backup
     docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc airflow' > ~/flumendata-backup/airflow.dump)
    ```

3. Move to the new release (`git pull`) and start it, which builds the new image and migrates:

    ```bash
    just up orchestration
    ```

If the migration fails, `airflow-init` says so and `airflow` does not start. If the message says "Can't locate revision", the database is newer than the image: use the newer image again, or restore the dump ([PostgreSQL](postgres.md#backup) shows how, with `airflow` in place of `superset` and `--profile orchestration stop airflow` first). The dump holds the password hashes of the users and the connections you added, encrypted with `AIRFLOW_FERNET_KEY`, so keep it as private as `.env`.

How a new Airflow version enters the repository (the lock, the constraints file, the pins) is a maintainer task: see the upgrade procedure on the [compatibility page](../reference/compatibility.md#upgrade-procedure).

## Problems and fixes {#problems}

| Symptom | Cause | What to do |
|---|---|---|
| `400 Bad Request` from the login guard | You opened Airflow by a name that is not `PUBLIC_HOST` | Set `PUBLIC_HOST` in `.env` and run `just up orchestration`, or use the IP address |
| `429 Too Many Requests` at sign-in | More than five sign-in attempts in 40 seconds from this address | Wait a minute |
| The password of `.env` does not work | The admin password was changed in the Airflow menu, or `.env` was edited after the first start; `.env` is only the initial value | Run `just airflow-password` to set a new one in both places |
| `just airflow-password` says PostgreSQL is not running | The stack is down | `just up orchestration` |
| `just up orchestration` fails at `airflow-init` | A wrong value in `.env` (for example `AIRFLOW_ADMIN_PASSWORD` shorter than 12 characters), or a database newer than the image | `just logs airflow-init` says which step stopped |
| `airflow` restarts, or a task is "killed" | The 1.5 GiB limit was reached, usually by more PySpark work than the limit holds | `docker stats`; keep `parallelism` at 2 or raise the limit ([Memory](#memory)) |
| `airflow` stays `unhealthy` | A process stopped sending heartbeats | `docker compose --profile orchestration restart airflow`, then `just logs airflow` |
| A DAG file is not in the list | It has an import error, or is not readable by uid 50000 | `docker compose --profile orchestration exec airflow airflow dags list-import-errors`; `chmod -R a+rX dags` |
| A task that was running starts again after a restart | A stop or a crash cut it off | Expected: make the task idempotent ([above](#failure)) |
| A writing task waits about 30 seconds before it starts | The writing task before it failed or was cut off, and the next writer waits so that a write already in progress can finish | Expected ([why](#rerun)) |
| `just dag-run example_benchmark_trigger` ends with exit code 3 and the task is skipped | The runner container does not exist: `just down` removed it | `just bench-create`, then run it again ([The benchmark trigger](#benchmark)) |
| `just bench-create` says the runner is running | A round is still in progress | Wait for it to end, or stop the container, then run it again |
| The benchmark task fails and its log says the round was refused (exit code 2) | The live Spark cluster or Trino is not at the budget of the scenario (for example after a `just up`, which puts every default back), or the data is not the reference | `just bench-scenario <scenario>`, then run the DAG again; the message names the command |
| The log of a running task has an extra source line "Could not read served logs" | The scheduler and the triggerer start with `--skip-serve-logs`: the stack runs no log server, and the web server reads the logs from the volume | Cosmetic, seen in the tests of task 3.1; the log itself is there |
| The page `/auth/docs` or `/execution/docs` answers 404 | The guard blocks the API documentation pages, which load scripts from public CDNs | By design |

## Security notes {#security}

Airflow publishes on `BIND_ADDRESS` only because everything needs the login except the login routes, the health check and the version number. The password check is the FAB auth manager, with salted scrypt hashes in the `airflow` database, no anonymous role and no self-registration. The default login of Airflow 3 (`SimpleAuthManager`) keeps passwords in plain text in a file and is documented by Airflow as meant for development and testing, which is why it is not used. The login guard also sends `X-Frame-Options` and `X-Content-Type-Options` on every answer.

- **Whoever can add a DAG is an administrator.** A DAG is code that runs with the rights of the service, and its tasks inherit the environment of the container: the database password, the Fernet key, the API secret key and the JWT secret. Put in `dags/` only code you would run on the host.
- **Keep the token private.** An API token is a password for up to 12 hours. The sign-out of the UI ends it; the `/auth/logout` route called alone does not end a token that someone copied.
- **After a suspected leak, change the password and look for users you did not create.** An administrator's token can create a user, and that user keeps working after the password change. List them with `just psql -d airflow -c 'SELECT username, active, created_on FROM ab_user ORDER BY id'`, remove the ones you do not know in the Airflow user management, and then rotate `AIRFLOW_JWT_SECRET` and `AIRFLOW_API_SECRET_KEY` ([above](#secrets)).
- **Docker is reachable only through the proxy.** Airflow has no Docker socket, and the proxy lets it start, inspect, stop and read the log of one container and nothing else ([above](#docker-proxy)). Keep it that way: do not mount the socket into `airflow`, do not widen the allowlist, and do not put another service on the `internal` network.
- **`pipelines/` is as sensitive as `dags/`.** The medallion DAG runs `pipelines/run.py` from a read-only mount, so whoever can change a file there can run code with the rights of the service.
- **Do not publish more.** Airflow has no route to the metastore or to Spark RPC, and the stack keeps it that way.

The accepted scan findings of its image, and what they ask of you (above all, no change to the login guard, no extra capability, no Docker socket and no untrusted input in a DAG), are in [Known limitations](../reference/known-limitations.md#airflow-image-findings).
