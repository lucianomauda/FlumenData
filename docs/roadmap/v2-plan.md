# FlumenData 2.0 — Modernization plan

> **Status:** approved for execution · **Integration branch:** `v2` · **Updated:** 2026-12-11
>
> This document is the source of truth for the 1.x → 2.0 migration. Each task has an executor agent, reviewers and acceptance criteria. The Portuguese version ([v2-plan.pt.md](v2-plan.pt.md)) must be kept in parity.

---

## 1. Goals

1. **"Databricks-like" homelab environment**, reproducible on any machine: notebooks connected to a Spark cluster, Delta tables, a catalog, declarative pipelines, SQL and dashboards.
2. **Engine comparison lab**: run the same workload (TPC-H) on Spark, Polars, pandas, DuckDB and other engines, with equivalent resources and recorded results.
3. **Orchestration** of pipelines, maintenance and benchmarks with Apache Airflow.
4. **Run on three kinds of host** without code changes:
   - WSL2 on Windows (current setup, distro `flumendata`);
   - Linux installed directly on the PC;
   - headless Linux server accessed from another computer on the local network.

## 2. Non-negotiable principles

| # | Principle | How it is verified |
|---|---|---|
| P1 | **Bilingual** — all documentation exists in EN (`*.md`) and PT (`*.pt.md`); README and README_PT in parity | Parity check in CI + `docs-reviewer` |
| P2 | **Pinned versions** — images by tag **and** digest, Python via lockfile with hashes, JARs with checksums, no downloads at runtime | `reproducibility-reviewer` + CI |
| P3 | **Single source of versions** — `versions.env` is the only place where versions are declared | `reproducibility-reviewer` |
| P4 | **Host-agnostic** — nothing WSL-specific in the core; WSL is just one chapter of the documentation | `architecture-reviewer` |
| P5 | **Secure by default on the network** — ports bound to `127.0.0.1` by default; when exposed on the LAN, every UI requires authentication; secrets are randomly generated | `security-reviewer` |
| P6 | **Fits the hardware** — every service has a memory limit; the default profile fits in 16 GB | `architecture-reviewer` + QA |
| P7 | **Commits without co-authorship** — Conventional Commits, no `Co-Authored-By` trailers or AI attribution | Configured in `.claude/settings.json` + orchestrator review |

## 3. Architecture decisions

