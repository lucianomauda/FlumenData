# FlumenData

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/images/flumendata-on-dark.svg">
    <img src="docs/assets/images/flumendata-on-light.svg" alt="FlumenData" width="360">
  </picture>
</p>

<p align="center"><strong>A Databricks-like lakehouse homelab: Spark, Delta Lake, a Hive Metastore catalog and S3-compatible storage on Docker Compose</strong></p>

<p align="center">
  <a href="https://lucianomauda.github.io/FlumenData/">Documentation</a> ·
  <a href="docs/getting-started/host-setup.md">Host setup</a> ·
  <a href="docs/getting-started/installation.md">Installation</a> ·
  <a href="./README_PT.md">Português</a>
</p>

## What is FlumenData?

FlumenData runs the building blocks of a managed data platform on one machine you control: Spark with Delta Lake, a catalog, S3-compatible object storage, notebooks, SQL, BI and orchestration, and an engine benchmark lab. Everything is pinned (images by digest, JARs by checksum, Python by lockfile) and runs unchanged on WSL2, on bare-metal Linux and on a headless Linux server on your LAN.

## Status

**FlumenData 2.0.0.** A reproducible core (RustFS, PostgreSQL, the Hive Metastore, Spark 4.3.0 with Delta Lake 4.5.0: master, workers, Spark Connect, History Server), with smoke tests and CI. On top of it: JupyterLab with example notebooks (also usable from VS Code), Spark Declarative Pipelines, Trino (`just up sql`), Superset (`just up bi`), and Airflow (`just up orchestration`) with four example DAGs. The engine lab runs the same 22 queries derived from TPC-H on nine engines under one CPU and memory budget (`just bench`; see the [methodology](docs/benchmark/methodology.md)), with a notebook and a Superset dashboard for the results. The Caddy gateway (`just gateway-on`) serves the stack on the LAN over TLS with a login on every route ([Remote access](docs/getting-started/remote-access.md)). Unity Catalog is an experimental profile (`uc`), not the catalog ([ADR-012](docs/adr/0012-unity-catalog.md)). Read the [Changelog](docs/changelog.md) for the whole release and the [plan](docs/roadmap/v2-plan.md) for the decisions. Coming from 1.x? Read [Upgrading from 1.x](docs/getting-started/upgrade-from-1x.md).

## Architecture

How the services connect to each other.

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

Green-blue services are the core and grey ones store the data; `just up` always starts both. Blue ones are optional. An arrow goes from the service that makes a request to the one that serves it; Spark Connect and the workers talk in both directions. Networks, ports and start-up order are on the [Architecture](docs/getting-started/architecture.md) page.

The experimental Unity Catalog server (profile `uc`) is not in the diagram on purpose: the proof of concept ended in a no-go as the default catalog, so nothing depends on it ([Unity Catalog](docs/services/unity-catalog.md), [ADR-012](docs/adr/0012-unity-catalog.md)).

## Requirements

- A Linux host: WSL2, bare-metal Linux or a headless server (Ubuntu 24.04 or 26.04, Debian 12 or 13).
- 16 GB of RAM for the default profile set, and 30 GB of free disk.
- Docker Engine, Compose, Buildx and `just`: [`scripts/bootstrap-host.sh`](docs/getting-started/host-setup.md) installs them at the pinned versions.

## Quick start

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
just init   # .env with random secrets and the data directory
just up     # builds the images, starts the stack and waits until it is healthy
just test   # smoke tests against the running stack
```

Then follow the [Quick Start](docs/getting-started/quickstart.md) to create your first Delta table.

## Documentation

The 2.0 documentation is published at <https://lucianomauda.github.io/FlumenData/>, in English and Portuguese. The main pages, also readable here in the repository:

- [Host setup](docs/getting-started/host-setup.md)
- [Installation](docs/getting-started/installation.md)
- [Quick Start](docs/getting-started/quickstart.md)
- [Architecture](docs/getting-started/architecture.md)
- [Remote access](docs/getting-started/remote-access.md)
- [JupyterLab](docs/services/jupyterlab.md), [Trino](docs/services/trino.md), [Superset](docs/services/superset.md) and [Airflow](docs/services/airflow.md)
- [Commands](docs/configuration/commands.md)
- [Benchmark methodology](docs/benchmark/methodology.md)
- [Known limitations](docs/reference/known-limitations.md)
- [Changelog](docs/changelog.md)

## License

This project is licensed under the MIT License; see the [LICENSE](LICENSE) file.
