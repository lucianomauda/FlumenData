# ADR-009: Engine benchmark: derived from TPC-H, one budget for every engine

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-18 (D1 amended the same day, during task 4.3; decision 10 amended on 2026-12-19, the server warm-up) |
| Tasks | 4.0 (versions and sources), 4.1 (data), 4.2 (harness and engines), 4.3 (runner, scenarios, results), 4.4 (notebook and dashboard), 4.5 (documentation) |

## Context

One goal of FlumenData is to be the tool a data project is built on, and the first question of such a project is which engine to run it on. The stack already runs Spark and Trino. DuckDB, DataFusion, Polars, pandas, Daft and Sail are the engines people compare them with. A comparison is only useful if it is fair and can be repeated by someone else: the same data, the same CPU and memory, an answer checked for correctness, and every number kept with the facts that explain it.

Three things make that hard on a homelab. The engines are different kinds of thing (a library in a process, a server, a cluster), so "the same limits" has to be defined. The host is a laptop-class machine, often a WSL2 VM with a disk cache the benchmark cannot control. And the standard workload, TPC-H, has rules about how its name and its data may be used.

Phase 4 of the [plan](../roadmap/v2-plan.md) builds the lab. The owner took the decisions below on 2026-12-18 (D1 to D8) and amended D1 during the fix round of task 4.3.

## Decision

### The workload and the data

1. **The queries are derived from TPC-H.** The 22 queries run with the parameters of the validation run of the specification. Data comes from `tpchgen-cli`, whose authors verify its output byte for byte against the official `dbgen`, and which is deterministic: a manifest with the sha256 of every file is the proof, and a round refuses data whose manifest differs from the committed reference.
2. **Scales (D2).** SF1 is the default and the validation scale. SF10 exists on demand (`just bench-data 10`, the round `full-sf10`) and **nothing in v2 runs it** (owner, 2026-12-18). pandas and Daft hold the tables in memory and run at SF1 only. There is no SF100.
3. **Every engine reads the same Parquet files from RustFS (D8).** The files are in `s3://bench/tpch/sf{N}/<table>/`. The engines in the runner read them directly with a read-only key limited to `bench/tpch/`; Spark and Trino read the same files as external tables of the metastore, with the stack's workload key. There is **no Delta copy** and no local copy for any engine. Reason: a Delta table is a different input, a format only some engines read, and costs another copy plus a Spark pass; a local copy would hide the object-store path that the cluster and Trino always take. A comparison must give every engine the same bytes through the same path. DuckDB's S3 extension is baked into the image with a checksum.

### The budget (D1 as amended, D3, D4)

4. **A scenario is a total budget of CPUs and memory** named `<CPUs>x<GiB>`; the two numbers need not be equal. Two scenarios exist: `4x4` (4 CPUs, 4 GiB, intended for 16 GB hosts and measured on a 24 GiB host) and `4x8` (4 CPUs, 8 GiB, for a host of about 24 GB). The first design had `4x4` and an `8x8` with two workers; the owner replaced `8x8` by `4x8` because at SF1, in the development rounds of the first harness (not kept), more CPUs changed nothing (`8x8` behaved like `4x4`) and memory was the constraint (one engine was killed on one query at 4 GiB).
5. **Every engine gets exactly the budget.** In-process engines run in a runner container that has it as its limit (`bench-runner` for `4x4`, `bench-runner-2` for `4x8`). The **whole Spark cluster, driver and worker, is inside the budget**: `4x4` is a driver of 1 CPU and 1280 MiB plus a worker of 3 CPUs and 2816 MiB; `4x8` is 1 CPU and 2048 MiB plus 3 CPUs and 6144 MiB. The JVM heaps follow a rule taken from measured rounds: a heap is what is left of its container after the native memory that was measured and a margin of about 300 MiB (driver 512 MiB and executor 1600 MiB at `4x4`; 1536 MiB and 4608 MiB at `4x8`). The `4x8` driver heap is the exception: 2048 MiB minus 1536 MiB leaves 512 MiB, less than the driver's measured native memory of about 520 MiB. In the reference round the driver used 1827 of 2048 MiB of anonymous memory (89%) and was not killed; whether that heap is right is an open item of the plan. **Trino gets the whole budget (D3)**: its CPUs and memory, a heap of 75% of the container, memory per query per node of 50% of the heap and a headroom of 25%. The Spark master and RustFS (2 GiB during rounds) stay outside the budget and are disclosed; the master was measured in the reference rounds (up to 422 MiB, plan section 4.1) and a round does not record it, and RustFS has no CPU limit. No container of a scenario can use swap. The numbers of each scenario are in one file, `bench/scenarios/<name>.env`.
6. **The budget is applied by a recipe and verified by the runner (D4).** `just bench-scenario <scenario>` resizes the Spark cluster, Trino and RustFS with variables of that one command (never `.env`) and labels what it changed; `just up` brings every default back. The DAG never changes containers. Before a round the runner reads its own cgroup, Trino's `/v1/status` and the Spark cluster through Spark Connect, and **refuses a round that does not match** with a message that names the command that fixes it; it checks again after every server engine. A row carries `scenario_applied`, the result of those checks.

