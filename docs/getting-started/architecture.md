# Architecture

FlumenData is one Docker Compose project, `flumendata`. `compose.yaml` includes the fragments in `compose/` (database, storage, catalog, Spark, JupyterLab and the smoke tests), shared settings live in `compose/_common.yaml`, and configuration files live in `conf/`. This page describes what phase 1 runs and how the parts connect. The full plan, including the services that arrive in later phases, is in the [FlumenData 2.0 plan](../roadmap/v2-plan.md).

## Overview

```mermaid
graph TB
    U[Client: PySpark shell, tests, browser]

    subgraph both["Both networks"]
        SC[spark-connect :15002]
        S3[(rustfs :9000 :9001)]
        PG[(postgres :5432)]
    end

    subgraph cluster["cluster network - the engine"]
        SM[spark-master]
        W1[spark-worker-1]
        W2[spark-worker-2 - profile scale]
        HS[spark-history]
        HMS[hive-metastore :9083]
    end

    JL[jupyterlab :8888 - client network]

    U -->|Spark Connect| SC
    U -->|S3 API| S3
    U -->|browser or VS Code, password| JL
    JL -->|Spark Connect| SC
    JL -->|S3 API| S3
    SC --> SM
    SM --> W1
    SM --> W2
    SC --> HMS
    HMS --> PG
    HMS --> S3
    W1 --> S3
    W2 --> S3
    SC --> S3
    HS --> S3
    PGI[postgres-init] -.-> PG
    SI[storage-init] -.-> S3
```

## Components

| Service | What it does | Image |
|---|---|---|
| `postgres` | The relational store; today it holds the Hive Metastore database. One database and one role per service | pulled, pinned by digest |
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
| `tests` | The smoke tests, profile `test`, run on demand only by `just test`, its Compose equivalent or the [quickstart](quickstart.md) client, exactly as written (hard condition H7) | built locally |

