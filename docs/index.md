# FlumenData

<div class="fd-hero">
  <img src="assets/images/flumendata-logowithname.png" alt="FlumenData logo">
  <p>A Databricks-like lakehouse for your own machine: Spark, Delta Lake, a Hive Metastore catalog and S3-compatible storage, on Docker Compose.</p>
  <div class="fd-tags">
    <span class="fd-tag trino">Spark Connect</span>
    <span class="fd-tag jupiter">Delta Lake</span>
    <span class="fd-tag healthy">Reproducible</span>
  </div>
</div>

!!! info "Status: FlumenData 2.0 is in progress"
    Phases 1 and 2 of the [FlumenData 2.0 plan](roadmap/v2-plan.md) deliver a reproducible core and the tools on top of it, which you can run today: notebooks, pipelines, SQL and BI. Orchestration, the engine benchmark lab and the authenticated gateway arrive in later phases. Coming from 1.x? Read [Upgrading from 1.x](getting-started/upgrade-from-1x.md).

## What FlumenData is

FlumenData is a lakehouse homelab: the building blocks of a managed data platform, running on one machine you control. Tables are Delta Lake tables stored as files in S3-compatible object storage, a metastore keeps the catalog, and Apache Spark runs the queries. Everything is started with `just` recipes on top of a single Docker Compose project, and everything is pinned: container images by digest, JARs and binaries by checksum, Python dependencies by lockfile. The same repository runs unchanged on WSL2, on Linux installed directly on a PC and on a headless Linux server on your local network.

## What phases 1 and 2 deliver

| Component | Role |
|---|---|
| RustFS | S3-compatible object storage; holds the tables, the event logs and the buckets |
| PostgreSQL | Backend of the Hive Metastore and of Superset (one database and one role per service) |
| Hive Metastore | The catalog: databases and tables, `database.table` namespace |
| Spark master and worker | The Spark standalone cluster (Spark 4.3.0 with Delta Lake 4.5.0); a second worker is available behind the `scale` profile |
| Spark Connect | The single entry point for clients (`sc://localhost:15002`) and the driver through which clients write shared Delta tables |
| Spark History Server | Web UI for finished and rolling applications |
| JupyterLab | Notebooks with the Spark client, a password login, example notebooks and a stress test; VS Code can use it too |
| Spark Declarative Pipelines | A medallion example (bronze, silver, gold) run with `just pipeline-run` |
| Trino | SQL over the same Delta tables, read and write, started with `just up sql` |
| Superset | Dashboards and SQL Lab over Trino, read-only, started with `just up bi` |
| Smoke tests | A pytest suite, run with `just test`, that exercises storage, Delta, the catalog, the cluster, JupyterLab, pipelines, Trino and Superset |
| CI | Lint, image builds, the full stack with its smoke tests, bilingual documentation checks and image scans |

## What comes next

| Phase | Adds |
|---|---|
| 3 | Apache Airflow for orchestration |
| 4 | The engine benchmark lab (the same workload on Spark, Polars, DuckDB and others) |
| 5 | A gateway with authentication for remote access, and a Unity Catalog proof of concept |

The tasks, decisions and acceptance criteria of every phase are in the [FlumenData 2.0 plan](roadmap/v2-plan.md).

## Where to start

1. [Host setup](getting-started/host-setup.md): prepare a WSL2, bare-metal Linux or headless Linux host with Docker, Compose and `just`.
2. [Installation](getting-started/installation.md): clone the repository, run `just init` and `just up`.
3. [Quick Start](getting-started/quickstart.md): open a Spark Connect session and create your first Delta table.

Then open [JupyterLab](services/jupyterlab.md) and run the [example notebooks](guides/example-notebooks.md) (or [use VS Code](guides/vscode.md) as the editor), query the tables with [Trino](services/trino.md) and chart them in [Superset](services/superset.md). Read the [Architecture](getting-started/architecture.md), set up [Remote Access](getting-started/remote-access.md) if the stack runs on another machine, and keep the [Commands](configuration/commands.md) and [Known Limitations](reference/known-limitations.md) pages at hand.

## Documentation map

| Section | What you find there |
|---|---|
| Getting Started | Host setup, installation, quick start, architecture, remote access and the upgrade from 1.x |
| Services | RustFS, PostgreSQL, Hive Metastore, Apache Spark, JupyterLab, Trino and Superset: ports, credentials, data and tuning |
| Configuration | Every variable of `.env` and every `just` recipe |
| Guides | The example notebooks, using VS Code, and how the cluster size and the data size change the time |
| Development | The smoke tests and the CI pipeline |
| Reference | The compatibility matrix with every pinned version, and the known limitations |
| Architecture Decisions | The ADRs that explain why the repository looks the way it does |
| Roadmap | The FlumenData 2.0 plan |