### Results and answers (D5, D6, D7)

7. **Results (D5).** The runner writes JSON lines to a volume and holds no write key and writes no table itself; the loader does. A loader merges them into the Delta table `bench.results` through Spark Connect (idempotent), as the third task of the benchmark DAG (`run_benchmark`, `run_benchmark_4x8`, `load_results`) and in `just bench`. The CSV comes from the table (`just bench-export`). A failed, killed or invalid run is a row like the others.
8. **Reference answers (D6).** They are read when the tests and rounds run, from the answer sets stored in the `tpch` extension of DuckDB (`tpch_answers()`; the extension is baked with a checksum), and are **never committed**: the official answer files carry the TPC end-user licence, whose clauses on copying and redistribution do not allow shipping them in the repository. Where there is no official answer, two independent engines must agree (`agree`: DuckDB and Spark), and a row is stored as `unvalidated`. Validation uses the tolerance and order rules of the specification.
9. **Wording (D7).** Results are "derived from TPC-H" and are never called TPC-H results. Wherever results are shown (the methodology page, the notebook, the dashboard) the exact sentence of the TPC fair-use policy appears: "The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification." The environment is disclosed with every row and the deviations (SQL dialects, no refresh functions) are listed.

### Measurement

10. **Cold is a new process for the engines in the runner, and a new client session on a warmed-up server for Spark Connect and Trino.** Every query runs in a child process of its own; repetition 1 is cold and the later ones are warm. Right before each server engine's turn the runner sends one untimed statement, `SELECT count(*) FROM nation`, so the server's own start-up is not charged to its first query; its time is stored in `engine_run.warm_up`. The operating system's file cache cannot be dropped without privileges, and on WSL2 the Windows host caches the virtual disk, so cold is never truly cold. The warm-up leaves a residual (the first queries of Trino in the first round after a restart are about 1 s slower), so cold times are compared only between rounds with the same history (both reference rounds ran right after `just bench-scenario`). This is said in the methodology.
11. **Failures are results.** An engine killed by the kernel (exit code -9), a timeout and a wrong answer are stored; every query and repetition an engine process did not report becomes an error row.
12. **Memory is measured with several named instruments**, never one number: the client's sampled resident memory, the runner's cgroup, Trino's sampled JVM memory and the Spark workers' cgroup. The Spark driver is in none of the server columns because a client cannot read its cgroup.
13. **Provenance on every row:** the commit (full SHA) and whether the tree was dirty, the image revision and the digest of the harness code, all when the runner container was created; the digest of the code that ran; the data manifest and whether it equals the reference; the round file's hash; the effective settings; the host; and the RustFS memory limit.

### Security record {#security}

The runners (`bench-runner` and `bench-runner-2`, one per scenario) are the only containers that Airflow may start. Each holds only the read-only benchmark key, which can read `s3://bench/tpch/` and nothing else; no write key, no Docker socket, no `privileged`, never root and no writable host mount, all enforced by `scripts/check-pins.sh`. A DAG can read the runner's environment (the Docker inspect call returns it), which is why that key is the only credential in it.