| ID | Decision | Alternatives considered | Rationale |
|---|---|---|---|
| ADR-001 | **RustFS 1.0.x** replaces MinIO | SeaweedFS (fallback), Garage | MinIO Community archived and its images removed from Docker Hub (Sep/2026). RustFS is the closest thing to a drop-in: S3 API, web console, Apache-2.0, GA on Sep 16, 2026. S3A/Delta validation right in task 1.2; if it fails, SeaweedFS |
| ADR-002 | **Hive Metastore 4.2.1** in phases 1–4; **Unity Catalog OSS 0.7** as a proof of concept in phase 5 | Unity Catalog from phase 1; Iceberg + Lakekeeper/Polaris | HMS keeps Trino 100% functional (Delta read and write). Open-source Trino removed the UC integration in version 473; UC is evaluated in isolation before becoming the default |
| ADR-003 | **Spark 4.2.1 + Delta 4.4.1**, with **Spark Connect** as the entry point; shared Delta tables are written by **one driver only — the Spark Connect server** (notebooks, pipelines, Airflow jobs and benchmark result writes go through `sc://spark-connect:15002`); any other writer — a second Spark driver, Trino, a benchmark engine — may write a shared table only when nothing else writes that table at the same time | Spark 4.3.0 | Delta 4.5 (which supports Spark 4.3) is still an RC. Migrating to 4.3 stays in the backlog. Delta's S3 log store only serializes commits inside one driver JVM; concurrent drivers writing the same table can lose data |
| ADR-004 | **Airflow 3.4** (LocalExecutor, profile `orchestration`) | Dagster, Prefect, Kestra | User preference, market adoption and the analogy with Databricks Jobs. Runs in a single container (`airflow standalone`) to fit in memory; splitting the components is a documented option. Dagster is documented as a lightweight alternative |
| ADR-005 | **One `compose.yaml` with `include` + `profiles`**, static configs, credentials via environment variables, one-shot init jobs, `just` as the CLI | Keep the Python CLI + 4 compose files | Compose v5 already handles ordering, healthchecks and initialization. The Python CLI and template rendering are no longer needed |
| ADR-006 | **Reproducibility**: `versions.env` + digests + `docker buildx bake` + `ADD --checksum` + `uv.lock` + Renovate + CI | Pin tags only | Tags can be republished or removed (lesson learned from MinIO); digests and checksums don't change |
| ADR-007 | **2 Spark workers with 4 GB each**, with **worker 2 off by default** (profile `scale`) | 2 workers always on | Demonstrates Spark parallelism without exceeding WSL's current 16 GB. Enabled with a flag once more memory is available |
| ADR-008 | **Remote access**: configurable `BIND_ADDRESS` (natively authenticated services and the gateway), `LOCAL_BIND_ADDRESS` (endpoints without authentication: Spark UIs, Spark Connect, Trino — loopback by default) and `PUBLIC_HOST`; reverse proxy for the Spark UI; optional Caddy gateway with authentication (profile `gateway`) | Expose every port with one variable | A server on the LAN is a first-class scenario; endpoints without authentication must never reach the LAN except through the gateway — unauthenticated Spark Connect would let any LAN device run code with the workload's S3 credentials |
| ADR-009 | **Benchmark**: TPC-H data generated with `tpchgen-cli`, custom Python harness, each engine in a container with the **same CPU and memory limits** | Compare without limits | Fair and repeatable comparison; results stored in a Delta table |
| ADR-010 | **Docs**: Material for MkDocs + `mkdocs-static-i18n`, pinned via `uv` | Migrate to Zensical right away | Zensical doesn't have native i18n yet; migrate once it does |
| ADR-011 | **Python 3.13 everywhere PySpark runs** (Spark workers and Connect server, Jupyter, Airflow, bench, tests). The Spark image uses the official variant without Python plus CPython 3.13 from python-build-standalone (checksum-verified) | Python 3.10 from the official Spark image | Python 3.10 reached end of life in Oct/2026 and Airflow 3.4 requires 3.11+. Client and server must share the Python minor for UDFs. Superset is independent (Python 3.12) because it never runs PySpark |

The full decisions live in `docs/adr/` (EN + PT), one per file: the ADRs implemented in phases 0–1 are written in task 1.9; later ones together with the tasks that implement them.

## 4. Target architecture

```mermaid
graph TB
    subgraph clients["Clients (browser / VS Code / another PC on the LAN)"]
        U[User]
    end

    subgraph gateway["profile: gateway (optional)"]
        CADDY[Caddy<br/>auth + routing]
    end

    subgraph core["core (always on)"]
        JUP[JupyterLab<br/>pyspark-client]
        SC[Spark Connect<br/>:15002]
        SM[Spark Master]
        W1[Worker 1<br/>4 GB]
        HS[Spark History Server]
        HMS[Hive Metastore 4.2.1]
        PG[(PostgreSQL 18.7)]
        S3[(RustFS<br/>S3)]
    end

    subgraph optional["optional profiles"]
        W2[Worker 2 · scale]
        TR[Trino 484 · sql]
        SS[Superset 6.1 · bi]
        AF[Airflow 3.4 · orchestration]
        BR[Bench runner · bench]
        UC[Unity Catalog 0.7 · uc]
    end

    U --> CADDY
    U --> JUP
    CADDY --> JUP & SM & HS & TR & SS & AF & S3
    JUP --> SC
    AF --> SC
    AF --> BR
    SC --> SM
    SM --> W1 & W2
    SC --> HMS
    TR --> HMS
    SS --> TR
    HMS --> PG
    AF --> PG
    SS --> PG
    SC --> S3
    W1 --> S3
    W2 --> S3
    TR --> S3
    HS --> S3
    BR --> S3
```

