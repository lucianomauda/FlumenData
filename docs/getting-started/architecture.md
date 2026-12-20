# Architecture

FlumenData is one Docker Compose project, `flumendata`. `compose.yaml` includes the fragments in `compose/` (database, storage, catalog, Spark, JupyterLab, pipelines, Trino, Superset, Airflow, the experimental Unity Catalog server, the engine lab and the smoke tests), shared settings live in `compose/_common.yaml`, and configuration files live in `conf/`. This page describes what runs today and how the parts connect. The full plan, including the services that arrive in later phases, is in the [FlumenData 2.0 plan](../roadmap/v2-plan.md).

## Overview

The first diagram is what runs today; the second is the plan.

### Today

```mermaid
graph TB
    subgraph tools["Notebooks, pipelines, BI and orchestration"]
        PIPE["Declarative Pipelines<br/>just pipeline-run"]
        JUPYTER["JupyterLab<br/>notebooks"]
        SUPERSET["Superset<br/>dashboards · profile bi"]
        AIRFLOW["Airflow<br/>scheduled jobs · profile orchestration"]
        PROXY["Docker socket proxy<br/>profile orchestration"]
    end

    subgraph engines["Engines"]
        subgraph spark["Spark"]
            CONNECT["Spark Connect<br/>entry point and driver"]
            MASTER["Spark master"]
            WORKERS["Spark workers<br/>1, or 2 with profile scale"]
            HISTORY["History Server"]
        end
        TRINO["Trino<br/>profiles sql and bi"]
        LAB["Engine lab runner<br/>9 engines · profile bench"]
    end

    subgraph foundation["Catalog and storage"]
        HIVE["Hive Metastore<br/>catalog"]
        RUSTFS[("RustFS · S3<br/>Delta tables, event logs")]
        POSTGRES[("PostgreSQL<br/>metadata")]
    end

    GATEWAY["Caddy gateway<br/>TLS, login · profile gateway"]

    GATEWAY -->|TLS, login| JUPYTER
    GATEWAY -->|TLS, login| SUPERSET
    GATEWAY -->|TLS, login| AIRFLOW
    GATEWAY -->|UIs, token| MASTER
    GATEWAY -->|token| CONNECT
    GATEWAY -->|login| TRINO
    GATEWAY -->|S3, console| RUSTFS
    PIPE -->|Spark Connect| CONNECT
    JUPYTER -->|Spark Connect| CONNECT
    JUPYTER -->|S3| RUSTFS
    SUPERSET -->|SQL, read only| TRINO
    SUPERSET --> POSTGRES
    AIRFLOW -->|Spark Connect| CONNECT
    AIRFLOW --> POSTGRES
    AIRFLOW -->|Docker API, 4 calls| PROXY
    PROXY -->|start, stop| LAB
    LAB -->|S3, read only| RUSTFS
    LAB -->|compares| CONNECT
    LAB -->|compares| TRINO
    CONNECT -->|asks for executors| MASTER
    MASTER --> WORKERS
    CONNECT <-->|tasks, results| WORKERS
    CONNECT -->|tables| HIVE
    CONNECT -->|S3| RUSTFS
    WORKERS -->|S3| RUSTFS
    HISTORY -->|S3| RUSTFS
    TRINO -->|tables| HIVE
    TRINO -->|S3| RUSTFS
    HIVE -->|S3| RUSTFS
    HIVE --> POSTGRES
    WORKERS ~~~ HIVE
    MASTER ~~~ HISTORY

    classDef core fill:#00D2C440,stroke:#008497,stroke-width:2px
    classDef optional fill:#0066FF33,stroke:#0066FF,stroke-width:2px
    classDef store fill:#9CA3AF66,stroke:#6B7280,stroke-width:2px
    classDef layer fill:#9CA3AF14,stroke:#9CA3AF
    classDef group fill:#00D2C414,stroke:#008497
    class JUPYTER,CONNECT,MASTER,WORKERS,HISTORY,HIVE core
    class PIPE,SUPERSET,AIRFLOW,PROXY,TRINO,LAB,GATEWAY optional
    class POSTGRES,RUSTFS store
    class tools,engines,foundation layer
    class spark group
```