This isolation has a limit that the [compatibility page](../reference/compatibility.md) records as condition H11: like every client of the client network, a runner reaches Spark Connect and Trino, which have no authentication inside the stack and reach the LAN only through the gateway. Through them a process in the runner can read and write every table and run code on the Spark workers, which hold the workload key. The isolation covers what a DAG can read from the runner, the socket, the host mounts and the published ports, not the client network. The gateway of task 5.1 authenticates what comes from the LAN, not the client network, so this limit stays. The condition that the runner prints no secret is enforced by the harness, which scrubs its output, and by its tests, not by `check-pins.sh`. Whoever can write the `bench/` directory is an Airflow administrator, because Airflow imports it in its task process, like `dags/` and `pipelines/`.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Compare the engines without limits | The result would measure the host, not the engines, and could not be repeated on another machine |
| A Delta copy of the data for Spark and Trino, local Parquet for the others | Different inputs and different paths: the comparison would measure the formats and the storage as much as the engines |
| Every engine on local disk | The Spark cluster and Trino cannot read a volume of another container, and the object store is the path a lakehouse uses |
| Trino at its normal limits (3 GiB) | Unequal budget; at the stack defaults it also fails Q21 on the per-node query memory, which would be an artefact of the setup |
| A scenario with two workers and equal CPUs and GiB (`8x8`) | In the development rounds, more CPUs changed nothing at SF1; memory was what mattered, and a total budget need not be square |
| Spark driver outside the budget, or without a CPU limit | The driver would have all the host's threads while the others have four; the whole cluster is given the same budget |
| Committing the official TPC answer files | The TPC end-user licence does not allow redistributing them |
| A DAG with parameters to choose the round | Anyone who can trigger a DAG would choose what a privileged container runs; the round is the container's command and a file under review |
| Keep one executor alive while a scenario is applied | Implemented, then reverted by the owner on 2026-12-19: the warm-up also starts the executor, and the kept executor cost about 1 GiB during Trino's turn, which threatens the 16 GB recommendation |
| Document the cold time of the first query only, with no warm-up | The first query of a server engine paid for the start-up of a freshly restarted server, and only in the first round after `just bench-scenario`; that cold time was not repeatable |

## Consequences

Positive:

- The comparison is repeatable on any host of the supported kinds, and the budget is the same for every engine and checked by the runner.
- Every number comes with the facts that explain it, and failures are visible instead of removed.
- A new engine or workload is an adapter and a round file ([Add an engine](../benchmark/add-an-engine.md)).
- The same lab runs from the command line and from Airflow and gives the same rows apart from times.

Negative:

- Reading from RustFS makes the object store part of every result, and RustFS and the Spark master sit outside the budget; both are disclosed but not removed.
- `4x4` is intended for 16 GB hosts and was measured on a 24 GiB host (a host peak of 11339 of 24445 MiB in the reference round); it has not been run on a real 16 GB host. `4x8` needs a host of about 24 GB.
- At SF1 the data is small; a Spark job's fixed costs dominate, so SF1 ratios are not ratios at scale. SF10 is on demand only.
- Cold is not truly cold. For the servers it includes what a new session and the first run of a query prepare, and a small residual of the server's first queries after a restart remains.
- The runner can reach Spark Connect and Trino, which have no authentication on the client network (the gateway authenticates only the LAN side).
- The scenario recipe resizes running services and `just up` undoes it; a user must apply the scenario after the stack is up.

## Implementation

- `images/bench/` (bake target `bench`): the engines, `images/bench/datagen.py` and the baked DuckDB extensions; `compose/bench.yaml`: the runners, the loader and the data generator.
- `bench/flumendata_bench/`: the harness, the engines, the validation, the runner and the loader; `bench/rounds/*.yaml`: the rounds; `bench/scenarios/*.env`: the scenarios; `bench/queries/`: the queries.
- `scripts/bench-scenario.sh`, `conf/trino-scenario/`: applying a scenario. `justfile`: `bench-data`, `bench-scenario`, `bench`, `bench-create`, `bench-load`, `bench-export`, `bench-reset`.
- `compose/storage.yaml`: the read-only policy and key of the benchmark; `scripts/check-pins.sh`: the runner conditions.
- `dags/example_benchmark_trigger.py`, `dags/fd_lib/benchmark.py`: the DAG.
- `notebooks/examples/05_engine_lab.ipynb`, `images/superset/provision_bench.py`: the notebook and the dashboard.
- [Methodology](../benchmark/methodology.md): the rules and how to read the results.

## References

- TPC, Fair Use of TPC Benchmarks (quick reference): <https://www.tpc.org/TPC_Documents_Current_Versions/pdf/Fair_Use_Quick_Reference_v1.0.0.pdf>
- TPC end-user licence agreement: <https://tpc.org/TPC_Documents_Current_Versions/txt/eula.txt>
- `tpchgen-cli`, the data generator: <https://github.com/datafusion-contrib/tpcgen-rs>
- Trino deployment, JVM and memory settings: <https://trino.io/docs/current/installation/deployment.html>
- [Plan, section 3, decision table](../roadmap/v2-plan.md)
