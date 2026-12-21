# ADR-004: Apache Airflow for orchestration

| | |
|---|---|
| Status | Accepted, implemented in task 3.1 (the service) and task 3.2 (the example DAGs and the Docker socket proxy) |
| Date | 2026-12-17 (written in task 3.3; the service was merged on 2026-12-16) |
| Tasks | 3.1 (image, service, login), 3.2 (example DAGs), 3.3 (documentation and this ADR) |

## Context

Goal 3 of the plan is to orchestrate pipelines, table maintenance and benchmarks. The orchestrator has to fit beside the core on a 16 GB host, run unchanged on WSL2, bare-metal Linux and a headless LAN server, start with `just up orchestration`, and reach Spark only through Spark Connect ([ADR-003](0003-spark-delta-connect.md)). It will be reachable from the LAN, so it needs a login of its own: [ADR-008](0008-remote-access.md) lets a service publish on `BIND_ADDRESS` only when it has its own authentication.

Airflow 3.4 is a set of processes around one metadata database. Its documentation lists a scheduler, a DAG processor, an API server (the web page and the API), a triggerer for deferred tasks, and the executor, which "runs within the scheduler process" ([architecture overview](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/overview.html)). Three questions follow from that: where the tasks run, how people log in, and how the processes are started and kept alive.

## Decision

