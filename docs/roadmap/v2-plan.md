# FlumenData 2.0 — Modernization plan

> **Status:** approved for execution · **Integration branch:** `v2` · **Updated:** 2026-12-11
>
> This document is the source of truth for the 1.x → 2.0 migration. Each task has an executor agent, reviewers and acceptance criteria. The Portuguese version (`v2-plan.pt.md`) must be kept in parity.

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
| ADR-002 | **Hive Metastore 4.2.1** in phases 1–4; **Unity Catalog OSS 0.8** as a proof of concept in phase 5 | Unity Catalog from phase 1; Iceberg + Lakekeeper/Polaris | HMS keeps Trino 100% functional (Delta read and write). Open-source Trino removed the UC integration in version 473; UC is evaluated in isolation before becoming the default |
| ADR-003 | **Spark 4.3.0 + Delta 4.5.0** (task 2.6, 2026-12-15; the first version of this decision was Spark 4.2.1 + Delta 4.4.1), with **Spark Connect** as the entry point (notebooks, pipelines, Airflow jobs and benchmark result writes go through `sc://spark-connect:15002`); Delta commits to S3 with `io.delta.storage.S3LogStore`, set explicitly: a conditional create that RustFS enforces, so a second Spark driver that writes anyway collides and retries instead of losing a commit; Spark Connect stays the main writer of shared tables. Trino 484 also commits with conditional writes and may write a table that Spark also writes: a race test on 2026-12-15 lost no commit (limits in ADR-003); `UPDATE`, `DELETE` and `MERGE` can fail with a conflict error (nothing is lost, the statement must be run again). Every other writer (a second Spark driver, a benchmark engine other than Trino, any engine without conditional writes) writes a shared table only when nothing else writes it, and `VACUUM`, `RESTORE`, `REORG` and `ALTER` run only while nothing else writes the table | Spark 4.2.1 + Delta 4.4.1 (one minor behind, one driver as the only writer); the automatic log store choice | Delta 4.5 supports Spark 4.3. Its S3 log store creates each commit with `If-None-Match: *`, and RustFS 1.0.7 answers 412 to the second writer (tested), where the 4.4 store serialized commits only inside one driver JVM. Explicit, because the automatic choice falls back to the single-driver store with only a warning |
| ADR-004 | **Airflow 3.4** (LocalExecutor, profile `orchestration`) | Dagster, Prefect, Kestra | User preference, market adoption and the analogy with Databricks Jobs. Runs in a single container under one memory limit, with the four processes (api-server, scheduler, dag-processor, triggerer) under a small supervisor, not with `airflow standalone`: in Airflow 3.4 that command only accepts the development login and keeps running when one of the processes dies. Splitting the components is a documented option. Dagster is documented as a lightweight alternative |
| ADR-005 | **One `compose.yaml` with `include` + `profiles`**, static configs, credentials via environment variables, one-shot init jobs, `just` as the CLI | Keep the Python CLI + 4 compose files | Compose v5 already handles ordering, healthchecks and initialization. The Python CLI and template rendering are no longer needed |
| ADR-006 | **Reproducibility**: `versions.env` + digests + `docker buildx bake` + `ADD --checksum` + `uv.lock` + Renovate + CI | Pin tags only | Tags can be republished or removed (lesson learned from MinIO); digests and checksums don't change |
| ADR-007 | **2 Spark workers with 4 GB each**, with **worker 2 off by default** (profile `scale`) | 2 workers always on | Demonstrates Spark parallelism without exceeding WSL's current 16 GB. Enabled with a flag once more memory is available |
| ADR-008 | **Remote access**: configurable `BIND_ADDRESS` (natively authenticated services), `LOCAL_BIND_ADDRESS` (endpoints without authentication: Spark UIs, Spark Connect, Trino — loopback by default), `GATEWAY_BIND_ADDRESS` (the gateway's own address, so the LAN sees only TLS) and `PUBLIC_HOST`; reverse proxy for the Spark UI; optional Caddy gateway with authentication (profile `gateway`) | Expose every port with one variable | A server on the LAN is a first-class scenario; endpoints without authentication must never reach the LAN except through the gateway — unauthenticated Spark Connect would let any LAN device run code with the workload's S3 credentials |
| ADR-009 | **Benchmark**: TPC-H data generated with `tpchgen-cli`, custom Python harness, a scenario is one **total CPU and memory budget** (`4x4`, `4x8`) for every engine: the runner for the in-process engines, the whole Spark cluster (driver and worker) and Trino resized by `just bench-scenario` and checked by the runner; the same Parquet files from `s3://bench/tpch/sf{N}/` (decision D8); SF1 only in v2 | Compare without limits | Fair and repeatable comparison; results stored in a Delta table |
| ADR-010 | **Docs**: Material for MkDocs + `mkdocs-static-i18n`, pinned via `uv` | Migrate to Zensical right away | Zensical doesn't have native i18n yet; migrate once it does |
| ADR-011 | **Python 3.13 everywhere PySpark runs** (Spark workers and Connect server, Jupyter, Airflow, bench, tests). The Spark image uses the official variant without Python plus CPython 3.13 from python-build-standalone (checksum-verified) | Python 3.10 from the official Spark image | Python 3.10 reached end of life in Oct/2026 and Airflow 3.4 requires 3.11+. Client and server must share the Python minor for UDFs. Superset is independent (Python 3.12) because it never runs PySpark |

The full decisions live in `docs/adr/` (EN + PT), one per file: the ADRs implemented in phases 0–1 are written in task 1.9; later ones together with the tasks that implement them.

## 4. Target architecture

For the architecture as released, see the [Architecture](../getting-started/architecture.md) page; this section is the plan of 2026-12-11.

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
        UC[Unity Catalog 0.8 · uc]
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

| Service | Profile | Memory limit | Idle (MiB) | Peak in `just test` (MiB) | Notes |
|---|---|---|---|---|---|
| postgres | core | 512 MB | ≈ 118 | 133 | separate databases: `metastore`, `superset`, `airflow`, `unitycatalog` (the last is empty unless profile `uc` runs) |
| rustfs | core | 1 GB | ≈ 112 | 310 | buckets `lakehouse`, `storage`, `spark-events`, `bench`; limit `RUSTFS_MEM_LIMIT`, 512 MB until 2026-12-15. With 6 cores per worker 512 MB stalled the reads until the kernel killed RustFS (two workers: `OPTIMIZE ZORDER` 1218 s, against 34 s with 1 GB); use 2 GB above 4 cores per worker. Benchmark rounds (task 4.3) run with 2 GB: `just bench-scenario` sets `RUSTFS_MEM_LIMIT=2g` for that command only (never `.env`; `just up` puts the default back), and every round records the limit in bytes that RustFS had when the runner container was created (`just bench` creates it for the round; on the DAG path it is the value at the `just bench-create` call, not at the start of the round). In the reference rounds (full SF1, all nine engines, 2026-12-19) the sampled working set peaked at 592 MiB (4x4, through the DAG) and 184 MiB (4x8) and the kernel's `memory.peak` was 680 and 308 MiB |
| storage-init | core (one-shot) | 128 MB | — | — | creates the buckets and the least-privilege workload user, then exits |
| postgres-init | core (one-shot) | 128 MB | — | — | idempotently creates/updates the service roles and databases on every `up`, then exits |
| hive-metastore | core | 1 GB | ≈ 414 | 578 | schema via `schematool`, TCP healthcheck on 9083 |
| spark-master | core | 512 MB | ≈ 274 | 284 | UI with reverse proxy enabled; the non-heap is bounded and the JVM sees 2 processors, like the History Server (`x-spark-daemon` in `compose/spark.yaml`). Higher on 2026-12-16: see `spark-history and spark-master` below |
| spark-worker-1 | core | 4 GB + 512 MB | ≈ 316 | 3153 | limit `SPARK_WORKER_MEM_LIMIT`; one executor, heap 3 GB (`SPARK_EXECUTOR_MEMORY`, also what the worker offers) + capped off-heap + Python workers + daemon; 2–4 cores (`SPARK_WORKER_CORES`). The peak is from before the spill test of 2026-12-15; with that test in the suite the container reaches its limit: up to 4122 MiB of process memory (swap included), most of the rest page cache (see `spark-worker-N` below) |
| spark-connect | core | 2.75 GB | ≈ 611 | 2176 | session driver (heap 1.25 GB + capped off-heap; `MALLOC_ARENA_MAX=2`, see below); dynamic allocation from 0 executors releases idle ones |
| spark-history | core | 768 MB | ≈ 601 | 642 | event logs in `s3a://spark-events/`, rolled every 10 MB, deleted after 14 days; at most 10 applications in memory. With Spark 4.3 and more event logs stored (task 2.6): 673 idle, 681 at most, cgroup peak 686 (89% of the limit), no restart. Higher on 2026-12-16: see `spark-history and spark-master` below |
| jupyterlab | core | 1 GB | ≈ 74–92 | 132 | no local Java/Spark; client network only. The container's (cgroup) `memory.peak` is 229–272 MiB during `just test`. During `just test-notebooks` (the four example notebooks, `04_stress_test` at scale 0.02; the quickstart's 70 MB pandas frame) `scripts/ci/measure-memory.sh` on a fresh stack reads usage (without inactive page cache) 80 MiB idle and 502 MiB at most (49% of the limit), cgroup `memory.peak` 905 MiB (88%: it counts page cache and the whole life of the container; after several notebook runs in a row it reached 1 GiB, the limit, probably page cache; not measured in that session), swap 0, no OOM kill, no restart, no NEAR LIMIT flag |
| **Core subtotal** | | **≈ 12 GiB** (11 GiB without jupyterlab) | ≈ 2.2–2.5 GiB (without jupyterlab) | ≈ 7.1 GiB (sum of the per-service maxima, 7276 MiB, with spark-worker-1 at 3153, before the spill test; without jupyterlab and tests) | limits are caps; the measured use fits a 16 GB host |
| tests (one-shot) | `test` | 2 GB | — | 1138 | pytest of `just test` (the kernel's `memory.peak`, 1134–1138 MiB, 55% of the limit; sampling sees 692–1134); client network only; exists only while the tests run |
| pipeline (one-shot) | `pipeline` | 512 MB | — | — | `just pipeline-run`: a Spark Connect client (the Spark image's Python, no JVM); not part of `just test`; exists only while a pipeline runs, peak ≈ 88 MiB (sampled with `docker stats` during `just pipeline-run`); the work itself runs on spark-connect and the workers (measured in task 2.2: spark-connect ≈ 1.0 GiB during the first run and 1.25 GiB held after the second, worker 1 ≈ 1.7 GiB) |
| spark-worker-2 | `scale` | 4 GB + 512 MB | ≈ 323 | 2679 | same as worker 1; enable when more memory is available |
| trino | `sql`, `bi` | 3 GB | ≈ 1310–1992 | 2225 | heap fixed at 1536 MiB (`conf/trino/jvm.config`); idle 1314–1809 MiB in two readings of a freshly started Trino (60 s after `just up sql`, one `tpch` query); about 1.8 GiB right after a full suite; the kernel's `memory.peak` 1904 MiB (62% of the limit), heap 1536 MiB; WSL2, 24 GiB VM, 2026-12-14, task 2.3. The highest figures are from core + `bi` (task 2.4): 1941–1992 MiB idle, 2207 MiB during a full `just test` and 2225 MiB right after it, the kernel's `memory.peak` 2463 MiB (80% of the limit) |
| superset | `bi` | 1 GB | ≈ 423–445 | 480 | gunicorn with 2 workers; `just up bi` also starts Trino itself (`trino` has `profiles: [sql, bi]`), so `bi` needs no `sql` on the command line; the kernel's `memory.peak` 651 MiB (64% of the limit) in a full `just test`; 427 MiB right after `up`; task 2.4 |
| superset-init | `bi` (one-shot) | 768 MB | — | 246 | `superset db upgrade`, admin, `superset init`, the provisioned Trino connection and datasets, then exits; the figure is the sampled peak on an existing database (the one that `just up bi` finds on every start after the first). A new database is covered by another measurement, not this one: in task 2.4's session s3 a fresh database completed inside 768 MiB with the older package set (before the upgrades of the base packages), and every CI `bi` run starts from a fresh one, so that entry proves again that it completes inside the limit |
| airflow | `orchestration` | 1.5 GB | ≈ 778–826 | 953 | four processes in one container, LocalExecutor, at most two tasks at a time (`parallelism` 2). After each of three full `just test` runs in a row (3.4.1) the process memory (`anon`) was 883, 891 and 893 MiB, with no swap; the kernel's `memory.peak` was 1239 MiB, 81% of the limit, page cache included. Two PySpark tasks at once took `anon` to 1129 MiB and three to 1247 MiB, which is why `parallelism` is 2. The sampled peak and the parallel-task figures are from 3.4.0; task 3.1 |
| airflow-init | `orchestration` (one-shot) | 768 MB | — | 183 | `airflow db migrate` and the admin user, then exits; the figure is the kernel's `memory.peak` on an empty database (167 MiB on an existing one), measured with 3.4.0 |
| docker-socket-proxy | `orchestration` | 64 MB | ≈ 3 | 7.1 | lets Airflow start and watch the benchmark container that Compose created, and nothing else; sampled with `docker stats` (2026-12-17, task 3.2): 5.3 MiB during a benchmark round, 7.1 MiB after two full `just test` runs |
| bench-datagen | `bench` | 1.5 GB (`BENCH_DATAGEN_MEM_LIMIT`) | — | — | one-shot (`just bench-data`): generates the TPC-H files, uploads them and registers the tables; RSS about 0.73 GB at SF10 (tpchgen-cli 514 MB, the Python process 220 MB); the cgroup `memory.peak` is 1537 MB, the limit, because page cache counts; measured in task 4.1 (SF10 in 75 s) |
| bench runner | `bench` | the scenario's TOTAL budget, the same for every engine: `bench-runner` 4 CPUs / 4 GB (scenario 4x4), `bench-runner-2` 4 CPUs / 8 GB (4x8). While a round runs, `just bench-scenario` makes the WHOLE Spark cluster fit the same budget (numbers in `bench/scenarios/<scenario>.env`: driver `spark-connect` 1 CPU and 1280 MiB (4x4, heap 512 MiB) or 2 GiB (4x8, heap 1536 MiB), ONE worker of 3 CPUs, 3 executor cores and 2816 MiB (4x4, executor heap 1600 MiB) or 6 GiB (4x8, heap 4608 MiB), no swap; a heap is what is left after the measured native memory (driver about 520 MiB, worker about 900 MiB) and a margin of about 300 MiB; the 4x8 driver heap is the exception (2048 MiB minus 1536 MiB leaves 512 MiB, below the about 520 MiB of native memory; 1827 of 2048 MiB of anonymous memory in the reference round, no kill); the 4x4 worker used 2683-2703 MiB of anonymous memory of 2816 at an executor heap of 1792 MiB (a margin of only about 120 MiB, 159-206 `memory.max` events), so the heap was lowered to 1600 MiB; `spark-worker-2` is not used by any scenario) and gives Trino the whole budget (4 CPUs, 4 or 8 GB, heap 75%); the runner refuses a round whose servers do not match | — | full SF1 round (nine engines), WSL2 with 24 GiB, 2026-12-19, the reference rounds (commit `f83a5a4`); sampled working set / the kernel's `memory.peak` (page cache included) / anonymous memory, in MiB: **4x4, through the DAG with Airflow up**: trino 3782 / 3802 / 3749 of 4096 (92%), spark-worker-1 2571 / 2816 / 2421 of 2816 (86%; 190 `memory.max` events), spark-connect 1076 / 1085 / 1059 of 1280 (83%), RustFS 592 / 680 / 184 of 2048, spark-master 422 (outside the budget), the whole VM at most 11339 used of 24445; **4x8, with `just bench` and Airflow down**: trino 4519 / 4534 / 4486 of 8192 (55%), spark-worker-1 5184 / 5262 / 5125 of 6144 (83%), spark-connect 1851 / 1854 / 1827 of 2048 (89%), RustFS 184 / 308 / 172, the whole VM at most 14325 used of 24445. No service restarted or was OOM-killed, and no swap was used, in either round. The memory of the in-process engines (the runner container) is in the result rows (`peak_rss_mib`, `cgroup_memory_peak_mib`), not in these figures: its limit is the scenario's budget. Daft's child process for Q21 ended with -9 at 4x4 (a recorded result); at 4x8 all 22 queries ran. A driver of 1 GiB was killed (4 times at heap 768 MiB, once at heap 512 MiB, anonymous memory 991-998 MiB) before the split above | run on demand (`just bench`, or the benchmark DAG), one scenario at a time; the reference rounds took 927 s (4x4, through the DAG) and 902 s (4x8, `just bench`, the load included). The 16 GB claim is "intended for 16 GB hosts; measured on a 24 GiB host": it is about measured use, not about limits, and is not proven on a 16 GB host (see the backlog): limits are 17.75 GiB with `just bench` (core + `sql` + the 4 GB runner), 16.0 GiB with jupyterlab and spark-history stopped, about 20.1 GiB on the DAG path (Airflow and the socket proxy added); measured use of the whole VM was 11339 MiB (11.1 GiB) at most for 4x4 on the DAG path and 14325 MiB (14.0 GiB) for 4x8 with `just bench`. 4x8 needs the 24 GB host |
| caddy | `gateway` | 128 MB | ≈ 25 | 32 | the gateway of task 5.1: 25.1 MiB right after start, 27.3 MiB at the sampled peak during a full `just test` in gateway mode with `bi` and `orchestration` up (peak 28-32 MiB in the QA runs, cgroup peak 40 MiB, about 25% of the limit); the limit is the plan's 128 MB; with `cpus: 1`, a flood of wrong passwords keeps it at its quota and `/healthz` answers in about 1.5 s instead of 4 ms; WSL2, 2026-12-20 |
| unity-catalog | `uc` | 1 GB | ≈ 328–360 | 369 | experimental, off by default (task 5.3, [ADR-012](../adr/0012-unity-catalog.md)); heap 512 MB and capped off-heap (`images/unitycatalog/entrypoint.sh`). Exploration runs (the tables and queries of the task, not `just test`): idle 328–358 MiB, 357–408 MiB after use, the kernel's `memory.peak` 500 MiB (page cache included, 49% of the limit). QA's full run (`just up uc sql`, `just test -m "not large"`): 360 MiB idle, 364 MiB after the suite, `memory.peak` 387100672 bytes (369 MiB). `docker stats` and cgroup, WSL2 24 GiB, 2026-12-20. The profile adds 1 GiB of limit and about 0.4 GiB of use |

**Recommended combinations:**

- **16 GB (today):** core + `orchestration`, core + `sql`, or core + `bi` (which includes Trino). Limits are caps, but the core plus `sql` and `bi` leaves no headroom for another profile on a 16 GB host: 12288 + 3072 + 1024 MiB = 16384 MiB = 16 GiB of limits (about 16.1 GiB with `caddy`). The basis is the core at 12 GiB, JupyterLab (2.1) included. `just test` adds 2 GiB for the tests container (core + `sql` + tests = 17 GiB of limits), but limits are caps: QA measured core + `sql` under the full `just test`, which is heavier than `just test -m "not large"`, and the whole VM used at most about 9.9 GiB, so core + `sql` + `just test -m "not large"` fits a 16 GB host (see "Measured use" below). Running the `large` module with `sql` stopped is a safety margin, not a measured need (JupyterLab, about 0.5 GiB of usage and 0.9 GiB of cgroup peak, was not in that run); CI does the same.
- **`bi` on 16 GB hosts:** allowed since 2026-12-16, when the CI `bi` entry (core + `bi`, every push, the example pipeline and `-m "not large"`) passed on a 16 GB runner with the default limits (job "Stack + smoke tests (core + bi)", first in run 49791947131; in run 49807000970, all green, the whole runner used at most 9588 of 15983 MiB (sampled), with no swap). The limits of core + `bi` add up to 16 GiB (12 + 3 + 1), 18 GiB with the tests container; the measured use (the "Core + `bi`" bullet below) is far lower. Neither `orchestration` nor `scale` next to it, and the `large` module with `bi` stopped.
- **4x4 benchmark round on 16 GB (by measured use, not by limits):** core + `sql`, without `bi` or `scale`; add `orchestration` only for the DAG path; no notebook sessions during a round; on WSL raise the `memory` of `.wslconfig` to about 13-14 GB. The limits add up to more than 16 GiB (see the `bench runner` row), so this rests on the measured peaks of a 24 GiB host and has not been run on 16 GB.
- **`uc` (experimental, task 5.3):** core + `uc` is 13 GiB of limits (15 GiB with the tests container) and fits a 16 GB host; core + `uc` + `sql` is 16 GiB (QA ran it with `just test -m "not large"` on a 24 GiB host); core + `uc` + `orchestration` is about 14.6 GiB (16.6 GiB with the tests container); core + `uc` + `bi` is 17 GiB, over 16 GiB.
- **24 GB or more:** everything, including `bi` and `scale` (worker 2). Measured with both workers, the machine used about 10.5 GiB during `just test` (this includes the 1.7–1.8 GiB the VM uses with no containers).

**Measured use (task 1.7).** Method: `just down`, `just up`, 60 s of rest (idle), then `scripts/ci/measure-memory.sh run -- just test` twice in a row, sampling `docker stats` every 2 s (the Peak column is the highest sampled working set in a measured run) and reading the kernel's per-container `memory.peak`. Host: WSL2, 24 GiB VM, 32 CPUs, 7 GiB of swap, on 2026-12-13. Figures are MiB of working set (cgroup memory without the inactive page cache), except the tests container (the kernel's `memory.peak`) and the machine figures (`free -m`, column `used`, highest sample of the run). Final figures, measured after the review fix round with `MALLOC_ARENA_MAX=2` on every JVM role and the final limits: a fresh stack (60 s of rest), a warm-up `just test`, then the measured run; the Idle column is the highest idle reading on a fresh stack and the Peak column the highest sampled value over every fresh-stack measurement (two methods, same host).

- **Idle:** about 2.2–2.5 GiB for the whole core (2278 and 2585 MiB in two measurements); about 2.5 GiB with `scale` (2523 MiB).
- **Under `just test`:** about 8.9 GiB used by the machine with one worker and about 10.5 GiB with two. These include about 1.7–1.8 GiB that the VM uses with no containers (1722 MiB with the core, 1864 MiB with `scale`), so the stack itself (tests container included) adds about 7.2 and 8.7 GiB. The sum of the per-service maxima in the table is about 7.1 GiB without the tests container; the machine figures were measured before the master was bounded (it used about 420 MiB then), so they are a slightly conservative upper bound, about 0.1–0.15 GiB high; every run green (73 passed, 1 skipped, 3 xfailed without `scale`; 74 passed, 3 xfailed with it), no restart, no OOM kill, no swap. With `scale` the two workers share the tasks: worker 2 peaks at 2011–2679 MiB sampled (up to 58% of its limit), and worker 1 stays within its 2453–3153 MiB range across both profiles.
- **Core + `sql` (task 2.3).** QA ran the full `just test` (the `large` module included; 11 Trino tests, before the review fixes) under `scripts/ci/measure-memory.sh` on core + `sql`, one worker, without JupyterLab: 84 passed, 1 skipped, 3 xfailed. The sum of the per-service sampled peaks was 9006 MiB, tests container included; the machine's `used` peaked at 10143 MiB. No restart, no OOM kill. That run is an upper bound for `just test -m "not large"`, which CI runs for the `sql` entry; since task 2.4 that entry runs only on the weekly schedule and on manual runs, and the `bi` entry (which brings Trino too) runs on every push and pull request; after the fixes the `sql` run gave 82 passed, 1 skipped, 3 xfailed. Same host and method as above (WSL2, 24 GiB VM, 2026-12-14).
- **Core + `bi` (task 2.4).** `just up bi` starts the core, Trino and Superset. Limits: core 12 GiB (JupyterLab included) + trino 3 GiB + superset 1 GiB = 16 GiB; 18 GiB with the tests container (2 GiB); the 0.75 GiB of `superset-init` is a one-shot that has exited by the time the tests run. Measured with `scripts/ci/measure-memory.sh` on 2026-12-15 (WSL2, 24 GiB VM, one worker, JupyterLab running): at rest 2326 MiB for the core alone and 4717 MiB for core + `bi` (superset 423, trino 1950; the stack's working set, 10 services). Under the full `just test` (the `large` module included; 149 tests, 144 passed, 1 skipped, 3 xfailed, 1 failed: a test that asked Trino for a path that does not exist in Trino 484, fixed afterwards) the sum of the sampled peaks was 9594 MiB, tests container included (597 MiB sampled): superset 454 MiB (the kernel's `memory.peak` 651 MiB, 64% of 1024), trino 2207 MiB (cgroup 2423 MiB, 79% of 3072), spark-worker-1 2410, spark-connect 2113. No restart, no OOM kill, swap 0, no flag of the script. The machine's own `used` was not sampled in that run: add the 1.7–1.8 GiB that the VM uses with no containers to read it against a host. `superset-init` was measured on an existing database (peak 246 MiB of 768); a fresh database completed inside 768 MiB in an earlier session of the task (s3, with the older package set), and every CI `bi` run starts from a fresh one, so that run is the evidence for a new database. The full `just test` was run again after the fix: 150 tests, 146 passed, 1 skipped, 3 xfailed, none failed; 4684 MiB at rest and 9651 MiB for the sum of the peaks, within 1% of the figures above. On 2026-12-16, with the spill test in the suite, three full runs on core + `bi` each gave 149 passed, 1 skipped, 3 xfailed: 5167–5334 MiB at rest on a fresh stack, 11949–12760 MiB for the sum of the peaks, and at most 12669 MiB (12.4 GiB, sampled) used by the whole VM, 6030–6496 MiB of it before a run on a fresh stack.
- **Core + `orchestration` (task 3.1).** Limits: core 12 GiB (JupyterLab included) + airflow 1.5 GiB = 13.5 GiB; 15.5 GiB with the tests container; the 0.75 GiB of `airflow-init` is a one-shot that has exited by then. Measured on 2026-12-16 (Airflow 3.4.0, WSL2, 24 GiB VM, one worker) during the full `just test`, the `large` module included: the whole VM used 4607 MiB at rest and at most 10778 MiB (sampled). No restart, no OOM kill; the VM's swap went from 301 to 786 MiB.
- **spark-connect** was the tightest in the task 1.7 runs (on 2026-12-16 the worker and the History Server came closer to their limits, see below): the driver keeps the heap and native memory it has taken, about 80% of its limit. After the suite it held 2495 MiB of anonymous memory plus 260 MiB of swap against the former 2.5 GiB limit (it hit the limit 4821 times, with no kill only because the host has swap). Root cause, measured with Native Memory Tracking over three consecutive `just test` runs (taken under a temporary 3.5 GiB limit, which is why the 2.9 to 3.1 GiB below is above the 2.5 GiB limit): NMT stayed flat (about 2.1 GiB committed) while the container's anonymous memory grew from 2.9 to 3.1 GiB and kept rising (threads 621 to 663; one 46 MiB Python process), so the growth is native `malloc` memory outside the JVM's accounting, kept by glibc's per-thread arenas (8 per CPU core, on the 32-CPU host it was measured on). `MALLOC_ARENA_MAX=2` flattens it. It is set on every JVM role (master, workers, Spark Connect, History Server and Hive Metastore) from one shared definition, and every current figure (the table and the after-fix values) was measured with it on. Spark Connect stays at 2.07, 2.10 and 2.13 GiB of anonymous memory after runs 1 to 3, and the limit is now **2.75 GiB**: the final runs peak at 2129–2176 MiB sampled (76–77%) and 2159–2283 MiB by the kernel's `memory.peak` (77–81%), with 0 swap. The same workers went from 3.1, 4.0 and 4.2 GiB of anonymous memory (peak at the 4.5 GiB limit) to 1.7, 2.3 and 2.3 GiB, so their limit stays. The diagnostic NMT flag was removed again.
- **spark-history and spark-master** with a Connect application that ran 48,000 tasks (the rolled event log stays around 10–20 MB: the History Server compacts it, so a 100 MB log never accumulates) and whose page the History Server loaded: history peaks at 642 MiB sampled and 700 MiB by the kernel's `memory.peak`, of 768 (heap capped at 384 MiB, ceiling about 675 MiB). The master is now 263–284 MiB of working set (about 55–57% of 512 MiB; the kernel's `memory.peak` is at most 294 MiB), bounded by construction: the master and the worker daemons run with `-XX:+ExitOnOutOfMemoryError -XX:MaxMetaspaceSize=128m -XX:ReservedCodeCacheSize=48m -XX:MaxDirectMemorySize=64m -XX:ActiveProcessorCount=2` (the `x-spark-daemon` block), caps about 3 to 6 times what the JVM uses (metaspace 41.5 MiB and code cache 8 MiB, measured with `jcmd`). Before the bound it was 300–430 MiB and its kernel `memory.peak` touched the limit once, with no OOM kill. The limits stay. `scripts/ci/measure-memory.sh` now reports restarts and OOM kills (`OOMKilled` and `memory.events` `oom_kill`) and flags any working set at or above 90% of its limit; the final runs showed none. On 2026-12-16 (Spark 4.3.0, full `just test` on core + `bi`) the master read 404 MiB at rest and its `memory.peak` reached the 512 MiB limit, because of page cache: `anon` was at most 298 MiB, 58% of the limit. The History Server read 680 MiB at rest and at most 700 MiB, 91% of its limit (flagged `NEAR LIMIT`), with a `memory.peak` of 757 MiB; what fills it was not measured. Neither had swap in use, a restart or an OOM kill.
- **spark-worker-N** (after the `MALLOC_ARENA_MAX=2` fix) peaks vary between runs, at 2453–3153 MiB of working set and 2479–3216 MiB by the kernel's `memory.peak`, 54–70% of its 4.5 GiB limit; no swap, no kill. Those runs predate the spill test (`test_serialized_cache_larger_than_memory_spills_instead_of_killing_executors`, in the `large` module since 2026-12-15), which caches more data than the executor's storage memory holds, so Spark writes the rest to disk. With it, a full `just test` takes the container to its limit, and `scripts/ci/measure-memory.sh` can flag it `NEAR LIMIT`. What fills it was read from the cgroup's `memory.stat` about every half second on 2026-12-16 (core + `bi`): process memory (anonymous memory, `anon`) peaks at 3974 MiB, 86% of the limit, and most of the rest is page cache (cached files), which the kernel can take back when a process needs the space. A second full run on the same stack, with swap turned off for the container, passed too: `anon` reached 3882 MiB, plus 240 MiB that had gone to swap in the first run, 4122 MiB or 89% of the limit in all. Neither run had an OOM kill or a restart, and the worker's log has no executor that ended. With kernel memory added (about 120 MiB), the second run needed up to about 4240 MiB, which leaves about 365 MiB. By that sum the worker also fits its limit on a host without swap, but that was not tested: 240 MiB stayed in swap. Process memory (swap included) was also higher at the end of the second run than of the first, 4122 against 3996 MiB; whether it keeps growing over more runs was not measured. The worker daemon JVM itself is about 290 MiB (RSS), and the executor adds about 1.7 GiB while the tests run; the cores the worker registers stay at `SPARK_WORKER_CORES` (`--cores` is explicit, so `-XX:ActiveProcessorCount=2` does not change them). Before the fix it sat at the limit with 3.1, 4.0 and 4.2 GiB of anonymous memory (the same glibc arena growth, not page cache).
- **tests container:** it first peaked at 2030 of 2048 MiB (the 256 MB `toPandas()` and a 2 million row `collect()`, whose `Row` objects cost about 1 KiB each in the client). The `collect()` is now 1 million rows, keeping its purpose (a result of many small rows streamed back); the 256 MB `toPandas()` stays (it is larger than one 128 MiB gRPC message). The whole suite now peaks at 1134 to 1138 MiB (the kernel's `memory.peak`, 55% of the limit). The 1.5 GiB seen for the large-data module alone comes from an earlier, separate run of that module before the `collect()` was cut to 1 million rows, so it is not comparable with the whole-suite figure and the 1134–1138 MiB is the current one. The 2 GB limit stays: it keeps about 45% headroom for other hosts. For CI, core + `scale` (14.5 GiB of limits with the shrunk executors) + tests is 16.5 GiB of limits; measured CI use on 2026-12-16 (run 49807000970): at most 9433 of 15701 MiB (sampled) plus 553 MiB of swap for the core with the full `just test`, and 9588 of 15983 MiB (sampled) for core + `bi` with `-m "not large"`; on WSL, core + `scale` used about 10.5 GiB.
- A Connect upload (`createDataFrame`) costs about 8 times its size in driver heap while it is loaded: 96 MB works on a freshly started driver and kills one that has served the suite, so the server rejects uploads above 64 MiB (`spark.sql.session.localRelationSizeLimit`; a client can raise the limit for its own session, so it is a guard against accidents, not a security boundary); a relation of millions of narrow rows still exhausts the heap below that limit. Bigger data goes through S3/Parquet.

On WSL, the available memory is set in `%UserProfile%\.wslconfig` (`memory=24GB`, for example). On native Linux, the machine's RAM is what counts.

## 5. Target repository layout

```
compose.yaml                # entry point: include + profiles
compose/                    # per-domain fragments
  storage.yaml  catalog.yaml  spark.yaml  notebooks.yaml  pipelines.yaml  tests.yaml
  sql.yaml  bi.yaml  orchestration.yaml  bench.yaml  gateway.yaml  uc.yaml
  gateway-mode.yaml         # NOT an include: added to COMPOSE_FILE by `just gateway-on` (ADR-005, ADR-008)
versions.env                # SINGLE source of versions, digests and checksums
.env.example                # host configuration: paths, ports, BIND_ADDRESS, PUBLIC_HOST, memory
docker-bake.hcl             # build of all images
images/                     # one directory per image (Dockerfile + pyproject.toml/uv.lock when Python is involved)
  spark/  hive/  tests/  jupyter/  superset/  airflow/  bench/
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
| 1.7 | Smoke tests (pytest in a `tests` container, profile `test`, client network only): S3 RW, Delta create/insert/update/time travel, HMS catalog, executors distributed across the active workers; catalog cases through the Hive 4.1 shim (partitioned tables; CREATE → DESCRIBE EXTENDED → DROP → re-CREATE; rename, drop and truncate of managed tables, which work because Hive 4's metadata transformer is disabled in `conf/hive/metastore-site.xml`; a database created with an explicit `LOCATION` keeps a Hive 4.2.1 limitation, documented and covered by three strict xfails, the third being the blocked re-CREATE after a DROP); after the full run the HMS log has no `ClassNotFoundException` or `NoClassDefFoundError`; oversized local data through Connect: the server rejects a local relation above 64 MiB with a clear error (`spark.sql.session.localRelationSizeLimit`) instead of letting the shared driver run out of heap (a client can raise the limit for its own session, so it is a guard against accidents, not a security boundary; see §4.1), and a test covers it; `MALLOC_ARENA_MAX=2` on every JVM role (master, workers, Spark Connect, History Server, Hive Metastore) stops native memory growth across runs; real memory usage measured (`scripts/ci/measure-memory.sh`) and §4.1 and the host-setup memory table updated. Delivered with it, on the CI side: Docker and Compose pinned on the runners with strict tools, a weekly `scale` entry in the stack job's matrix, and the Trivy acceptance of the tests image (H7 in the compatibility page) | QA | AR | `just test` green with and without `scale` |
| 1.8 | CI (GitHub Actions): lint (hadolint, yamllint, shellcheck, ruff), `bake` (full-history checkout, since `just build` derives `SOURCE_DATE_EPOCH` from git history; the built image IDs are recorded per commit), `docker compose up --wait` of the core (via `just up`), smoke tests, bilingual parity; `bootstrap-host.sh --dry-run` + function tests in Ubuntu 24.04/26.04 and Debian 12/13 containers; `versions.env` lint (format, and equality of values written twice, e.g. `<NAME>_VERSION` vs the tag in `<NAME>_IMAGE`); check that values cited in `docs/reference/compatibility*.md` match `versions.env`; vulnerability scan of every built image (pinned Trivy or Grype) with the accepted risks listed in the compatibility page; cosign signature verification of the pinned images that publish signatures (at least the socket proxy); `renovate.json` with groups (e.g. Spark + Delta + hadoop-aws together) and custom managers that update every line holding the same version | QA | RR, SR | Green pipeline on the `v2` branch |
| 1.9 | Phase 1 EN/PT docs: installation (WSL, Linux, server on the LAN), architecture, variables, commands, **upgrade from 1.x** (stop 1.x first — same Compose project name and ports; Postgres dump, data sync from MinIO to RustFS); remote access before phase 5 = SSH tunnel; README and README_PT | DW | DR, AR | 100% parity; every command tested; with images already built, `just up` works on a host without internet access (LAN server); installation starts from host setup and the bootstrap script's "next steps" pointer is updated; user-facing known limits: the 64 MiB / narrow-rows / S3-Parquet rule for local data through Connect, "run `just test` on an idle stack or with `-m "not large"`", and the explicit-`LOCATION` limitation (blocked re-CREATE and its recovery), plus the ADR-002 write-up of the disabled metadata transformer and that limitation |
| 1.10 | Legacy removal (Python CLI, templates, per-tier compose files, Makefile); `just build` derives `SOURCE_DATE_EPOCH` and the revision per bake target (`images/<t>`, `conf/<t>`, `versions.env`, `docker-bake.hcl`), so a change to one image does not rebuild the others (moved from 2.1: the 1.7 smoke-test image is already a third image); the per-target epoch and revision come only from the inputs each target consumes, including just the `versions.env` keys it uses, taken from the bake definition (`docker buildx bake --print <target>` args and labels) and not from a second hand-kept list, so a comment or an unrelated pin rebuilds nothing; `just up` and `just test` skip the build when the local images already carry the computed revision label and that revision is a clean commit (not `-dirty` and not `unknown`; otherwise they build as today), so the CLI works offline without a build cache; close the cache-sensitivity gap found in 1.9: `ARG SOURCE_DATE_EPOCH` in the hive image's `hive-dist` stage and the tests image's `COPY --from=venv` moved below its first epoch-keyed `RUN` (rule: no `COPY --from` before the first epoch-keyed `RUN` of a final stage); prune the local and CI build cache before recording reference digests, once, after the cache fix lands, and in CI by bumping the cache-key prefix; update installation options 1 and 2 and ADR-006 (decision 6 and the known gap) | PE | AR, RR | Nothing in the repository references removed files; a stale-cache regression test over every target of the default group passes (a script, compared with `--metadata-file` and `scripts/ci/record-images.sh compare`, that runs weekly next to `scripts/ci/repro-check.sh`): (1) build 1 with `--no-cache` at any epoch, (2) `E2=$(( $(date +%s)+1 ))`, then `sleep 2`, (3) build 2 cached at `SOURCE_DATE_EPOCH=E2`, (4) build 3 with `--no-cache` at `E2` with `GIT_REVISION` held constant, (5) the digests of builds 2 and 3 are equal; a commit that changes only a `versions.env` comment, or a key no target uses, leaves every target's revision and digest unchanged, and a change under `images/hive` changes only hive's; with the images already built, `just up` and `just test` work with no network and no build cache (after `docker builder prune -af`, default route removed as in the 1.9 offline test) |

### Phase 2 — Databricks experience

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 2.1 | Lean Jupyter image (uv, JupyterLab 4, `pyspark-client` 4.2.1, polars, duckdb, pandas, deltalake, jupyterlab-git); authentication with a password the user chooses and can change (`just jupyter-password`; `just init` generates a random one only when none is set; no token to copy and no unauthenticated mode); VS Code can use the server as an existing Jupyter server (its kernels, with the same password); notebooks: quickstart, **parallelism demo with 1 and 2 workers**, Delta time travel; Delta from Python via SQL (MERGE, DESCRIBE HISTORY, RESTORE, OPTIMIZE, VACUUM, VERSION AS OF) — Delta Connect was not adopted in 1.5 (backlog); per-target derivation of `SOURCE_DATE_EPOCH` and the revision is done in 1.10 | AE | RR, SR, DR | Notebooks run from scratch; no Java in the image; the quickstart shows `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED` and the S3/Parquet way around it; notebooks never create schemas with an explicit `LOCATION`; VS Code's Jupyter extension connects to the server with the password and runs a notebook on its kernel |
| 2.2 | Spark Declarative Pipelines: medallion example (bronze/silver/gold) in `pipelines/`, `just pipeline-run` | SE | AR | Pipeline creates the 3 layers idempotently; pipelines never create schemas with an explicit `LOCATION` |
| 2.3 | Trino 484 (`sql`): `delta` and `hive` catalogs with native S3, secrets via `${ENV:...}`, sized JVM | AE | RR, SR | Trino reads and writes the Delta tables created by Spark |
| 2.4 | Superset 6.1 (`bi`): image with pinned drivers (`trino[sqlalchemy]`, psycopg), one-shot `superset-init`, provisioned Trino connection | AE | RR, SR | Login works; sample dataset can be queried |
| 2.5 | Phase 2 EN/PT docs, including using VS Code with the JupyterLab server and the benchmark of the stress-test notebook at four cluster sizes | DW | DR | 100% parity |
| 2.6 | Spark 4.3.0 + Delta 4.5.0 (approved by the owner on 2026-12-15): new pins and `pyspark-client` 4.3.0 in the Spark, Jupyter and tests images; `spark.delta.logStore.s3a.impl=io.delta.storage.S3LogStore` set explicitly; tests for the conditional write against the object store, for the log store and for `REORG TABLE ... APPLY (PURGE)`; ADR-003 amended (decision 5 superseded; decision 2 kept, its reason changed), known limitation SPARK-62332 | SE | RR, SR, AR, DR | RustFS answers 412 to the second conditional create (also after a restart); two Spark drivers appending to one table lose no commit; `just test` (core, and with `sql`), `just test-notebooks` and `just pipeline-run` (twice) pass; tables written by 4.4.1 are read and written by 4.5.0, tables of 4.5.0 are read by Trino and by 4.4.1; no HIGH/CRITICAL finding outside the accepted ones in the scan |

### Phase 3 — Orchestration (Airflow 3.4)

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 3.1 | Airflow 3.4.1 image with the official constraints + `uv.lock`, pinned providers, `pyspark-client`; profile `orchestration`, LocalExecutor, `airflow` database | OE | RR, SR | Authenticated UI; `airflow dags list` without errors |
| 3.2 | Example DAGs: medallion pipeline (SDP), PySpark job via Spark Connect, Delta maintenance (OPTIMIZE/VACUUM), benchmark trigger through `docker-socket-proxy` (Airflow starts a container that Compose created; it never creates one, because a container with any options equals root on the host) | OE | AR, SR | The first 3 DAGs run successfully; the benchmark one is completed in phase 4; a DAG that writes Delta tables repeats only Delta conflict errors, a limited number of times (a task-level retry could write an `INSERT` twice); every write gives the same table when it runs twice, because Airflow runs a task again after a stop or a crash even with no retries; the maintenance DAG runs `VACUUM` only while nothing else writes the table (ADR-003); the socket proxy is on an internal network of its own, shared only with `airflow` |
| 3.3 | EN/PT docs + ADR-004 (the login, the supervisor, the single memory limit and the lightweight alternative, Dagster) | DW | DR | 100% parity; in the README, the home page and the architecture page, Airflow is added to the diagram of today and is no longer purple in the target diagram |

### Phase 4 — Engine lab

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 4.1 | Data: pinned `tpchgen-cli` generates SF1 and SF10 Parquet in `s3://bench/tpch/sf{N}/` and in a local volume; the same files registered as EXTERNAL Parquet tables `bench_tpch_sf{N}.<table>` in the metastore through Spark Connect (no Delta copy, decision D8); a read-only S3 key limited to `bench/tpch/`, created by storage-init | BE | RR | Deterministic generation (same checksum on every run); row counts match through Spark Connect and Trino; the read-only key is refused everything outside `bench/tpch/` |
| 4.2 | `bench/` harness (Python, uv): `Engine` interface and adapters for **Spark cluster (Connect)**, **Spark local**, **Polars**, **pandas**, **DuckDB**, **DataFusion**, **Daft**, **Sail** (Spark Connect compatible, runs the same PySpark code), **Trino**; 22 TPC-H queries in SQL + DataFrame implementations for Polars and pandas | BE | AR, RR | All engines answer the 22 queries on SF1 with results validated against the reference (done: 8 of 9 at 22/22; Trino 21/22 on the stack's default query memory, Q21 moved to 4.3) |
| 4.3 | Isolated runner: `bench` image with identical CPU and memory limits ("1 worker" scenario = 4 CPU/4 GB; scenario `4x8` = 4 CPU/8 GB, which replaced "2 workers" = 8 CPU/8 GB by owner decision on 2026-12-18); collects time, CPU and peak memory (cgroup `memory.peak`); N repetitions, cold/warm runs (cold is repetition 1 of a query: a new process for the engines in the runner; for Spark Connect and Trino the first run in a new client session on a server that has already run SQL, because one untimed statement, `SELECT count(*) FROM nation`, runs right before each server's turn); records versions and hardware; results → Delta table `bench.results` + CSV; a round is described by a file in the repository and its containers are created by Compose, because the Airflow DAG can only start them, without parameters | BE | AR, RR | Full round reproducible via `just bench` and via the Airflow DAG; Trino Q21 validated at SF1 in at least one scenario (at 4x4 it passes or is recorded as over its memory limit, under a memory rule fixed before the run) |
| 4.4 | Analysis: comparison notebook + Superset dashboard | AE | DR | Charts by query, engine and scale |
| 4.5 | EN/PT methodology: fairness rules, limitations (pandas only on SF1, Spark overhead on small data), how to add an engine | DW + BE | DR, AR | 100% parity; the benchmark lab is added to the diagram of today and is no longer purple in the target diagram, as in 3.3 |

### Phase 5 — Remote access, security and Unity Catalog

| ID | Task | Executor | Reviewers | Acceptance criteria |
|---|---|---|---|---|
| 5.1 | Caddy gateway (`gateway`): single entry point, routing by path or hostname, basic auth on the UIs without authentication, TLS (required for Trino password auth), gRPC (h2c) proxying of Spark Connect with token authentication; Superset behind the gateway: `ProxyFix` (`ENABLE_PROXY_FIX`: the client address for the login throttle, the scheme and the host) is switched on only when the gateway is the only way to reach Superset (port 8088 not published), and the `Host` the client sends must be `PUBLIC_HOST`, `localhost` or an IP address (the gateway does not rewrite it; the Host guard of `conf/superset/superset_config.py` answers 400 to any other name; see ADR-008). Airflow behind the gateway: the same rule applies to the `Host` (`conf/airflow/flumendata_auth.py`), `[api] base_url` is the public address while `[core] execution_api_server_url` stays on `localhost` (the tasks use it), and the api-server trusts proxy headers only when port 8085 is not published. | PE | SR, AR | Access from another computer on the LAN with everything authenticated |
| 5.2 | Full security review (secrets, ports, images, permissions, Docker socket) | SR | — | No open blocking findings; the four Ubuntu-based images (Spark and bench on jammy, Hive and Unity Catalog on noble) upgrade `libsqlite3-0` (USN-9511-1); the Hive and Unity Catalog images have the Ubuntu fix for CVE-2026-150246 (jammy, the base of Spark and bench, is not affected) |
| 5.3 | Unity Catalog 0.8 proof of concept (`uc`): Spark with a 3-level catalog, managed tables, impact on Trino and Superset; go/no-go ADR | SE | AR, RR | ADR published in EN/PT with a recommendation |
| 5.4 | Release 2.0.0: EN/PT CHANGELOG, tag, PR `v2` → `main` | orchestrator | all | Green CI; checklist complete; one architecture diagram is left, because the target is what runs (Unity Catalog stays in it only if the ADR of 5.3 recommends it); before the PR, `stale-cache-check.sh` and `repro-check.sh` take the jars from the Maven mirror as `build-cached.sh` does (the weekly jobs start to run when the workflow reaches `main`, and Maven Central refuses hosted runners) |

### Backlog (after 2.0)

- Superset: `allow_multi_catalog` of the provisioned Trino connection (off today), so that one connection shows every catalog the user may read.
- Superset: TCP keepalive on gunicorn's listener, so that a client that vanished does not keep a connection slot of a worker that is no longer recycled (see `images/superset/serve.sh`).
- MLflow 3 (with the model registry in Unity Catalog, if Unity Catalog becomes a go under ADR-012).
- Unity Catalog for SQL and BI: two short tests on the `uc` profile.
  - Test 1 checks the first item of "What would change the answer" in [ADR-012](../adr/0012-unity-catalog.md#what-would-change-the-answer). Test 2 is a route the ADR did not consider.
  - Record both results in ADR-012. A pass is one input to a new go/no-go, not a go: the other reasons of the no-go still stand.
  1. **Trino reads UC through the Iceberg REST endpoint that UC exposes.** Use Delta tables that also write Iceberg metadata (UniForm), managed and external, on RustFS. The PoC did not try this route. Security, because UC's API has no authorization (H13):
     - every Trino user would reach UC tables, Superset users and the gateway user included;
     - so add the catalog to `conf/trino/rules.json` (read-only for `superset`), give Trino the read-only S3 key, and review H13 again.

     Record which table properties UniForm required on the managed tables (UC managed tables are catalog-managed, with deletion vectors, row tracking, column mapping and v2 checkpoints), and whether ADR-003 needs an amendment.
  2. **A Spark Thrift Server (HiveServer2, JDBC) as a second Superset database next to Trino.** Give it the UC catalog and `spark.sql.defaultCatalog=uc`. Test SQL Lab and one dashboard over a managed UC table, and a join with a Hive Metastore table. Check:
     - its memory against the 16 GB budget, since it is a second long-running Spark application beside Spark Connect;
     - whether the Spark image has the Thrift server module;
     - that Superset needs a HiveServer2 driver, a change to its lock and a rescan, and a new kind of connection, which reopens H9 (PostgreSQL and Trino only);
     - authentication: none by default (LDAP or custom can be set). The server stays on the internal network, with its ports never published. It can sit behind the gateway only with the HTTP transport;
     - a read-only connection in Superset (no DML from SQL Lab), because the Thrift server is a second Spark driver and ADR-003 keeps Spark Connect as the writer of shared tables;
     - executor capacity: it shares the executor of the single default worker with Spark Connect (ADR-007), so its queries queue behind notebook sessions.

     Trino cannot query through the Thrift server, because it has no HiveServer2 connector.
- Delta Connect (Python `DeltaTable` API over Spark Connect): server jars on the Spark image plus a lock override for `delta-spark` (candidate jars listed in the compatibility page).
- Slimmer images: replace the full AWS SDK v2 bundle (also the 690 MB one in the bench image) with the modules S3A needs; prune heavy unused jars from the metastore image after the 1.7 catalog tests.
- Optional checksum-pinned drop-ins for Spark-bundled jars flagged by Trivy (Jackson 2.21.7, snappy-java 1.1.10.9, lz4-java 1.11.4), each kept only if the 1.7 smoke tests pass (see "Accepted Trivy findings" in the compatibility page).
- A larger Spark Connect driver heap when memory allows (it would raise the 64 MiB upload guard).
- dbt (Spark adapter).
- VS Code beyond the JupyterLab server (2.1): a locked local Spark Connect client environment (the Databricks Connect way of working) and a devcontainer on the Jupyter image.
- JupyterLab hardening (2.1 reviews): DuckDB extensions baked into the image (httpfs, delta) with checksums from `versions.env`, or extension auto-install turned off; a notebook-scoped S3 key (reads the lakehouse, writes only `storage/` scratch) instead of the workload key; an optional bind address for JupyterLab separate from `BIND_ADDRESS`.
- JupyterLab memory (2.5 reviews): a JupyterLab memory limit that can be set in `.env`, keeping 1 GiB as the default so the 16 GB budget holds, with a note on how to raise it on larger hosts; and a decision on ending idle kernels automatically (`cull_idle_timeout`).
- Spark and Trino race test (2.5): bring the scripts of the 2026-12-15 sessions into `tests/`, behind a marker that `just test` does not run by default, so that the repeat ADR-003 asks for needs nothing outside the repository.
- Quickstart notebook (2.5 review): cell c09 of `notebooks/examples/01_quickstart.ipynb` still says shared Delta tables are written only through Spark Connect; reword it to match the rule of ADR-003 (true for notebook clients, but not the whole rule).
- Migrate the documentation to Zensical once it has native i18n.
- Local image cache (pull-through registry) to avoid depending on external registries.
- Benchmark (4.3 reviews): the scenario layout is one file per scenario (`bench/scenarios/*.env`, done); the uid 10004 of the runtime user as one bake variable shared by the bench and airflow images; wipe the staged Parquet after a verified upload; a heavier warm-up that runs scan and aggregation code on a mid-size table other than `lineitem`; record each server's uptime in the pre-run check; a time limit on the warm-up and on the post-run Spark snapshot; a `_run_engine` unit test with Trino (warm-up before the cgroup reading and the sampler); run a round under a real 16 GB limit before the docs claim 16 GB; token authentication for Spark Connect and authentication for Trino across the stack (phase 5, G4); add the `airflow-logs` volume to the secret scans.
- Benchmark (4.3 second reviews): read and verify the memory and memory-plus-swap limits of the Spark driver and of Trino live, like RustFS; record the run path (`just bench` or the DAG), the services running beside the round and the Docker Engine and Compose versions; RustFS's scenario memory in `bench/scenarios/*.env` as the single source; digests of `conf/trino-scenario` and `conf/spark` in the provenance; `just up` derives the scenario services from the label instead of a hard-coded list; skip a cut-off round on load when all its rows are already in the table; a test that the shell and Python package digests agree; optionally a separate watcher task instead of failing the loader; the loader opens each round directory with `O_DIRECTORY|O_NOFOLLOW` and reads relative to it (`dir_fd`).
- Benchmark (4.4 reviews and 4.5): the notebook warns when a charted round's `warm_up.status` is not `ok`; the comment in `bench/flumendata_bench/runner.py` (the warm-up) says "Delta log", but the benchmark tables are external Parquet; measure the Spark Connect driver with 1 CPU against an unlimited one (not measured, so the methodology says so).
- Benchmark (4.5 reviews): re-derive the `4x8` driver heap (1536 MiB in a container of 2048 MiB leaves less than the driver's measured native memory of about 520 MiB; the driver was at 89% of its limit in the reference round) or confirm it over more rounds, and correct the comment at `bench/scenarios/4x8.env:6` ("Heaps follow the rule of 4x4.env").
- Security scan (SQLite hotfix review): scope the OS rows of `.trivyignore.yaml` by package (`purls`, for example `pkg:deb/debian/libsqlite3-0`) instead of by image and OS only.
- Security scan (task 5.2 reviews): about 60 MEDIUM findings in the Ubuntu-based images that Ubuntu already fixed (a full upgrade from the pinned snapshot); a build-time check of the Hive image's non-root `USER` (`images/hive` has no `verify-build.sh`); assert that apt sources come only from the snapshot (`sources.list.d` empty, or the candidate's origin); make `gen-trivyignore` refuse an expiry marker outside the Decision cell, and dated plus overlapping undated rows of one ID; make `check-pins` enforce `pull_policy: never` on `flumendata.local/*` images; a newer PostgreSQL image digest (its `gosu` binary has a CRITICAL Go finding; libxml2 CVE-2026-6653 has no fix yet).
- Checks (task 5.4 reviews):
  - A lint that every script CI runs by path keeps mode 100755 in the git index. An edit from Windows over `\\wsl.localhost` drops the bit, and `just lint` does not see it.
  - `check-pins`: the client services (`jupyterlab`, `superset`, `airflow`) never join the `cluster` network, and the Hive and Spark services keep `read_only` (H1 and H3).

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
| Airflow too heavy | all its processes in a single container, at most two tasks at a time; Dagster documented as an alternative |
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
- [x] 1.7 Smoke tests
- [x] 1.8 CI + Renovate
- [x] 1.9 Phase 1 docs
- [x] 1.10 Legacy removal
- [x] 2.1 Lean Jupyter + notebooks
- [x] 2.2 Declarative Pipelines
- [x] 2.3 Trino 484
- [x] 2.4 Superset 6.1
- [x] 2.5 Phase 2 docs
- [x] 2.6 Spark 4.3.0 + Delta 4.5.0
- [x] 3.1 Airflow 3.4 image
- [x] 3.2 Example DAGs
- [x] 3.3 Phase 3 docs
- [x] 4.1 TPC-H data
- [x] 4.2 Harness + adapters
- [x] 4.3 Isolated runner + results
- [x] 4.4 Analysis notebook and dashboard
- [x] 4.5 Methodology
- [x] 5.1 Caddy gateway
- [x] 5.2 Security review
- [x] 5.3 Unity Catalog PoC
- [x] 5.4 Release 2.0.0