Green-blue services are the core and grey ones store the data; `just up` always starts both. Blue ones are optional. An arrow goes from the service that makes a request to the one that serves it; Spark Connect and the workers talk in both directions. The initialization one-shots (`postgres-init`, `storage-init`, `superset-init`, `airflow-init`), the tests container and the data generator and loader of the engine lab (`bench-datagen`, `bench-load`) are left out; the [Components](#components) table lists them. The engine lab runner is started by Airflow through the socket proxy, or by `just bench`, and compares Spark Connect, Trino and seven engines that run inside the runner itself ([methodology](../benchmark/methodology.md)). The diagram in [Networks](#networks) shows the main networks and ports.

### Target: 2.0 complete

```mermaid
graph TB
    USERS["Browser on the LAN"]
    GATEWAY["Caddy gateway<br/>login, TLS, routing"]

    subgraph tools["Notebooks, pipelines, BI and orchestration"]
        PIPE["Declarative Pipelines"]
        JUPYTER["JupyterLab"]
        AIRFLOW["Airflow<br/>scheduled jobs"]
        SUPERSET["Superset"]
    end

    subgraph engines["Engines"]
        SPARK["Spark<br/>Connect, master, workers,<br/>History Server"]
        BENCH["Engine lab<br/>nine engines, one budget"]
        TRINO["Trino"]
    end

    subgraph foundation["Catalog and storage"]
        UNITY["Unity Catalog<br/>proof of concept<br/>phase 5"]
        HIVE["Hive Metastore"]
        RUSTFS[("RustFS · S3")]
        POSTGRES[("PostgreSQL")]
    end

    USERS --> GATEWAY
    GATEWAY --> JUPYTER
    GATEWAY --> AIRFLOW
    GATEWAY --> SUPERSET
    PIPE --> SPARK
    JUPYTER --> SPARK
    JUPYTER --> RUSTFS
    AIRFLOW -->|Spark Connect| SPARK
    AIRFLOW -->|socket proxy| BENCH
    SUPERSET --> TRINO
    BENCH -->|compares| SPARK
    BENCH -->|compares| TRINO
    SPARK -.-> UNITY
    SPARK --> HIVE
    TRINO --> HIVE
    SPARK --> RUSTFS
    BENCH --> RUSTFS
    TRINO --> RUSTFS
    HIVE --> RUSTFS
    HIVE --> POSTGRES
    AIRFLOW --> POSTGRES
    SUPERSET --> POSTGRES

    classDef core fill:#00D2C440,stroke:#008497,stroke-width:2px
    classDef optional fill:#0066FF33,stroke:#0066FF,stroke-width:2px
    classDef store fill:#9CA3AF66,stroke:#6B7280,stroke-width:2px
    classDef planned fill:#7B2CBF40,stroke:#A467ED,stroke-width:2px,stroke-dasharray:5 3
    classDef layer fill:#9CA3AF14,stroke:#9CA3AF
    class JUPYTER,SPARK,HIVE core
    class PIPE,SUPERSET,AIRFLOW,TRINO,BENCH optional
    class POSTGRES,RUSTFS store
    class GATEWAY optional
    class UNITY planned
    class tools,engines,foundation,USERS layer
```

The colours are those of the diagram of today; the engine lab is no longer planned. The purple box with a dashed border is Unity Catalog. The gateway (`just gateway-on`) also fronts the Spark UIs, Spark Connect, Trino and RustFS. The Unity Catalog proof of concept is done: the recommendation is no-go as the default catalog, so the Hive Metastore stays the catalog and Unity Catalog remains an optional experimental profile, `uc` ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)).

## Components