1. **Apache Airflow 3.4, profile `orchestration`** (3.4.1, `AIRFLOW_VERSION` in `versions.env`), in an image built from the pinned slim upstream image, with the PostgreSQL, FAB and standard providers and the Spark Connect client of PySpark from a hashed lock file. The reasons are the project owner's preference and the analogy with Databricks Jobs (a DAG of tasks, on a schedule, with a page that shows every run). The metadata lives in the `airflow` database of the shared PostgreSQL (one database and one role per service, see [PostgreSQL](../services/postgres.md)).
2. **The LocalExecutor, with `parallelism` 2.** Airflow's documentation says it runs tasks "by spawning processes in a controlled fashion on the scheduler node", that `parallelism` limits how many, and that in a container the memory of those sub-processes appears as the scheduler's ([LocalExecutor](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/executor/local.html)). No Celery, no Redis and no Kubernetes: the CeleryExecutor needs a message broker such as Redis or RabbitMQ ([CeleryExecutor](https://airflow.apache.org/docs/apache-airflow-providers-celery/stable/celery_executor.html)), which is another service to run for a single node. Two at a time because three concurrent PySpark tasks took the container to 1247 of its 1536 MiB in the tests of task 3.1; the tasks themselves are light, because the work runs on Spark.
3. **The FAB auth manager, not the default.** Airflow 3's default, the `SimpleAuthManager`, is documented as "intended for development and testing" and keeps its generated passwords in a file ([Simple auth manager](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/auth-manager/simple/index.html)). The FAB auth manager of `apache-airflow-providers-fab` stores its entities in the Airflow database ([FAB auth manager](https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/index.html)), here as salted scrypt password hashes, with no anonymous role and no self-registration. A small login guard in front of it (`conf/airflow/flumendata_auth.py`) checks the `Host` header, limits how many password checks run at once and adds two security headers, because the provider's own limits leave gaps that the scan and the tests of task 3.1 found (condition H10 of the [compatibility page](../reference/compatibility.md)). The service does not start without the guard. `just airflow-password` changes the password of the `admin` user.
4. **One container with a small supervisor, not `airflow standalone`.** A script (`images/airflow/serve.sh`) starts the api-server, the scheduler, the DAG processor and the triggerer, and the container ends, and Docker restarts it, when any of them exits. The script stops the scheduler first and with a limit, so that running tasks can report before the web server goes away, and so that the container ends inside Docker's grace period. A health check reads the real state: the web server answers and the database, scheduler, DAG processor and triggerer report healthy with a heartbeat newer than the start of the container. `airflow standalone` is not used because Airflow documents it as "for development purposes only. Do not use this in production!" and it runs on a SQLite database ([Quick Start](https://airflow.apache.org/docs/apache-airflow/3.4.1/start.html)), and because, in the 3.4.1 source, it forces the `SimpleAuthManager` and its main loop ends only on a keyboard interrupt, so it keeps running when one of its processes dies ([`standalone_command.py`](https://github.com/apache/airflow/blob/3.4.1/airflow-core/src/airflow/cli/commands/standalone_command.py)).
5. **One memory limit for the four processes and the tasks: 1.5 GiB.** With the LocalExecutor the tasks run inside the scheduler's container anyway, and a shared limit lets the four processes and the tasks use what the others leave free. Four containers would need four limits, each with its own headroom, and the 16 GB budget has room for one. Splitting them is a documented option, not the default: the same image, one command each.
6. **Spark through Spark Connect only, and no Docker socket in the container.** Tasks open `sc://spark-connect:15002`, as notebooks do. The image has no `spark-submit`, so the Spark provider is not installed.
7. **Beside that: Airflow only starts containers that Compose created, through a socket proxy.** The benchmark DAG has to start, watch and stop the runner containers of the two scenarios, and Airflow must not be able to start any other. So `docker-socket-proxy` (`wollomatic/socket-proxy`, profile `orchestration`) is the only service that mounts the Docker socket, on an `internal` network that only it and `airflow` share, with no published port. Its allowlist is four calls on two exact container names, the runners of the two benchmark scenarios: `GET` inspect and logs, `POST` start and stop of `flumendata-bench-runner-1` and `flumendata-bench-runner-2-1`. Airflow creates nothing: Compose creates the runner (`just bench-create`) and the DAG starts it. The Docker provider and SDK are not installed, and the DAG calls the proxy with plain HTTP. Why this proxy and not the Tecnativa one is in the [compatibility page](../reference/compatibility.md) (selection notes), and condition H11 there states the proxy's hardening (root with no capability, read-only root, one client, one mount), which `scripts/check-pins.sh` enforces.
8. **Tasks that write have `retries=0`, run in the one-slot pool `fd_writer` and repeat only Delta conflict errors, at most three times.** Airflow's own retry would repeat any error.
9. **Dagster is the documented alternative** (see below). The plan calls it lightweight; we did not measure it. Nothing in the stack depends on Airflow except `dags/`, the `airflow` database, the `orchestration` profile and the benchmark DAG, which starts the runner of the engine lab (`bench-runner` and `bench-runner-2` in `compose/bench.yaml`, built from their own image `flumendata.local/bench`, not from the Airflow one).

## Alternatives considered

| Alternative | Why not |
|---|---|
| Dagster | The plan calls it the lightweight alternative. Its open-source deployment has three long-running services (the web server, the daemon and one or more code-location servers), and its Docker guide runs each in its own container, with each run in a container of its own ([architecture](https://dagster.io/docs/deployment/oss/oss-deployment-architecture), [Docker deployment](https://dagster.io/docs/deployment/oss/deployment-options/docker)). We did not measure its memory, so this ADR claims no figure; it was not chosen because of the owner's preference for Airflow and its place in the market. Choosing it later means rewriting the jobs as Dagster definitions |
| Prefect | A server with SQLite by default and PostgreSQL as an option; running several server workers requires PostgreSQL and Redis ([self-hosting](https://www.prefect.io/docs/v3/how-to-guides/self-hosted/server-cli)). Not chosen because of the same preference; not evaluated further |
| Kestra | Its Docker Compose guide runs a standalone server with every component in one JVM, with PostgreSQL ([installation](https://kestra.io/docs/installation/docker-compose)). The open-source edition has basic authentication; SSO and RBAC are in the paid editions ([editions](https://kestra.io/pricing)). Not chosen because of the same preference; not evaluated further |
| `airflow standalone` | Development only, the `SimpleAuthManager` is forced, and it does not stop when a process dies (decision 4) |
| The default `SimpleAuthManager` | For development and testing, with passwords kept in a file (decision 3) |
| CeleryExecutor or KubernetesExecutor | A broker (Redis or RabbitMQ) or a cluster, for a single node that runs tasks which hand their work to Spark |
| Four containers, one per process | Four memory limits instead of one, with no gain on a single node. Kept as a documented option |
| The Docker socket mounted into `airflow` | Whoever can add a DAG could start a privileged container and own the host. A DAG is code that runs with the rights of the service (decision 6) |
| A proxy that allows whole sections of the Docker API, with Airflow creating the containers | A section such as "containers" includes create, and a created container can mount any host path. Naming one container and four calls leaves nothing to create |
| Cron or `just` recipes in a loop | No history of runs, no retries and no page that shows a failure |

## Consequences

Positive:

- One Airflow container and one limit, plus the 64 MiB proxy: `just up orchestration` starts an orchestrator that fits a 16 GB host beside the core (limits of about 13.6 GiB with the core: 12 GiB + 1.5 GiB + 64 MiB; the measured use is far lower, see the [memory budget](../roadmap/v2-plan.md#41-services-profiles-and-memory-budget)).
- Users and their hashed passwords live in the PostgreSQL the stack already runs, and the same manual dump recipe covers them. `just airflow-password` changes the password, as `just superset-password` does; the value in `.env` is only the initial one.
- If a process exits, the container ends and Docker restarts it. If a process hangs, the container turns `unhealthy` and stays up until a person restarts it. `just up`, which waits for health, and the smoke tests see both.
- The DAGs write through the same Spark Connect server as the notebooks and pipelines, so Airflow adds no new kind of writer to the rule of [ADR-003](0003-spark-delta-connect.md) (Spark Connect is the main writer, Trino may write too).

Negative:

- **Airflow is a sizeable service:** a 1.5 GiB limit, 0.8 to 0.9 GiB in use at rest, and at most two tasks at a time. By limits, nothing is left for it beside `bi` on a 16 GB host ([Host setup](../getting-started/host-setup.md#memory-and-profiles)).
- **We own a supervisor and a login guard.** Both depend on how Airflow starts its processes and mounts its login application, so an Airflow upgrade must re-run their tests (`tests/test_11_airflow.py`, the guard self-test of the build). The guard is code the upstream project does not maintain.
- **Tasks share the container's memory with the scheduler.** When memory runs out the kernel kills a process: if it is a task, that task fails; if it is one of the four, the container restarts and every running task is cut off.
- **A stop or a crash cuts running tasks off.** The scheduler runs them again from the beginning as a new try, even with `retries=0`, so every task must be idempotent.
- **A DAG is code with the rights of the service.** It inherits the database password and the Fernet key, so whoever can add a DAG is an administrator.
- **The image needs care:** a purge list of Debian packages, a base that is tied to its build, and 45 accepted scan findings with no fix yet (see [Known limitations](../reference/known-limitations.md#airflow-image-findings)).
- **The proxy is one more service, and the one place that holds the Docker socket.** It runs as root with no capability, 64 MiB of limit (3.0 MiB idle, 5.3 MiB during a benchmark round and 7.1 MiB after two full test runs, measured with `docker stats` in task 3.2 on 2026-12-17). A bug in it would reach the Docker of the host, so its allowlist stays minimal and any new call needs a new decision. A rootless Docker, a user-namespace remap and an enforcing SELinux host are not supported.
- **The proxy limits which container Airflow reaches, not what that container can do.** The benchmark runner (phase 4) therefore holds no credential Airflow should not have (only a read-only key for `s3://bench/tpch/`), prints no secret, and never gets the socket, `privileged`, root or a writable host mount (H11, [ADR-009](0009-engine-benchmark.md#security)).
- **A person creates the runner.** `just bench-create` is needed after `just up orchestration` and after every `just down`; without the container the benchmark task is skipped, not failed, with a message that names the recipe. The names the proxy allows are the two runners', listed one by one, never a pattern.
- **Every write of an example DAG must be an overwrite or a `MERGE`,** and the pool `fd_writer` serializes only the Airflow tasks that declare it; a DAG without it, a notebook, `just pipeline-run` and Trino are not covered. After a cut-off the next writer cancels the old session and waits 30 seconds; a flow that needs longer can still commit after it. Only the medallion DAG checks for that (`check_gold`, a repeated key in silver or gold), and a rerun repairs it ([Airflow](../services/airflow.md#rerun)).
- **A metadata migration cannot be undone**, so an upgrade starts with a dump of the `airflow` database.
- **The web page is plain HTTP on the LAN** when `BIND_ADDRESS` publishes it; the TLS gateway (task 5.1, [ADR-008](0008-remote-access.md)) or an SSH tunnel is the safer way.

## Implementation

- `compose/orchestration.yaml`: `airflow-init` (migration and the `admin` user, on every `up`) and `airflow`, with the hardening, the memory limits, the health check and the volume `airflow-logs`.
- `images/airflow/`: the Dockerfile, `pyproject.toml` and `uv.lock`, `serve.sh` (the supervisor and the log pruning), `healthcheck.py`, `init.sh`, `provision.py`, `set-password.py`, `purge-packages.txt` and `verify-build.sh`.
- `conf/airflow/`: `airflow.cfg` (LocalExecutor, `parallelism`, the lifetime of tokens and sessions), `webserver_config.py` (the database login) and `flumendata_auth.py` (the login guard).
- `just airflow-password`, `just up orchestration` and the variables `AIRFLOW_PORT` and `AIRFLOW_LOG_RETENTION_DAYS`.
- `compose/orchestration.yaml` also holds `docker-socket-proxy`, the `internal` network (in `compose.yaml`) and the runner containers of the engine lab, which live in `compose/bench.yaml` (profile `bench`, [ADR-009](0009-engine-benchmark.md)); `just bench-create` and `just dag-run`; the variable `DOCKER_SOCKET`.
- `dags/`: the four example DAGs and their helpers (`dags/fd_lib/`).
- `tests/test_11_airflow.py`, `tests/test_12_dags.py` and `tests/airflow-dags/`: the smoke tests; `scripts/ci/airflow-cutoff.sh`: the cut-off scenarios, run by hand ([Testing and CI](../development/testing.md#airflow-cutoff)).

## References

- Airflow architecture overview: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/overview.html>
- Airflow LocalExecutor: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/executor/local.html>
- Airflow CeleryExecutor: <https://airflow.apache.org/docs/apache-airflow-providers-celery/stable/celery_executor.html>
- Airflow Simple auth manager: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/auth-manager/simple/index.html>
- Airflow FAB auth manager: <https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/index.html>
- Airflow Quick Start (`airflow standalone`): <https://airflow.apache.org/docs/apache-airflow/3.4.1/start.html>
- Airflow 3.4.1 source of `airflow standalone`: <https://github.com/apache/airflow/blob/3.4.1/airflow-core/src/airflow/cli/commands/standalone_command.py>
- Dagster OSS deployment architecture: <https://dagster.io/docs/deployment/oss/oss-deployment-architecture>
- Dagster Docker deployment: <https://dagster.io/docs/deployment/oss/deployment-options/docker>
- Prefect self-hosted server: <https://www.prefect.io/docs/v3/how-to-guides/self-hosted/server-cli>
- Kestra Docker Compose installation: <https://kestra.io/docs/installation/docker-compose>
- Kestra editions: <https://kestra.io/pricing>
- [Plan, row ADR-004 and phase 3](../roadmap/v2-plan.md)
