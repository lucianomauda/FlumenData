# Changelog

The changes of each FlumenData release. The decisions behind them are in the [Architecture Decisions](adr/index.md); the tasks and acceptance criteria are in the [FlumenData 2.0 plan](roadmap/v2-plan.md).

## 2.0.0

FlumenData 2.0.0 rebuilds the stack of 1.x: a reproducible core, the tools of a managed data platform on top of it, an engine benchmark lab and an authenticated gateway for the LAN. The release is tagged `v2.0.0`.

### Highlights

- **A reproducible core.** RustFS (S3), PostgreSQL, the Hive Metastore and a Spark 4.3.0 cluster with Delta Lake 4.5.0 and Spark Connect as the entry point. Every image is pinned by tag and digest, every JAR and binary by checksum; the versions of images, JARs, binaries and host tools are declared in `versions.env`, and Python dependencies are locked with hashes ([ADR-006](adr/0006-reproducibility.md)).
- **The Databricks experience.** JupyterLab with example notebooks (VS Code can use it too), Spark Declarative Pipelines, Trino and Superset.
- **Orchestration.** Airflow with four example DAGs.
- **An engine lab.** The same 22 queries derived from TPC-H on nine engines under one CPU and memory budget ([methodology](benchmark/methodology.md)).
- **One host or many.** The same repository runs on WSL2, on bare-metal Linux and on a headless Linux server on your LAN; a Caddy gateway (`just gateway-on`) is the recommended way in from the LAN: the only one with TLS, and, apart from an SSH tunnel, the only one for the endpoints without their own login (Spark UIs, Spark Connect, Trino). Services with their own login can also be published on the LAN with `BIND_ADDRESS` ([Remote access](getting-started/remote-access.md), [an SSH tunnel](getting-started/remote-access.md#ssh-tunnel), [on the LAN in plain HTTP](getting-started/remote-access.md#lan)).
- **Documentation in English and Portuguese**, with the same structure and content.

### Breaking changes from 1.x

There is no in-place upgrade. [Upgrading from 1.x](getting-started/upgrade-from-1x.md) walks through installing 2.0 next to 1.x, moving the metastore database and the objects, and retiring 1.x. What changes:

- **The command line.** The `flumen` CLI, the Makefile and the tiers 0 to 3 were removed. `just` recipes and one `compose.yaml` with profiles replace them ([Commands](configuration/commands.md), [ADR-005](adr/0005-compose-include-profiles.md)).
- **Object storage.** RustFS replaces MinIO ([ADR-001](adr/0001-rustfs-object-storage.md)). The API and console ports are the same, the data directory is `$DATA_DIR/rustfs`, and the buckets are `lakehouse`, `storage`, `spark-events` and `bench`.
- **PostgreSQL** is no longer published on the host, and each service has its own database and role.
- **Credentials.** There are no default passwords: `just init` generates random secrets into `.env`.
- **Containers and networks.** Containers have no fixed names (`<project>-<service>-1`). The main networks are `flumendata_net` (clients) and `flumendata_cluster` (engines).
- **Same Compose project name and ports as 1.x.** Never run 1.x and 2.0 at the same time.

### What 2.0 adds

**Core** (phases 0 and 1)

- Host bootstrap script that installs Docker Engine, Compose, Buildx and `just` at pinned versions ([Host setup](getting-started/host-setup.md)).
- RustFS with a one-shot that creates the buckets and a least-privilege workload user, so no workload gets the root credentials.
- The Hive Metastore as the catalog ([ADR-002](adr/0002-hive-metastore-catalog.md)).
- A Spark standalone cluster: master, one worker of 4 GB, a second worker behind the `scale` profile ([ADR-007](adr/0007-spark-workers.md)), Spark Connect and a History Server. Python 3.13 runs everywhere PySpark runs ([ADR-011](adr/0011-python-313.md)).
- A smoke-test suite (`just test`) and CI: lint, image builds, the full stack with its tests, bilingual parity and image scans ([Testing and CI](development/testing.md)).
- Images build per target with `docker buildx bake`, and an image is rebuilt only when its own inputs change.

**Notebooks, pipelines, SQL and BI** (phase 2)

- [JupyterLab](services/jupyterlab.md) with a password you choose, the [example notebooks](guides/example-notebooks.md) and [VS Code](guides/vscode.md) as an editor.
- Spark Declarative Pipelines: a medallion example run with `just pipeline-run`.
- [Trino](services/trino.md) over the same Delta tables (`just up sql`) and [Superset](services/superset.md) over Trino (`just up bi`).
- The move from Spark 4.2.1 and Delta 4.4.1 to Spark 4.3.0 and Delta 4.5.0. Delta commits to RustFS use conditional writes, so a second Spark driver (or Trino) that writes the same table collides instead of losing a commit; any other engine still writes a shared table only when nothing else writes it ([ADR-003](adr/0003-spark-delta-connect.md)).

**Orchestration** (phase 3)

- [Airflow](services/airflow.md) (`just up orchestration`): one container with a small supervisor and one memory limit, a login, and four example DAGs run with `just dag-run`: a PySpark job, the medallion pipeline, Delta maintenance and a benchmark trigger ([ADR-004](adr/0004-airflow-orchestration.md)).
- A socket proxy as the only way from Airflow to Docker: it can start, stop, inspect and read the logs of the two benchmark runners, and nothing else.

**The engine lab** (phase 4)

- TPC-H data generated by a pinned `tpchgen-cli` and read from the same Parquet files in RustFS by every engine.
- A harness with nine engines (Spark, Spark local, Polars, pandas, DuckDB, DataFusion, Daft, Sail and Trino) that checks every answer against a reference.
- An isolated runner with a fixed CPU and memory budget per scenario (`4x4` and `4x8`), started with `just bench` or by the Airflow DAG; results go to the Delta table `bench.results`.
- A comparison notebook and a Superset dashboard ([ADR-009](adr/0009-engine-benchmark.md), [methodology](benchmark/methodology.md), [Add an engine](benchmark/add-an-engine.md)).

**The gateway, the security review and Unity Catalog** (phase 5)

- The Caddy gateway (profile `gateway`, `just gateway-on`): TLS, a login on every route, and token authentication for Spark Connect ([ADR-008](adr/0008-remote-access.md)).
- A full security review that led to a global hardening rule and stricter checks in `scripts/check-pins.sh`, and to an upgrade of `libsqlite3-0` in the four Ubuntu-based images. The noble images (Hive, Unity Catalog) also carry the fix for CVE-2026-150246.
- The weekly reproducibility checks, a rebuild of every image with `--no-cache` (job `bake`) and the stale-cache test (job `stale-cache`), take their JARs from the same Maven mirror as the per-push build, so they no longer depend on Maven Central accepting the CI runner, as long as the mirror has the jars; their first run is the first scheduled or manual run on `main` ([Testing and CI](development/testing.md)).
- Unity Catalog 0.8 as an **experiment**, profile `uc`. The proof of concept ended in a no-go as the default catalog, so the Hive Metastore stays the catalog ([ADR-012](adr/0012-unity-catalog.md), [Unity Catalog](services/unity-catalog.md)).

### Security

- **Secure by default on the network.** Services with their own login publish on `BIND_ADDRESS` (loopback by default); endpoints with no authentication (Spark UIs, Spark Connect, Trino) publish only on `LOCAL_BIND_ADDRESS` and reach the LAN only through the gateway ([ADR-008](adr/0008-remote-access.md)).
- **Secrets** are generated by `just init` into `.env`, which is never committed.
- **Hard conditions H1 to H15.** The risks accepted for the scanned images hold only while the conditions of the [compatibility page](reference/compatibility.md) hold, and `scripts/check-pins.sh` refuses a resolved Compose configuration that breaks the conditions it can check (among them the published ports and addresses of H1 and H2, the `pipeline` guard and the non-root part of H3, the Compose parts of H7, most of H11 to H14, and H15). The image builds and `just lint` check more of them. The others are rules of use listed on the compatibility page, for example: do not clone untrusted repositories into JupyterLab, and whoever can write `dags/`, `pipelines/` or `bench/` is an Airflow administrator.
- **Accepted findings have an expiry.** Each finding that the image scan accepts carries an expiry in `.trivyignore.yaml`, generated from the [compatibility page](reference/compatibility.md): 2027-02-04 for the 14 IDs of the Caddy image, and 2027-03-11 (90 days from the review of 2026-12-11) for the other 150. After its date, the blocking scan fails until the IDs are reviewed again.
- Every built image and the Caddy image are scanned in CI: a HIGH or CRITICAL finding that is not an accepted risk fails the job, and MEDIUM and LOW are not gated. The other upstream images get a report that never blocks: weekly, on manual runs, and whenever `versions.env` or the scan scripts change.

### Known limitations

The [Known limitations](reference/known-limitations.md) page lists them, with their workarounds. The ones to know before you start:

- Local data sent through Spark Connect is capped at 64 MiB ([Local data](reference/known-limitations.md#local-data)).
- In a database created with an explicit `LOCATION`, managed tables keep their files after a drop and read empty after a rename, and a dropped table name cannot be created again without a recovery step ([Explicit LOCATION](reference/known-limitations.md#explicit-location)).
- Some pipeline calls silently lose a dependency, SPARK-62332 ([Pipelines](reference/known-limitations.md#pipelines-dependency)).
- Security limits to know: there is no login throttle on the gateway or on JupyterLab; Superset, Airflow and the Spark UIs share one browser origin behind the gateway, an accepted risk under [ADR-008](adr/0008-remote-access.md); a container on the Docker network reaches Spark Connect and Trino without a token ([Behind the gateway](reference/known-limitations.md#gateway)); and the experimental Unity Catalog has no authorization ([Unity Catalog](reference/known-limitations.md#unity-catalog)).
- The core, and the core with `bi` or `orchestration`, run in CI on 16 GB runners. A `4x4` engine-lab round is sized for a 16 GB host by measured use but has not been run on one; `4x8` needs about 24 GB ([methodology](benchmark/methodology.md)).

### After 2.0

The backlog is in section 6 of the [FlumenData 2.0 plan](roadmap/v2-plan.md), including the findings left over from the security review (task 5.2). The main items: MLflow 3, Delta Connect, dbt, slimmer images, JupyterLab hardening, Superset multi-catalog and a documentation move to Zensical once it has native i18n.