### 4.1 Services, profiles and memory budget

| Service | Profile | Memory limit | Notes |
|---|---|---|---|
| postgres | core | 512 MB | separate databases: `metastore`, `superset`, `airflow` |
| rustfs | core | 512 MB | buckets `lakehouse`, `storage`, `spark-events`, `bench` |
| storage-init | core (one-shot) | 128 MB | creates the buckets and the least-privilege workload user, then exits |
| postgres-init | core (one-shot) | 128 MB | idempotently creates/updates the service roles and databases on every `up`, then exits |
| hive-metastore | core | 1 GB | schema via `schematool`, TCP healthcheck on 9083 |
| spark-master | core | 512 MB | UI with reverse proxy enabled |
| spark-worker-1 | core | 4 GB + 512 MB | limit `SPARK_WORKER_MEM_LIMIT`; one executor, heap 3 GB (`SPARK_EXECUTOR_MEMORY`, also what the worker offers) + capped off-heap + Python workers + daemon; 2–4 cores (`SPARK_WORKER_CORES`) |
| spark-connect | core | 2.5 GB | session driver (heap 1.25 GB + capped off-heap); dynamic allocation from 0 executors releases idle ones |
| spark-history | core | 768 MB | event logs in `s3a://spark-events/`, rolled every 10 MB, deleted after 14 days; at most 10 applications in memory |
| jupyterlab | core | 1 GB | no local Java/Spark |
| **Core subtotal** | | **≈ 11.3 GB** | fits in WSL's current 16 GB |
| spark-worker-2 | `scale` | 4 GB + 512 MB | same as worker 1; enable when more memory is available |
| trino | `sql` | 3 GB | |
| superset (+ init) | `bi` | 1 GB | requires `sql` |
| airflow (+ init) | `orchestration` | 1.5 GB | `airflow standalone`, LocalExecutor |
| docker-socket-proxy | `orchestration` | 64 MB | lets Airflow launch the benchmark containers with minimal permissions |
| bench runner | `bench` | same as the resources of the cluster being compared | run on demand |
| caddy | `gateway` | 128 MB | |
| unity-catalog | `uc` | 1 GB | proof of concept only |

**Recommended combinations:**
- **16 GB (today):** core + `orchestration`, or core + `sql`. Limits are caps, but `sql,bi` together (≈ 15.4 GiB of limits) leave too little headroom on a 16 GB host.
- **24 GB or more:** everything, including `bi` and `scale` (worker 2). Task 1.7 measures real usage and updates this table.

On WSL, the available memory is set in `%UserProfile%\.wslconfig` (`memory=24GB`, for example). On native Linux, the machine's RAM is what counts.

## 5. Target repository layout

```
compose.yaml                # entry point: include + profiles
compose/                    # per-domain fragments
  storage.yaml  catalog.yaml  spark.yaml  notebooks.yaml
  sql.yaml  bi.yaml  orchestration.yaml  bench.yaml  gateway.yaml  uc.yaml
versions.env                # SINGLE source of versions, digests and checksums
.env.example                # host configuration: paths, ports, BIND_ADDRESS, PUBLIC_HOST, memory
docker-bake.hcl             # build of all images
images/                     # one directory per image (Dockerfile + pyproject.toml/uv.lock when Python is involved)
  spark/  hive/  jupyter/  superset/  airflow/  bench/
conf/                       # versioned static configs (spark, hive, trino, superset, caddy)
justfile                    # project CLI
scripts/                    # bootstrap-host.sh, gen-secrets.sh, check-bilingual.py
tests/                      # smoke tests (pytest) run in a container
pipelines/                  # Spark Declarative Pipelines (medallion example)
dags/                       # Airflow DAGs
bench/                      # benchmark harness, queries, per-engine adapters
notebooks/examples/         # example notebooks (read-only in Jupyter)
docs/                       # EN + PT, including docs/adr/ and docs/roadmap/
.github/workflows/          # CI and documentation publishing
renovate.json               # automated version updates via PR
.claude/                    # Claude Code agents and settings
CLAUDE.md                   # project rules for agents
```

