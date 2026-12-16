# FlumenData

<p align="center">
  <img src="docs/assets/images/flumendata-logowithname.png" alt="FlumenData" width="360">
</p>

<p align="center"><strong>A Databricks-like lakehouse homelab: Spark, Delta Lake, a Hive Metastore catalog and S3-compatible storage on Docker Compose</strong></p>

<p align="center">
  <a href="https://lucianomauda.github.io/FlumenData/">Documentation</a> ·
  <a href="docs/getting-started/host-setup.md">Host setup</a> ·
  <a href="docs/getting-started/installation.md">Installation</a> ·
  <a href="./README_PT.md">Português</a>
</p>

## What is FlumenData?

FlumenData runs the building blocks of a managed data platform on one machine you control: Spark with Delta Lake, a catalog, S3-compatible object storage, notebooks, SQL and BI, and later orchestration and an engine benchmark lab. Everything is pinned (images by digest, JARs by checksum, Python by lockfile) and runs unchanged on WSL2, on bare-metal Linux and on a headless Linux server on your LAN.

## Status

**FlumenData 2.0 is in progress** on the `v2` branch. Phase 1, the reproducible core, delivers RustFS, PostgreSQL, the Hive Metastore, Spark 4.3.0 with Delta Lake 4.5.0 (master, workers, Spark Connect, History Server), smoke tests and CI. Phase 2 adds JupyterLab with example notebooks (also usable from VS Code), Spark Declarative Pipelines, Trino (`just up sql`) and Superset (`just up bi`). Airflow, the benchmark lab and the authenticated gateway arrive in later phases; see the [plan](docs/roadmap/v2-plan.md). Coming from 1.x? Read [Upgrading from 1.x](docs/getting-started/upgrade-from-1x.md).

## Requirements

- A Linux host: WSL2, bare-metal Linux or a headless server (Ubuntu 24.04 or 26.04, Debian 12 or 13).
- 16 GB of RAM for the default profile set, and 30 GB of free disk.
- Docker Engine, Compose, Buildx and `just`: [`scripts/bootstrap-host.sh`](docs/getting-started/host-setup.md) installs them at the pinned versions.

## Quick start

```bash
git clone --branch v2 https://github.com/lucianomauda/FlumenData.git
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
- [JupyterLab](docs/services/jupyterlab.md), [Trino](docs/services/trino.md) and [Superset](docs/services/superset.md)
- [Commands](docs/configuration/commands.md)
- [Known limitations](docs/reference/known-limitations.md)

## License

This project is licensed under the MIT License; see the [LICENSE](LICENSE) file.
