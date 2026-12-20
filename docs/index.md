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

!!! info "Status: FlumenData 2.0 is in progress"
    Phases 1 and 2 of the [FlumenData 2.0 plan](roadmap/v2-plan.md) deliver a reproducible core and the tools on top of it, which you can run today: notebooks, pipelines, SQL and BI. Phase 3 adds orchestration with Airflow (`just up orchestration`) and four example DAGs: a PySpark job, the medallion pipeline, Delta maintenance and a benchmark trigger. Phase 4 adds the engine lab, which runs the same 22 queries derived from TPC-H on nine engines under one CPU and memory budget (`just bench`; see the [methodology](benchmark/methodology.md)), with a notebook and a Superset dashboard for the results. Phase 5 adds the Caddy gateway (`just gateway-on`), which serves the stack on the LAN over TLS with a login on every route ([Remote access](getting-started/remote-access.md)). Coming from 1.x? Read [Upgrading from 1.x](getting-started/upgrade-from-1x.md).

## What FlumenData is

FlumenData is a lakehouse homelab: the building blocks of a managed data platform, running on one machine you control. Tables are Delta Lake tables stored as files in S3-compatible object storage, a metastore keeps the catalog, and Apache Spark runs the queries. Everything is started with `just` recipes on top of a single Docker Compose project, and everything is pinned: container images by digest, JARs and binaries by checksum, Python dependencies by lockfile. The same repository runs unchanged on WSL2, on Linux installed directly on a PC and on a headless Linux server on your local network.

## What you can run today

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

## What comes next

| Phase | Adds |
|---|---|
| 5 | A gateway with authentication for remote access (`just gateway-on`, [Remote access](getting-started/remote-access.md#gateway)), and a Unity Catalog proof of concept |

With all the phases done, the services will connect like this:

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

The colours are those of the diagram of today. The purple box with a dashed border is Unity Catalog. The gateway (`just gateway-on`) also fronts the Spark UIs, Spark Connect, Trino and RustFS. The Unity Catalog proof of concept is done: the recommendation is no-go as the default catalog, so the Hive Metastore stays the catalog and Unity Catalog remains an optional experimental profile, `uc` ([Unity Catalog](services/unity-catalog.md), [ADR-012](adr/0012-unity-catalog.md)).

The tasks, decisions and acceptance criteria of every phase are in the [FlumenData 2.0 plan](roadmap/v2-plan.md).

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
| Roadmap | The FlumenData 2.0 plan |