| Service | What it does | Image |
|---|---|---|
| `postgres` | The relational store; it holds the Hive Metastore database, with `bi` Superset's, with `orchestration` Airflow's and, for the experimental `uc` profile, the `unitycatalog` database (created on every `just up`). One database and one role per service | pulled, pinned by digest |
| `postgres-init` | One-shot: creates the missing roles and databases and sets the role passwords from `.env`, on every `just up` | the PostgreSQL image |
| `rustfs` | S3-compatible object storage: Delta tables, Spark event logs and the buckets `lakehouse`, `storage`, `spark-events` and `bench` | pulled, pinned by digest |
| `storage-init` | One-shot: creates the buckets and the least-privilege workload user that every other service uses instead of the RustFS root account | the RustFS image |
| `hive-metastore` | The catalog (databases, tables, locations), stored in PostgreSQL. Spark talks to it through the Hive client shim pinned in `versions.env` | built locally |
| `spark-master` | The Spark standalone master and its UI | built locally |
| `spark-worker-1` | A worker that offers one executor's memory; runs the executors | built locally |
| `spark-worker-2` | A second worker, profile `scale`; inactive by default | built locally |
| `spark-connect` | The Spark Connect server: the single entry point for clients and the driver through which clients write shared Delta tables | built locally |
| `spark-history` | The History Server, reading the event logs from `s3a://spark-events/` | built locally |
| `jupyterlab` | JupyterLab with the PySpark client (no Java, no Spark distribution): notebooks run in its kernels and talk to Spark Connect. Password login, port on `BIND_ADDRESS`; the examples are mounted read-only and your own notebooks live in `DATA_DIR/notebooks` | built locally |
| `pipeline` | One-shot, profile `pipeline`, run only by `just pipeline-run` and `just pipeline-dry-run`: the Spark Declarative Pipelines client, which talks to Spark Connect | built locally (the Spark image) |
| `trino` | Profiles `sql` and `bi`: the SQL engine over the same Delta tables, through the metastore and RustFS; on both networks, published on `LOCAL_BIND_ADDRESS` ([Trino](../services/trino.md)) | pulled, pinned by digest |
| `superset-init`, `superset` | Profile `bi`: the one-shot that prepares Superset's database and provisions the connection, and the BI server, which reads only through Trino's read-only catalogs; port on `BIND_ADDRESS` ([Superset](../services/superset.md)) | built locally |
| `airflow-init`, `airflow` | Profile `orchestration`: the one-shot that migrates Airflow's database, creates the `admin` user and the pool `fd_writer`, and the orchestrator, one container with the api-server, scheduler, DAG processor and triggerer (LocalExecutor), which reaches Spark through Spark Connect; port on `BIND_ADDRESS` ([Airflow](../services/airflow.md)) | built locally |
| `unity-catalog` | Profile `uc`, experimental and off by default: the Unity Catalog OSS REST server, with its metadata in PostgreSQL and its managed tables on RustFS. On the `cluster` network only, never published, not routed by the gateway, no authentication; only Spark uses it, and Trino and Superset cannot read it ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)) | built locally |
| `docker-socket-proxy` | Profile `orchestration`: the only service that mounts the Docker socket (read-only); it lets Airflow start, inspect, stop and read the log of two containers, the benchmark runners `flumendata-bench-runner-1` and `flumendata-bench-runner-2-1`, and refuses everything else; on the `internal` network only, no published port ([Airflow](../services/airflow.md#docker-proxy)) | pulled, pinned by digest |
| `caddy` | Profile `gateway`: the gateway, the one TLS entry from the LAN (`just gateway-on`). It publishes five ports on `GATEWAY_BIND_ADDRESS`, authenticates the Spark UIs, Trino and Spark Connect, and proxies Superset, Airflow, JupyterLab and RustFS to their own logins. Configuration in `conf/caddy/`, 128 MB ([Remote Access](remote-access.md#gateway)) | pulled, pinned by digest |
| `gateway-probe` | Profile `test`, started only by `just test` and only when `caddy` is running (`scripts/gateway-probe.sh`): a client on the `edge` network that runs `tests/test_15_gateway.py` and nothing else | built locally (the tests image) |
| `bench-datagen` | One-shot, profile `bench`, run only by `just bench-data`: generates the TPC-H derived Parquet files, uploads them to the bucket `bench` of RustFS and registers them as external tables in the metastore (through Spark Connect). Client network only | built locally (the engine-lab image) |
| `bench-runner`, `bench-runner-2` | Profile `bench`, never started by `just up`: the runner of the scenario `4x4` (4 CPUs, 4 GiB) and of `4x8` (4 CPUs, 8 GiB). It runs a round of nine engines under one budget, with a read-only S3 key and no other secret. `just bench-create` creates it and the benchmark DAG starts it; `just bench` runs it once with `docker compose run`. Idle, it does not exist as a running container ([Methodology](../benchmark/methodology.md)) | built locally (the engine-lab image) |
| `bench-load` | One-shot, profile `bench`, run by `just bench`, `just bench-load` and `just bench-export`: reads the results volume and merges the rows into the Delta table `bench.results` through Spark Connect. The benchmark DAG does not start it: its last task, `load_results`, does the same inside Airflow's task process, importing `flumendata_bench.load` from the read-only mount | built locally (the engine-lab image) |
| `tests` | The smoke tests, profile `test`, run on demand only by `just test`, its Compose equivalent or the [quickstart](quickstart.md) client, exactly as written | built locally |

Spark Connect is where every client writes shared tables, and it stays the main writer. Delta 4.5 commits to S3 with a conditional create that RustFS enforces, so a colliding commit is refused and retried instead of lost, whether the other writer is a second Spark driver or Trino. A table written by Spark and Trino at the same time was tested and lost no commit; `UPDATE`, `DELETE` and `MERGE` can fail with a conflict error that you run again ([Apache Spark](../services/spark.md#two-rules), [ADR-003](../adr/0003-spark-delta-connect.md#amendment-2026-12-15)). Every writer other than Spark Connect and Trino, a second Spark driver included, writes a shared table only when nothing else writes it. The cost of the single entry point is that its memory is shared by every session; see [Known Limitations](../reference/known-limitations.md#local-data). The pinned version of every component is in the [compatibility matrix](../reference/compatibility.md).

## Networks

The stack has two bridge networks, a third one while the `orchestration` profile is up and two more while the `gateway` profile is up. The split is a segmentation boundary: a client container cannot reach the metastore or Spark's internal RPC because it has no route to them, not because a firewall rule says no.

```mermaid
graph TB
    U[Client: PySpark shell, tests, browser]

    subgraph both["Both networks"]
        SC[spark-connect :15002]
        S3[(rustfs :9000 :9001)]
        PG[(postgres :5432)]
        TR[trino :8080 - profiles sql and bi]
    end

    subgraph cluster["cluster network - the engine"]
        SM[spark-master]
        W1[spark-worker-1]
        W2[spark-worker-2 - profile scale]
        HS[spark-history]
        HMS[hive-metastore :9083]
        UC[unity-catalog :8080 - profile uc]
    end

    JL[jupyterlab :8888 - client network]
    SS[superset :8088 - client network, profile bi]
    AF[airflow :8085 - client network and internal network, profile orchestration]
    PX[docker-socket-proxy - internal network only, profile orchestration]
    BR[bench-runner and bench-runner-2 - client network, profile bench]

    U -->|Spark Connect| SC
    U -->|S3 API| S3
    U -->|browser or VS Code, password| JL
    U -->|browser, password| SS
    U -->|browser, password| AF
    U -->|SQL client, no password| TR
    JL -->|Spark Connect| SC
    JL -->|S3 API| S3
    AF -->|Spark Connect| SC
    AF --> PG
    AF -->|4 calls on the two runners| PX
    BR -->|S3 API, read only key| S3
    BR -->|Spark Connect| SC
    BR -->|SQL, no password| TR
    SS -->|SQL, read only| TR
    SS --> PG
    TR --> HMS
    TR --> S3
    SC --> SM
    SM --> W1
    SM --> W2
    SC --> HMS
    SC -->|REST, profile uc| UC
    UC --> PG
    UC --> S3
    HMS --> PG
    HMS --> S3
    W1 --> S3
    W2 --> S3
    SC --> S3
    HS --> S3
    PGI[postgres-init] -.-> PG
    SI[storage-init] -.-> S3
```

| Network | Compose name | Who is on it | What travels on it |
|---|---|---|---|
| `default` | `flumendata_net` | `spark-connect`, `rustfs`, `postgres`, `trino`, the one-shots, and every client container (`jupyterlab`, `superset`, `airflow`, the benchmark containers `bench-runner`, `bench-runner-2`, `bench-load` and `bench-datagen` while they exist, and `tests` and `pipeline` when they run) | Spark Connect (15002), the S3 API (9000), SQL to Trino (8080) and PostgreSQL logins |
| `cluster` | `flumendata_cluster` | `hive-metastore`, every Spark role, `trino`, `rustfs`, `postgres` and `unity-catalog` (profile `uc`) | Hive Metastore Thrift (9083), the Unity Catalog REST API (8080, profile `uc`), Spark RPC (master 7077, workers, executors, the driver on 7078 and its block manager on 7079) and the Spark UIs |
| `internal` | `flumendata_internal` | `airflow` and `docker-socket-proxy`, nothing else (profile `orchestration`) | The Docker API calls that the benchmark DAG sends through the proxy (port 2375, not published) |
| `gateway` | `flumendata_gateway` | `caddy`, `superset` and `airflow`, nothing else (profile `gateway`, gateway mode) | The traffic of the gateway to Superset (8088) and Airflow (8080), under the aliases `superset-gw` and `airflow-gw`; a fixed subnet and a fixed address for `caddy` |
| `edge` | `flumendata_edge` | `caddy` and the test probe `gateway-probe`, nothing else (profile `gateway`) | The LAN-like side: a client here has a route to the gateway and to nothing else (`tests/test_15_gateway.py`) |

- `spark-connect` is the only Spark role on both networks. Clients reach it on `default`; the executors reach its driver on `cluster` through the alias `spark-driver`, to which the driver's RPC and block-manager ports are bound, so those ports are not reachable from the client side.
- `rustfs` and `postgres` are on both networks because both sides use them (clients read S3 and log in to PostgreSQL; the metastore and Spark use them as backends).
- `hive-metastore` is on `cluster` only and its port 9083 is never published. PostgreSQL's 5432 is never published either; use `just psql`.
- `unity-catalog` (profile `uc`) is on `cluster` only, like `hive-metastore`, and its port 8080 is never published. Spark reaches it from there; a client container has no route to it.
- The benchmark containers are on `default` only, publish nothing and have no route to the metastore or to Spark's internal RPC. Like every client container they reach Spark Connect and Trino, which have no authentication of their own, and that is a recorded condition ([Compatibility, H11](../reference/compatibility.md)).
- `internal` is a Compose `internal: true` network: it has no route to the internet, and only `airflow` and `docker-socket-proxy` are on it, so JupyterLab, Superset and your notebooks cannot reach the proxy ([Airflow](../services/airflow.md#docker-proxy)).
- `caddy` is on `default` and `cluster` (to reach every upstream: Spark Connect, Trino, JupyterLab and RustFS on `default`, the Spark master UI and the History Server on `cluster`), on `gateway` and on `edge`. Superset and Airflow join `gateway` only in gateway mode, and trust the forwarded client address from the fixed address of `caddy` on it and from nowhere else ([ADR-008](../adr/0008-remote-access.md)).
- Only the endpoints in [Remote Access](remote-access.md) are published to the host.

!!! warning "`default` and `cluster` have outbound internet access"
    Neither of these two networks is `internal`: Docker cannot publish a port from a container whose networks are all internal, and the Spark UIs publish one. Every container on them, including executors that run your code, can therefore open outbound connections. Nothing in the stack downloads anything at runtime, but the network does not prevent it. Closing that path means an egress filter on the host, which is outside the Compose files. There is no egress filter today, and none is planned.

## Start-up order

`just up` ends with `docker compose up -d --wait`. Compose can only wait for a stack that expresses readiness, so every long-running service has a healthcheck that reports real readiness, and the initialization work is done by one-shot services that other services depend on with `condition: service_completed_successfully`:

1. `postgres` becomes healthy, then `postgres-init` runs and exits 0.
2. `rustfs` becomes healthy, then `storage-init` runs and exits 0.
3. `hive-metastore` starts after both one-shots. Its entrypoint runs `schematool -initOrUpgradeSchema` on every start, which creates the schema, upgrades it or does nothing, so a restart never recreates it; then it serves.
4. `spark-master` becomes healthy, then `spark-worker-1`.
5. `spark-connect` starts after the master, the worker, the metastore and `storage-init` are healthy or finished. `spark-history` needs `storage-init`.
6. With `sql` or `bi`, `trino` starts once the metastore is healthy and `storage-init` has finished.
7. With `bi`, `superset-init` runs after `postgres-init`, a healthy `postgres` and a healthy `trino`, and `superset` starts after it exits 0.
8. With `orchestration`, `airflow-init` runs after `postgres-init` and a healthy `postgres`, and `airflow` starts after it exits 0 and after `docker-socket-proxy` has started (it does not wait for the proxy to be healthy: only the benchmark DAG needs it). Airflow does not wait for Spark Connect. `just up` returns when both are healthy, but right after a cold start a task that runs again by itself can start before Spark Connect is ready.

`--wait` returns when every long-running service is healthy and every one-shot has exited with status 0, and fails otherwise (see `WAIT_TIMEOUT` in [Installation](installation.md)). Running `just up` again on a running stack re-runs the one-shots, which are idempotent. A Spark Connect session that exists while the master restarts loses its executors: after the master restarts for any reason, restart the driver too with `docker compose restart spark-connect`.

## Where the data lives

| What | Where | Notes |
|---|---|---|
| Object data: tables, event logs, every bucket | `DATA_DIR/rustfs` on the host (bind mount) | Owned by `HOST_UID` and `HOST_GID`; mode 700; created by `just init` |
| Your notebooks (and JupyterLab's own state under `.jupyter-state/`) | `DATA_DIR/notebooks` on the host (bind mount) | Owned by `HOST_UID` and `HOST_GID`; mode 700; created by `just init`. The examples are in the repository (`notebooks/examples`), mounted read-only |
| PostgreSQL cluster | Named volume `postgres-data` (`flumendata_postgres-data`) | Owned by the image's PostgreSQL user, so it is a volume and not a path under `DATA_DIR` |
| Spark logs, worker directories, shuffle and spill (`spark.local.dir`), S3A upload buffers, Spark Connect upload staging | A named volume per Spark service on `/opt/spark/work-dir`: `spark-master-work`, `spark-worker-1-work`, `spark-worker-2-work`, `spark-connect-work` and `spark-history-work` | On disk, never on tmpfs; the Spark Connect staging directory is cleared at every start |
| Airflow's task logs | Named volume `airflow-logs` (`flumendata_airflow-logs`) | Files older than `AIRFLOW_LOG_RETENTION_DAYS` are deleted; the history of the runs, the users and the connections are in the `airflow` database of PostgreSQL. Your DAG files are in `dags/` of the repository, mounted read-only |
| Scratch space of each container | A size-capped `tmpfs` at `/tmp` | Gone when the container stops |
| The gateway's certificate authority and own certificate | `DATA_DIR/gateway` on the host (bind mount) | Created by `just init`; holds the CA root key of the gateway and, in own-certificate mode, `own-tls/` |
| Hive Metastore | Nothing on disk | Stateless; its schema is in PostgreSQL |

`just down` keeps all of it. `just clean --data` deletes every named volume of the project (the PostgreSQL volume, the benchmark results and data, the Airflow logs and the Spark work directories; the prompt lists them), `DATA_DIR/rustfs`, `DATA_DIR/gateway` (the CA, so clients must trust the new one) and **your notebooks** in `DATA_DIR/notebooks`, after you type the path. PostgreSQL, the benchmark results and the Airflow logs cannot be rebuilt; the rest (the Spark work directories, the staged benchmark data and the benchmark scratch volumes) can.

## Profiles

A plain `just up` starts the core. Optional components are Compose profiles, listed in `compose.yaml`:

| Profile | Meaning |
|---|---|
| `scale` | `spark-worker-2`, the second worker (`just up scale`, or `just scale-on` and `just scale-off` on a running stack) |
| `pipeline` | The pipeline client, run by `just pipeline-run`. Never enabled for `up`: the recipe refuses it |
| `test` | The smoke-test container. Never enabled for `up`: `just test`, its Compose equivalent or the quickstart client runs it on demand, exactly as written, with no extra `run` flags |
| `sql`, `bi` | `sql`: Trino. `bi`: Superset (`superset-init`, `superset`), and it brings Trino by itself, the one service that lists two profiles (`just up bi`) |
| `orchestration` | Airflow (`airflow-init`, `airflow`) and `docker-socket-proxy`: `just up orchestration` |
| `bench` | The engine lab: the data generator (`bench-datagen`), the two runners (`bench-runner`, `bench-runner-2`) and the loader (`bench-load`). Never enabled for `up`: `just bench-data`, `just bench`, `just bench-create` and `just bench-load` handle them, and the benchmark DAG starts a runner that `just bench-create` made |
| `gateway` | `caddy`, the TLS gateway: `just gateway-on` writes it into `COMPOSE_PROFILES` together with the gateway mode file (`COMPOSE_FILE`), and `just up` then starts it |
| `uc` | Reserved for a later phase; no service uses it yet |

You can also set `COMPOSE_PROFILES` in `.env` to start a set of profiles with every `just up`.

## Images

The stack runs two kinds of images, and `compose.yaml` never uses a floating tag:

- **Built locally** by `docker buildx bake` through `just build` (and by `just up` for the stack images, and `just test` for the tests image): `flumendata.local/hive`, `flumendata.local/spark`, `flumendata.local/jupyter`, `flumendata.local/superset` (profile `bi`), `flumendata.local/airflow` (profile `orchestration`), `flumendata.local/bench` (profile `bench`, the engine lab) and `flumendata.local/tests`. Compose runs them with `pull_policy: never`, so it never looks for them in a registry. Their base images are pinned by digest, every JAR and binary is checksum-verified during the build, and Python dependencies come from `uv.lock` files with hashes.
- **Pulled** from a registry by tag and digest, exactly as written in `versions.env`: PostgreSQL, RustFS, Trino (profiles `sql` and `bi`) and the Docker socket proxy (profile `orchestration`).

Every version, digest and checksum lives only in `versions.env`; the [compatibility matrix](../reference/compatibility.md) lists them. See [ADR-005](../adr/0005-compose-include-profiles.md) for the Compose layout and [ADR-006](../adr/0006-reproducibility.md) for the pinning rules.

## Configuration and memory

Configuration files under `conf/` (`conf/hive`, `conf/spark`, `conf/postgres`, `conf/jupyter`, `conf/trino`, `conf/superset`, `conf/airflow`) are mounted read-only into the containers, so an edit takes effect when the service restarts (`docker compose restart <service>`), with no rebuild. The files must be world-readable; `just init` and `just up` check that. Settings that depend on the host (ports, memory, bind addresses) come from `.env`; secrets reach each service only as environment variables of that service.

Every service has a memory limit, and the default profile set fits a 16 GB host. The limits, the measured use and the recommended combinations are in [Host setup](host-setup.md#memory-and-profiles); the sizing rule for the Spark workers is in [Environment Variables](../configuration/environment.md) and [ADR-007](../adr/0007-spark-workers.md).

The engine lab has its own budget, a total of CPUs and memory per scenario (`4x4` and `4x8`), and a round is run on demand, one scenario at a time. It is intended for 16 GB hosts and was measured on a 24 GiB host: in the reference rounds the whole VM used at most 11339 MiB at `4x4` (through the Airflow DAG) and 14325 MiB at `4x8` (with `just bench`), of 24445 MiB. It has not been run on a real 16 GB host, and `4x8` needs a host of about 24 GB. The measured figures per service are in the [plan](../roadmap/v2-plan.md#41-services-profiles-and-memory-budget) and the rules in the [methodology](../benchmark/methodology.md#scenarios).