To be removed: `flumen`, `Makefile`, `scripts/flumendata/`, `scripts/render_config.py`, `scripts/init_dirs.py`, `templates/`, `docker-compose.tier*.yml`, `docker/`.

## 6. Phases and tasks

**Agent legend:** PE = `platform-engineer` · SE = `spark-engineer` · AE = `analytics-engineer` · OE = `orchestration-engineer` · BE = `benchmark-engineer` · DW = `docs-writer` · VR = `version-researcher` · QA = `qa-engineer` · reviewers: RR = `reproducibility-reviewer`, SR = `security-reviewer`, AR = `architecture-reviewer`, DR = `docs-reviewer`.

### Phase 0 — Foundation

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 0.1 | Governance: `CLAUDE.md`, agents, `.claude/settings.json` without co-authorship, this plan | orchestrator | AR | Files on the `v2` branch ✅ |
| 0.2 | `scripts/bootstrap-host.sh`: installs Docker Engine 29.x + Compose v5 + Buildx (official repository, Ubuntu/Debian) and `just`, all pinned; verifies the apt key fingerprint; checks cgroup v2; host setup docs (incl. `.wslconfig`) | PE | RR, SR, AR, DR | Idempotent script; **the user runs it with `sudo`**, the output shows the pinned Docker/Compose versions and a second run changes nothing |
| 0.3 | Resolve versions: fill `versions.env` with the exact version + digest of each image, the checksum of each JAR/binary and the compatibility matrix (Spark ↔ bundled Hadoop ↔ hadoop-aws ↔ AWS SDK v2 ↔ Delta ↔ UC) | VR | RR | No floating tags; Hadoop version **read from the Spark image itself**; matrix in `docs/reference/compatibility.md` + `.pt.md` |

