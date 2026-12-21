# FlumenData

<div class="fd-hero">
  <img src="assets/images/flumendata-vertical-on-dark.svg" alt="FlumenData logo">
  <p>A Databricks-like lakehouse for your own machine: Spark, Delta Lake, a Hive Metastore catalog and S3-compatible storage, on Docker Compose.</p>
  <div class="fd-tags">
    <span class="fd-tag blue">Spark Connect</span>
    <span class="fd-tag mint">Delta Lake</span>
    <span class="fd-tag violet">Reproducible</span>
  </div>
</div>

!!! info "Status: FlumenData 2.0.0"
    FlumenData 2.0.0 is a reproducible core (RustFS, PostgreSQL, the Hive Metastore and Spark 4.3.0 with Delta Lake 4.5.0) and the tools on top of it: notebooks, pipelines, SQL and BI, orchestration with Airflow (`just up orchestration`), the engine lab, which runs the same 22 queries derived from TPC-H on nine engines under one CPU and memory budget (`just bench`; see the [methodology](benchmark/methodology.md)), and the Caddy gateway (`just gateway-on`), which serves the stack on the LAN over TLS with a login on every route ([Remote access](getting-started/remote-access.md)). Unity Catalog is an experimental profile, not the catalog. See the [Changelog](changelog.md) for everything in the release. Coming from 1.x? Read [Upgrading from 1.x](getting-started/upgrade-from-1x.md).

## What FlumenData is

FlumenData is a lakehouse homelab: the building blocks of a managed data platform, running on one machine you control. Tables are Delta Lake tables stored as files in S3-compatible object storage, a metastore keeps the catalog, and Apache Spark runs the queries. Everything is started with `just` recipes on top of a single Docker Compose project, and everything is pinned: container images by digest, JARs and binaries by checksum, Python dependencies by lockfile. The same repository runs unchanged on WSL2, on Linux installed directly on a PC and on a headless Linux server on your local network.

## What you can run

| Component | Role |
|---|---|
| RustFS | S3-compatible object storage; holds the tables, the event logs and the buckets |
| PostgreSQL | Backend of the Hive Metastore, of Superset and of Airflow (one database and one role per service) |
| Hive Metastore | The catalog: databases and tables, `database.table` namespace |
| Spark master and worker | The Spark standalone cluster (Spark 4.3.0 with Delta Lake 4.5.0); a second worker is available behind the `scale` profile |
| Spark Connect | The single entry point for clients (`sc://localhost:15002`) and the driver through which clients write shared Delta tables |
| Spark History Server | Web UI for finished and rolling applications |
| JupyterLab | Notebooks with the Spark client, a password login, example notebooks and a stress test; VS Code can use it too |
| Spark Declarative Pipelines | A medallion example (bronze, silver, gold) run with `just pipeline-run` |
| Trino | SQL over the same Delta tables, read and write, started with `just up sql` |
| Superset | Dashboards and SQL Lab over Trino, read-only, started with `just up bi` |
| Airflow | Orchestration: DAGs that run on a schedule or on demand and reach Spark through Spark Connect, with a password login, started with `just up orchestration`; four example DAGs run with `just dag-run` |
| Engine lab | The same 22 TPC-H-derived queries on nine engines under one CPU and memory budget, run with `just bench` or by an Airflow DAG; results in a Delta table, a notebook and a Superset dashboard |
| Caddy gateway | The recommended way in from the LAN: the only one with TLS, and, apart from an [SSH tunnel](getting-started/remote-access.md#ssh-tunnel), the only one for the endpoints without their own login (Spark UIs, Spark Connect, Trino). Turned on with `just gateway-on` and started by the next `just up` |
| Unity Catalog | Experimental, off by default (`just up uc`); a no-go as the default catalog, see [ADR-012](adr/0012-unity-catalog.md) |
| Smoke tests | A pytest suite, run with `just test`, that exercises storage, Delta, the catalog, the cluster, JupyterLab, pipelines, Trino, Superset and Airflow |
| CI | Lint, image builds, the full stack with its smoke tests, bilingual documentation checks and image scans |

## How the services connect

```mermaid
graph TB
    GATEWAY["Caddy gateway<br/>TLS, login · profile gateway"]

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

    GATEWAY --> JUPYTER
    GATEWAY --> SUPERSET
    GATEWAY --> AIRFLOW
    GATEWAY --> MASTER
    GATEWAY --> HISTORY
    GATEWAY --> CONNECT
    GATEWAY --> TRINO
    GATEWAY --> RUSTFS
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
    class PIPE,SUPERSET,AIRFLOW,PROXY,TRINO,LAB optional
    class POSTGRES,RUSTFS store
    class GATEWAY optional
    class tools,engines,foundation layer
    class spark group
```

Green-blue services are the core and grey ones store the data; `just up` always starts both. Blue ones are optional. An arrow goes from the service that makes a request to the one that serves it; Spark Connect and the workers talk in both directions. The [Architecture](getting-started/architecture.md) page has the networks, the ports and the start-up order.

The experimental Unity Catalog server (profile `uc`) is not in the diagram on purpose: the proof of concept ended in a no-go as the default catalog, so nothing depends on it ([Unity Catalog](services/unity-catalog.md), [ADR-012](adr/0012-unity-catalog.md)). The tasks, decisions and acceptance criteria of every phase are in the [FlumenData 2.0 plan](roadmap/v2-plan.md).

## Where to start

1. [Host setup](getting-started/host-setup.md): prepare a WSL2, bare-metal Linux or headless Linux host with Docker, Compose and `just`.
2. [Installation](getting-started/installation.md): clone the repository, run `just init` and `just up`.
3. [Quick Start](getting-started/quickstart.md): open a Spark Connect session and create your first Delta table.

Then open [JupyterLab](services/jupyterlab.md) and run the [example notebooks](guides/example-notebooks.md) (or [use VS Code](guides/vscode.md) as the editor), query the tables with [Trino](services/trino.md), chart them in [Superset](services/superset.md) and schedule jobs with [Airflow](services/airflow.md). Read the [Architecture](getting-started/architecture.md), set up [Remote Access](getting-started/remote-access.md) if the stack runs on another machine, and keep the [Commands](configuration/commands.md) and [Known Limitations](reference/known-limitations.md) pages at hand.

## Documentation map

| Section | What you find there |
|---|---|
| Getting Started | Host setup, installation, quick start, architecture, remote access and the upgrade from 1.x |
| Services | RustFS, PostgreSQL, Hive Metastore, Apache Spark, JupyterLab, Trino, Superset and Airflow: ports, credentials, data and tuning |
| Configuration | Every variable of `.env` and every `just` recipe |
| Guides | The example notebooks, using VS Code, and how the cluster size and the data size change the time |
| Development | The smoke tests and the CI pipeline |
| Reference | The compatibility matrix with every pinned version, and the known limitations |
| Architecture Decisions | The ADRs that explain why the repository looks the way it does |
| Roadmap | The FlumenData 2.0 plan and the [Changelog](changelog.md) |