Spark Connect is where every client writes shared tables. Delta 4.5 commits to S3 with a conditional create that RustFS enforces, so if a second Spark driver writes a table anyway, its colliding commit is refused and retried instead of lost. Spark Connect stays the one writer by rule. Only concurrent appends were tested. Trino writes a shared table only when nothing else writes it, as a precaution (a race with Spark has not been tested here; for an engine without conditional writes it is a hard rule) ([ADR-003](../adr/0003-spark-delta-connect.md)). The cost of the single entry point is that its memory is shared by every session; see [Known Limitations](../reference/known-limitations.md#local-data). The pinned version of every component is in the [compatibility matrix](../reference/compatibility.md).

## Networks

The stack has two bridge networks. The split is a segmentation boundary: a client container cannot reach the metastore or Spark's internal RPC because it has no route to them, not because a firewall rule says no.

| Network | Compose name | Who is on it | What travels on it |
|---|---|---|---|
| `default` | `flumendata_net` | `spark-connect`, `rustfs`, `postgres`, the one-shots, and every client container (`jupyterlab`, and `tests` when it runs) | Spark Connect (15002), the S3 API (9000) and PostgreSQL logins |
| `cluster` | `flumendata_cluster` | `hive-metastore`, every Spark role, `rustfs` and `postgres` | Hive Metastore Thrift (9083), Spark RPC (master 7077, workers, executors, the driver on 7078 and its block manager on 7079) and the Spark UIs |

- `spark-connect` is the only Spark role on both networks. Clients reach it on `default`; the executors reach its driver on `cluster` through the alias `spark-driver`, to which the driver's RPC and block-manager ports are bound, so those ports are not reachable from the client side.
- `rustfs` and `postgres` are on both networks because both sides use them (clients read S3 and log in to PostgreSQL; the metastore and Spark use them as backends).
- `hive-metastore` is on `cluster` only and its port 9083 is never published. PostgreSQL's 5432 is never published either; use `just psql`.
- Only the endpoints in [Remote Access](remote-access.md) are published to the host.

!!! warning "Both networks have outbound internet access"
    Neither network is `internal`: Docker cannot publish a port from a container whose networks are all internal, and the Spark UIs publish one. Every container, including executors that run your code, can therefore open outbound connections. Nothing in the stack downloads anything at runtime, but the network does not prevent it. Closing that path means an egress filter on the host, which is outside the Compose files. There is no egress filter today, and none is planned.

## Start-up order

`just up` ends with `docker compose up -d --wait`. Compose can only wait for a stack that expresses readiness, so every long-running service has a healthcheck that reports real readiness, and the initialization work is done by one-shot services that other services depend on with `condition: service_completed_successfully`:

1. `postgres` becomes healthy, then `postgres-init` runs and exits 0.
2. `rustfs` becomes healthy, then `storage-init` runs and exits 0.
3. `hive-metastore` starts after both one-shots. Its entrypoint runs `schematool -initOrUpgradeSchema` on every start, which creates the schema, upgrades it or does nothing, so a restart never recreates it; then it serves.
4. `spark-master` becomes healthy, then `spark-worker-1`.
5. `spark-connect` starts after the master, the worker, the metastore and `storage-init` are healthy or finished. `spark-history` needs `storage-init`.

`--wait` returns when every long-running service is healthy and every one-shot has exited with status 0, and fails otherwise (see `WAIT_TIMEOUT` in [Installation](installation.md)). Running `just up` again on a running stack re-runs the one-shots, which are idempotent. A Spark Connect session that exists while the master restarts loses its executors: after the master restarts for any reason, restart the driver too with `docker compose restart spark-connect`.

## Where the data lives

| What | Where | Notes |
|---|---|---|
| Object data: tables, event logs, every bucket | `DATA_DIR/rustfs` on the host (bind mount) | Owned by `HOST_UID` and `HOST_GID`; mode 700; created by `just init` |
| Your notebooks (and JupyterLab's own state under `.jupyter-state/`) | `DATA_DIR/notebooks` on the host (bind mount) | Owned by `HOST_UID` and `HOST_GID`; mode 700; created by `just init`. The examples are in the repository (`notebooks/examples`), mounted read-only |
| PostgreSQL cluster | Named volume `postgres-data` (`flumendata_postgres-data`) | Owned by the image's PostgreSQL user, so it is a volume and not a path under `DATA_DIR` |
| Spark logs, worker directories, shuffle and spill (`spark.local.dir`), S3A upload buffers, Spark Connect upload staging | A named volume per Spark service on `/opt/spark/work-dir`: `spark-master-work`, `spark-worker-1-work`, `spark-worker-2-work`, `spark-connect-work` and `spark-history-work` | On disk, never on tmpfs; the Spark Connect staging directory is cleared at every start |
| Scratch space of each container | A size-capped `tmpfs` at `/tmp` | Gone when the container stops |
| Hive Metastore | Nothing on disk | Stateless; its schema is in PostgreSQL |

`just down` keeps all of it. `just clean --data` deletes the PostgreSQL volume, `DATA_DIR/rustfs` and **your notebooks** in `DATA_DIR/notebooks`, after you type the path. The Spark work-directory volumes are removed by `just clean --data` as well; they hold only regenerable files.

## Profiles

A plain `just up` starts the core. Optional components are Compose profiles, listed in `compose.yaml`:

| Profile | Meaning |
|---|---|
| `scale` | `spark-worker-2`, the second worker (`just up scale`, or `just scale-on` and `just scale-off` on a running stack) |
| `test` | The smoke-test container. Never enabled for `up`: `just test`, its Compose equivalent or the quickstart client runs it on demand, exactly as written, with no extra `run` flags (hard condition H7) |
| `sql`, `bi` | `sql`: Trino. `bi`: Superset (`superset-init`, `superset`), and it brings Trino by itself, the one service that lists two profiles (`just up bi`) |
| `orchestration`, `bench`, `gateway`, `uc` | Reserved for later phases; no service uses them yet |

You can also set `COMPOSE_PROFILES` in `.env` to start a set of profiles with every `just up`.

## Images

The stack runs two kinds of images, and `compose.yaml` never uses a floating tag:

- **Built locally** by `docker buildx bake` through `just build` (and by `just up` for the stack images, and `just test` for the tests image): `flumendata.local/hive`, `flumendata.local/spark`, `flumendata.local/jupyter`, `flumendata.local/superset` (profile `bi`) and `flumendata.local/tests`. Compose runs them with `pull_policy: never`, so it never looks for them in a registry. Their base images are pinned by digest, every JAR and binary is checksum-verified during the build, and Python dependencies come from `uv.lock` files with hashes.
- **Pulled** from a registry by tag and digest, exactly as written in `versions.env`: PostgreSQL, RustFS and Trino (profiles `sql` and `bi`).

Every version, digest and checksum lives only in `versions.env`; the [compatibility matrix](../reference/compatibility.md) lists them. See [ADR-005](../adr/0005-compose-include-profiles.md) for the Compose layout and [ADR-006](../adr/0006-reproducibility.md) for the pinning rules.

## Configuration and memory

Configuration files under `conf/` (`conf/hive`, `conf/spark`, `conf/postgres`, `conf/jupyter`, `conf/trino`, `conf/superset`) are mounted read-only into the containers, so an edit takes effect when the service restarts (`docker compose restart <service>`), with no rebuild. The files must be world-readable; `just init` and `just up` check that. Settings that depend on the host (ports, memory, bind addresses) come from `.env`; secrets reach each service only as environment variables of that service.

Every service has a memory limit, and the default profile set fits a 16 GB host. The limits, the measured use and the recommended combinations are in [Host setup](host-setup.md#memory-and-profiles); the sizing rule for the Spark workers is in [Environment Variables](../configuration/environment.md) and [ADR-007](../adr/0007-spark-workers.md).