### Phase 1 — Reproducible core

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 1.1 | Skeleton: `compose.yaml` + `compose/*.yaml`, profiles, single network, shared blocks via `extends` from `compose/_common.yaml`, memory limits, `BIND_ADDRESS`/`LOCAL_BIND_ADDRESS`/`PUBLIC_HOST`, healthchecks, `scripts/check-pins.sh`; `.env.example` (host) separate from `versions.env`; `justfile` (`init`, `up`, `down`, `ps`, `logs`, `health`, `clean`, `scale-on/off`); `scripts/gen-secrets.sh` | PE | AR, SR, RR | `just init` generates `.env` with random secrets; `docker compose config` valid for every profile |
| 1.2 | Storage: RustFS + `storage-init` (RustFS's bundled `rc` CLI: buckets + least-privilege workload user; workloads never get the root credentials) | PE | RR, SR | Buckets and workload user created idempotently; S3A test (write, read, multipart, directory rename) passing from a Spark container **with the workload key** — the RustFS go/no-go of ADR-001 |
| 1.3 | PostgreSQL 18.7: volume at `/var/lib/postgresql`, separate databases and users per service | PE | SR, RR | `metastore`, `superset` and `airflow` exist with their own credentials |
| 1.4 | Hive Metastore 4.2.1: image built on `HIVE_RUNTIME_BASE_IMAGE` (patched Temurin JRE) copying Hive/Hadoop from the pinned `apache/hive` stage; JDBC and `hadoop-aws` via `ADD --checksum`; non-root `hive` user; Hadoop jars the metastore does not need removed (e.g. avro 1.9.2, netty 4.1.100); `schematool`; TCP healthcheck; port 9083 never published | SE | RR, SR, AR | Restarting does not recreate the schema; `SHOW DATABASES` via Spark works |
| 1.5 | Spark 4.2.1 image (java21, variant without system Python + CPython 3.13 per ADR-011): bundled JARs with checksums (Delta 4.4.1, hadoop-aws = the image's Hadoop, AWS SDK v2, JDBC); executor Python dependencies (pandas, pyarrow, numpy) via `uv.lock`; non-root user; **build-time check** that `hadoop-aws` = bundled Hadoop; decide Delta Connect / Python `DeltaTable` (compatibility page, items B.8 and C.1) | SE | RR, SR | No `spark.jars.packages` or `metastore.jars maven`; the build fails if the versions diverge |
| 1.6 | Compose services: `hive-metastore` (gated on postgres-init + storage-init, 9083 never published) and the cluster — master, worker 1, worker 2 (`scale`), Spark Connect (15002), History Server (rolling event logs so the long-lived Connect driver shows up), UI reverse proxy, dynamic allocation with shuffle tracking; worker/driver memory sized so daemon + executor heap + overhead + Python fit each container limit; configs mounted read-only from `conf/` so edits apply on restart; hardening (`no-new-privileges`, `cap_drop: ALL`, `read_only: true` with a size-capped tmpfs only at `/tmp`; `/opt/spark/work-dir` — where the image already points `SPARK_LOG_DIR`, `SPARK_WORKER_DIR` and `SPARK_PID_DIR` — is a per-service named volume, and `spark.local.dir` (shuffle, spill), `fs.s3a.buffer.dir` (S3A upload buffers) and the Connect driver's `java.io.tmpdir` (upload staging), set in `conf/spark/spark-defaults.conf`, point to disk-backed storage under it, never to tmpfs; HMS and Spark RPC on the `cluster` network, joined only by HMS, the Spark roles and their backends (RustFS, PostgreSQL), Spark Connect being the only Spark role also on the client network; `spark.authenticate` with a secret (`SPARK_AUTH_SECRET`) from `gen-secrets.sh`, which the Spark image's entrypoint writes at container start into a tmpfs copy of the configuration directory, never on a command line (the History Server, which does no Spark RPC, gets none); Spark services run as the image's runtime uid, never as root or 185, and keep the image's `HADOOP_USER_NAME`; the hard conditions H1–H6 in the compatibility page's accepted Trivy findings hold); `just up` runs `docker compose up -d --wait` (timeout `WAIT_TIMEOUT`, default 300 s); the stop-gap `scripts/wait-stack.sh` is removed | SE | AR, RR, SR | With `scale` enabled, the UI shows 2 workers; a session via Connect creates a Delta table; idle executors are released; a shuffle-heavy query completes without an OOM kill; **task 1.4 runtime criteria**: restarting HMS does not recreate the schema and `SHOW DATABASES` / CREATE TABLE / read-back work through the Hive 4.1 shim |
| 1.7 | Smoke tests (pytest in a `tests` container): S3 RW, Delta create/insert/update/time travel, HMS catalog, executors distributed across the active workers; catalog cases through the Hive 4.1 shim (partitioned tables; CREATE → DESCRIBE EXTENDED → DROP → re-CREATE to check Hive 4's metadata transformer); after the full run the HMS log has no `ClassNotFoundException` or `NoClassDefFoundError`; oversized local data through Connect (a `createDataFrame` above the driver heap, about 100 MB today, makes the shared driver hit a heap OOM and restart, ending every session): find a Spark setting that rejects the request with a clear error and test it, or record the limit as known; measure real memory usage and update §4.1 and the host-setup memory table | QA | AR | `just test` green with and without `scale` |
| 1.8 | CI (GitHub Actions): lint (hadolint, yamllint, shellcheck, ruff), `bake` (full-history checkout, since `just build` derives `SOURCE_DATE_EPOCH` from git history; the built image IDs are recorded per commit), `docker compose up --wait` of the core (via `just up`), smoke tests, bilingual parity; `bootstrap-host.sh --dry-run` + function tests in Ubuntu 24.04/26.04 and Debian 12/13 containers; `versions.env` lint (format, and equality of values written twice, e.g. `<NAME>_VERSION` vs the tag in `<NAME>_IMAGE`); check that values cited in `docs/reference/compatibility*.md` match `versions.env`; vulnerability scan of every built image (pinned Trivy or Grype) with the accepted risks listed in the compatibility page; cosign signature verification of the pinned images that publish signatures (at least the socket proxy); `renovate.json` with groups (e.g. Spark + Delta + hadoop-aws together) and custom managers that update every line holding the same version | QA | RR, SR | Green pipeline on the `v2` branch |
| 1.9 | Phase 1 EN/PT docs: installation (WSL, Linux, server on the LAN), architecture, variables, commands, **upgrade from 1.x** (stop 1.x first — same Compose project name and ports; Postgres dump, data sync from MinIO to RustFS); remote access before phase 5 = SSH tunnel; README and README_PT | DW | DR, AR | 100% parity; every command tested; with images already built, `just up` works on a host without internet access (LAN server); installation starts from host setup and the bootstrap script's "next steps" pointer is updated |
| 1.10 | Legacy removal (Python CLI, templates, per-tier compose files, Makefile) | PE | AR | Nothing in the repository references removed files |

### Phase 2 — Databricks experience

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 2.1 | Lean Jupyter image (uv, JupyterLab 4, `pyspark-client` 4.2.1, polars, duckdb, pandas, deltalake, jupyterlab-git), token/password authentication; notebooks: quickstart, **parallelism demo with 1 and 2 workers**, Delta time travel; Delta from Python via SQL (MERGE, DESCRIBE HISTORY, RESTORE, OPTIMIZE, VACUUM, VERSION AS OF) — Delta Connect was not adopted in 1.5 (backlog); before adding this third image, `just build` derives `SOURCE_DATE_EPOCH` and the revision per bake target (`images/<t>`, `conf/<t>`, `versions.env`, `docker-bake.hcl`), so a change in one image does not rebuild the others | AE | RR, SR, DR | Notebooks run from scratch; no Java in the image |
| 2.2 | Spark Declarative Pipelines: medallion example (bronze/silver/gold) in `pipelines/`, `just pipeline-run` | SE | AR | Pipeline creates the 3 layers idempotently |
| 2.3 | Trino 484 (`sql`): `delta` and `hive` catalogs with native S3, secrets via `${ENV:...}`, sized JVM | AE | RR, SR | Trino reads and writes the Delta tables created by Spark |
| 2.4 | Superset 6.1 (`bi`): image with pinned drivers (`trino[sqlalchemy]`, psycopg), one-shot `superset-init`, provisioned Trino connection | AE | RR, SR | Login works; sample dataset can be queried |
| 2.5 | Phase 2 EN/PT docs | DW | DR | 100% parity |

### Phase 3 — Orchestration (Airflow 3.4)

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 3.1 | Airflow 3.4.0 image with the official constraints + `uv.lock`, pinned providers, `pyspark-client`; profile `orchestration`, LocalExecutor, `airflow` database | OE | RR, SR | Authenticated UI; `airflow dags list` without errors |
| 3.2 | Example DAGs: medallion pipeline (SDP), PySpark job via Spark Connect, Delta maintenance (OPTIMIZE/VACUUM), benchmark trigger via DockerOperator + `docker-socket-proxy` | OE | AR, SR | The first 3 DAGs run successfully; the benchmark one is completed in phase 4 |
| 3.3 | EN/PT docs + ADR for the lightweight alternative (Dagster) | DW | DR | 100% parity |

### Phase 4 — Engine lab

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 4.1 | Data: pinned `tpchgen-cli` generates SF1 and SF10 Parquet in `s3://bench/tpch/sf{N}/` and in a local volume; Delta copy via Spark | BE | RR | Deterministic generation (same checksum on every run) |
| 4.2 | `bench/` harness (Python, uv): `Engine` interface and adapters for **Spark cluster (Connect)**, **Spark local**, **Polars**, **pandas**, **DuckDB**, **DataFusion**, **Daft**, **Sail** (Spark Connect compatible, runs the same PySpark code), **Trino**; 22 TPC-H queries in SQL + DataFrame implementations for Polars and pandas | BE | AR, RR | All engines answer the 22 queries on SF1 with results validated against the reference |
| 4.3 | Isolated runner: `bench` image with identical CPU and memory limits ("1 worker" scenario = 4 CPU/4 GB; "2 workers" = 8 CPU/8 GB); collects time, CPU and peak memory (cgroup `memory.peak`); N repetitions, cold/warm runs; records versions and hardware; results → Delta table `bench.results` + CSV | BE | AR, RR | Full round reproducible via `just bench` and via the Airflow DAG |
| 4.4 | Analysis: comparison notebook + Superset dashboard | AE | DR | Charts by query, engine and scale |
| 4.5 | EN/PT methodology: fairness rules, limitations (pandas only on SF1, Spark overhead on small data), how to add an engine | DW + BE | DR, AR | 100% parity |

### Phase 5 — Remote access, security and Unity Catalog

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 5.1 | Caddy gateway (`gateway`): single entry point, routing by path or hostname, basic auth on the UIs without authentication, TLS (required for Trino password auth), gRPC (h2c) proxying of Spark Connect with token authentication | PE | SR, AR | Access from another computer on the LAN with everything authenticated |
| 5.2 | Full security review (secrets, ports, images, permissions, Docker socket) | SR | — | No open blocking findings |
| 5.3 | Unity Catalog 0.7 proof of concept (`uc`): Spark with a 3-level catalog, managed tables, impact on Trino and Superset; go/no-go ADR | SE | AR, RR | ADR published in EN/PT with a recommendation |
| 5.4 | Release 2.0.0: EN/PT CHANGELOG, tag, PR `v2` → `main` | orchestrator | all | Green CI; checklist complete |

### Backlog (after 2.0)

- MLflow 3 (with the model registry in Unity Catalog, if the PoC is approved).
- Delta Connect (Python `DeltaTable` API over Spark Connect): server jars on the Spark image plus a lock override for `delta-spark` (candidate jars listed in the compatibility page).
- Slimmer images: replace the full AWS SDK v2 bundle with the modules S3A needs; prune heavy unused jars from the metastore image after the 1.7 catalog tests.
- Optional checksum-pinned drop-ins for Spark-bundled jars flagged by Trivy (Jackson 2.21.7, snappy-java 1.1.10.9, lz4-java 1.11.4), each kept only if the 1.7 smoke tests pass (see "Accepted Trivy findings" in the compatibility page).- dbt (Spark adapter).
- Spark 4.3 once Delta 4.5 is GA and the UC connector supports it.
- Migrate the documentation to Zensical once it has native i18n.
- Local image cache (pull-through registry) to avoid depending on external registries.

## 7. Agents

The agents live in `.claude/agents/` and follow `CLAUDE.md`.

| Agent | Type | Responsibility |
|---|---|---|
| `platform-engineer` | executor | Compose, network, volumes, profiles, `justfile`, host bootstrap, gateway, legacy removal |
| `spark-engineer` | executor | Spark and Hive images, cluster, Spark Connect, History Server, Delta, Declarative Pipelines, Unity Catalog PoC |
| `analytics-engineer` | executor | Jupyter, Trino, Superset, notebooks and dashboards |
| `orchestration-engineer` | executor | Airflow, DAGs, integration with Spark Connect and the benchmark |
| `benchmark-engineer` | executor | TPC-H data, harness, engine adapters, isolated runner, methodology |
| `docs-writer` | executor | EN + PT documentation, ADRs, README, changelog |
| `version-researcher` | support | Resolves exact versions, digests, checksums and compatibility; maintains `versions.env` |
| `qa-engineer` | support | Smoke tests, CI, running the actual environment and the validation report |
| `reproducibility-reviewer` | reviewer | Pinned versions, digests, checksums, lockfiles, no downloads at runtime |
| `security-reviewer` | reviewer | Secrets, LAN exposure, authentication, privileges, Docker socket |
| `architecture-reviewer` | reviewer | Adherence to the plan and the ADRs, simplicity, portability across hosts, memory budget |
| `docs-reviewer` | reviewer | EN/PT parity, technical accuracy, commands that work |

## 8. Workflow (Definition of Done)

1. The **orchestrator** (main Claude Code session) creates the task branch from `v2` (`task/<phase>.<id>-<slug>`, e.g. `task/1.2-rustfs`).
2. The **executor** implements and delivers a report: changed files, how it was validated, open items.
3. The **qa-engineer** validates in the real environment: build, `docker compose up --wait`, smoke tests.
4. The **reviewers** run in parallel:
   - `reproducibility-reviewer` and `architecture-reviewer`: always;
   - `security-reviewer`: when the task touches ports, secrets, images or permissions;
   - `docs-reviewer`: when the task touches documentation.
5. **BLOCKER** findings go back to the executor; only the blocking points are reviewed again.
6. The orchestrator makes the **commit** (Conventional Commits in English, **without co-authorship**), merges into `v2` and checks off the task in the checklist below.
7. A phase only closes with green CI and all acceptance criteria met.
8. **Phase gate:** when a phase closes, the orchestrator presents the summary and **waits for the project owner's explicit approval** before starting the next phase.

Agents **never** commit, push or change versions outside `versions.env`.

## 9. Risks and mitigation

| Risk | Mitigation |
|---|---|
| RustFS incompatible with some S3A/Delta behavior | Dedicated test in task 1.2 before moving on; SeaweedFS fallback (ADR-001) |
| `hadoop-aws` different from the Hadoop bundled with Spark | Automatic check in the image build (task 1.5) |
| Not enough memory with 16 GB | Per-service limits, profiles, worker 2 off by default |
| Images removed from registries (as happened with MinIO) | Digests + local image cache in the backlog |
| Airflow too heavy | `airflow standalone` in a single container; Dagster documented as an alternative |
| Biased benchmark | Identical resource limits, result validation, published methodology |
| Docker socket exposed to Airflow | `docker-socket-proxy` with minimal permissions, only in the `orchestration` profile |
| Immature Unity Catalog | Isolated PoC with a go/no-go decision before it becomes the default |

## 10. Progress checklist

- [x] 0.1 Governance (CLAUDE.md, agents, settings, plan)
- [x] 0.2 Host bootstrap
- [x] 0.3 Version resolution and compatibility matrix
- [x] 1.1 Compose skeleton + justfile + secrets
- [x] 1.2 RustFS + storage-init
- [x] 1.3 PostgreSQL 18.7
- [x] 1.4 Hive Metastore 4.2.1
- [x] 1.5 Spark 4.2.1 image
- [x] 1.6 Spark cluster (Connect, History, scale)
- [ ] 1.7 Smoke tests
- [ ] 1.8 CI + Renovate
- [ ] 1.9 Phase 1 docs
- [ ] 1.10 Legacy removal
- [ ] 2.1 Lean Jupyter + notebooks
- [ ] 2.2 Declarative Pipelines
- [ ] 2.3 Trino 484
- [ ] 2.4 Superset 6.1
- [ ] 2.5 Phase 2 docs
- [ ] 3.1 Airflow 3.4 image
- [ ] 3.2 Example DAGs
- [ ] 3.3 Phase 3 docs
- [ ] 4.1 TPC-H data
- [ ] 4.2 Harness + adapters
- [ ] 4.3 Isolated runner + results
- [ ] 4.4 Analysis notebook and dashboard
- [ ] 4.5 Methodology
- [ ] 5.1 Caddy gateway
- [ ] 5.2 Security review
- [ ] 5.3 Unity Catalog PoC
- [ ] 5.4 Release 2.0.0
