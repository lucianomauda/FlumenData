# Engine benchmark methodology

The engine lab runs the same 22 analytical queries on nine engines, gives every engine the same CPU and memory budget, reads the same Parquet files, checks every answer, and stores each timing in a Delta table that a notebook and a dashboard read. This page says what is measured and how, which rules make the comparison fair, where it stops being fair, and how to run a round and read its results. Why the lab is built this way is recorded in [ADR-009](../adr/0009-engine-benchmark.md); to put another engine in it, see [Add an engine](add-an-engine.md).

!!! warning "Not TPC-H results"
    The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification.

    This is the wording of the TPC fair-use policy. It is shown wherever results are shown: this page, the notebook and the dashboard. The numbers are never called "TPC-H results" and never compared with published ones.

## What the lab measures {#what-is-measured}

One **round** is a file in `bench/rounds/` that names the engines, the scale factors, the queries, the repetitions and a time limit per query. For every engine and every scale, the runner executes every query the requested number of times and writes one result row per (engine, scale, query, repetition).

- **Time.** Wall-clock time of one query, from the call to the last row in the client's hands. Getting the rows to the client is part of the time, as it is for every client of a database.
- **CPU time.** The user and system seconds of the engine's process tree, and the container's CPU seconds around the whole engine.
- **Memory.** Several instruments that do not measure the same thing; [Memory and CPU instruments](#instruments) lists them.
- **Correctness.** Nothing counts as a timing until its answer passes [validation](#validation).
- **Context.** Every row carries the engine and library versions, the effective settings, the scenario and whether it was verified, the host, the data and the code that ran ([result fields](#result-fields)).

The queries are the 22 queries of TPC-H with the parameters of its validation run, as SQL files in `bench/queries/sql/` (a dialect file only where an engine cannot run the common text) or, for Polars and pandas, as DataFrame code. The differences from the specification are listed in [Limits of the comparison](#limits). No refresh functions, no throughput test and no composite metric are run.

## The engines {#engines}

| Engine | What it is | Where it runs | Reads the data | Money type |
|---|---|---|---|---|
| `duckdb` | In-process SQL engine | Runner container | Lazily, on every query | Decimal |
| `datafusion` | In-process SQL engine | Runner container | Lazily, on every query | Decimal |
| `polars` | DataFrame code, lazy | Runner container | Lazily, on every query | Decimal (38,6) |
| `sail` | Spark-compatible server started in the process, with a PySpark client | Runner container | Lazily, on every query | Decimal |
| `daft` | DataFrame and SQL | Runner container | Read into memory once | float64 |
| `pandas` | DataFrame code | Runner container | Read into memory once | float64 |
| `spark_local` | Spark in local mode (`local[N]`) | Runner container | Lazily, on every query | Decimal |
| `spark_connect` | The stack's Spark cluster through Spark Connect | Other containers | Lazily, on every query | Decimal |
| `trino` | The stack's Trino | Another container | Lazily, on every query | Decimal |

Every engine reads the same Parquet files from RustFS, `s3://bench/tpch/sf{N}/<table>/`: the engines in the runner with the read-only key limited to `bench/tpch/`, and Spark and Trino, as external tables, with the stack's workload key. The bytes and the path are the same. There is no Delta copy and no local copy for any engine. Spark and Trino see the files as external tables of the metastore (`bench_tpch_sf{N}.<table>`); the other engines read the files directly.

## Scenarios: one budget for every engine {#scenarios}

A **scenario** is a total budget of CPUs and memory, named `<CPUs>x<GiB>`. Every engine gets exactly that budget, and the CPUs need not equal the GiB.

| | `4x4` | `4x8` |
|---|---|---|
| For | Intended for 16 GB hosts (measured on a 24 GiB host) | A host of about 24 GB |
| Budget | 4 CPUs, 4 GiB | 4 CPUs, 8 GiB |
| Runner container (in-process engines) | `bench-runner`: 4 CPUs, 4 GiB | `bench-runner-2`: 4 CPUs, 8 GiB |
| Spark driver (`spark-connect`) | 1 CPU, 1280 MiB | 1 CPU, 2048 MiB |
| Spark worker | 3 CPUs, 2816 MiB | 3 CPUs, 6144 MiB |
| Trino | 4 CPUs, 4 GiB | 4 CPUs, 8 GiB |

The numbers of a scenario live in one place, `bench/scenarios/<name>.env`. The recipe that applies a scenario and the check that refuses a round when the stack does not match it both read that file, so they cannot disagree; the file also holds the JVM heaps of the Spark driver and executor (driver 512 MiB and executor 1600 MiB at `4x4`; 1536 MiB and 4608 MiB at `4x8`). The driver and the worker memory add up to the budget, and a heap is what is left of its container after the native memory measured in test rounds and a margin of about 300 MiB. The `4x8` driver heap is the exception: 2048 MiB minus its 1536 MiB heap leaves 512 MiB, less than the driver's measured native memory of about 520 MiB. In the reference round the driver used 1827 of 2048 MiB of anonymous memory (89%, near its limit) and was not killed; whether that heap is right is an open item of the plan.

- **The whole Spark cluster is inside the budget.** The driver and the worker together have the CPUs and the memory of the scenario, like every other engine. The Spark master and RustFS are outside it: the master keeps 512 MiB and RustFS gets 2 GiB during rounds (a smaller RustFS stalls reads). They are disclosed here. The master was measured in the reference rounds (up to 422 MiB); a round does not record it. RustFS has no CPU limit.
- **Trino gets the whole budget**, with its heap at 75% of the container, the memory per query per node at 50% of that heap and a headroom of 25% of it. Outside a round Trino keeps its normal limits.
- **No container of a scenario can use swap.** The memory limit and the memory-plus-swap limit are the same number.
- **Engines with a memory cap of their own** (DuckDB, DataFusion, Sail, Spark local) get 75% of the budget; the rest is the interpreter, buffers outside the engine's accounting and the page cache the kernel charges to the container.
- **`4x4` is intended for 16 GB hosts and was measured on a 24 GiB host.** The limits of the stack plus the runner add up to more than 16 GB, so the claim rests on measured use. On the 24 GiB host the peak of the whole host was 11339 MiB of 24445 MiB during the `4x4` reference round (through the DAG, with Airflow up) and 14325 MiB during the `4x8` round (with `just bench`, Airflow down). It has not been run on a real 16 GB host. The plan's combination for a round on 16 GB is the core plus `sql`, with `orchestration` only on the DAG path, without `bi` or `scale` and with no notebook session open. `4x8` needs a host of about 24 GB and `just bench-scenario 4x8` refuses a smaller one.

In the development rounds of the first harness (not kept), more CPUs did not change the SF1 results (an earlier `8x8` scenario behaved like `4x4`); memory was the constraint, for example one engine killed at 4 GiB on one query. That is why the second scenario adds memory, not CPUs. The reference rounds have the same 4 CPUs and 4 or 8 GiB, one run each, through different paths (`4x4` through the DAG with Airflow up, `4x8` with `just bench`). The warm totals of the engines that ran every query moved by at most about 8%, in both directions (Spark Connect faster at `4x8`, Trino slower), which one run per scenario cannot tell from noise ([Reference rounds](#reference-rounds)). What the extra memory measurably did: Daft's kill on Q21 is gone, and the Spark worker had no `memory.max` events instead of 190.

## Fairness rules {#fairness}

1. **One total budget per scenario, the same for every engine.** See [Scenarios](#scenarios).
2. **The budget is applied and then checked.** `just bench-scenario <scenario>` resizes the Spark cluster, Trino and RustFS; the runner container has its limits from compose. Before a round, the runner reads its own cgroup, Trino's status (processors, heap, memory pool) and the Spark cluster through Spark Connect (executor cores and memory, driver CPUs and heap, and, through a small job, the cgroup of every worker container: CPUs, memory, swap). It **refuses** a round that does not match, with the command that fixes it, and nothing runs. After every server engine it checks again.
3. **Threads are set.** A CFS quota does not change what `os.cpu_count()` reports, so every engine is given the scenario's CPU count explicitly, in its own setting and in the thread-pool variables of the native libraries.
4. **One engine at a time.** Engines run one after the other, every query in a child process of its own, and the rest of the stack is idle during a round. A lock allows one round at a time. The engines inside the runner go first and the servers last, because a JVM keeps the heap it grew to.
5. **Every answer is validated** before its time counts.
6. **The same data.** Every engine reads the same files; the runner refuses a round whose data manifest differs from the committed reference of the generator.
7. **Nothing hidden.** Everything that differs between engines is a field of the result row: how the engine reads the data, the type of money, the SQL variant, the effective settings.

## Cold and warm runs {#cold-warm}

A round that is not a smoke round repeats every query at least three times in the same child process. Repetition 1 is **cold** and repetitions 2 and later are **warm** (`run_kind` is `cold` or `warm`).

- **For the engines inside the runner, "cold" means a new process.** Every query runs in a child process of its own, so the engine, its JIT and its own caches start empty. It does not mean that the operating system's file cache is empty: the runner cannot drop it without privileges.
- **On WSL2 the first read is never truly cold.** The Windows host caches the virtual disk of the distro; on the development host a "direct" read measured about 15 GB/s, far above what the disk does. Compare cold times between engines on the same host, never as a statement about a disk.
- **For the servers (Spark Connect and Trino), "cold" is the first run of the query in a new client session, on a server that has already run SQL.** The server keeps running between queries, so only the client process is new. The cold time includes what a new session sets up again and what the first run of a query prepares that its repetitions reuse (the generated code and, on Spark, the session's table metadata and file listings).
- **The server warm-up.** Right before each server engine's turn the runner sends one untimed statement, `SELECT count(*) FROM nation`, to the server. It warms the server's own code and its first connections to the storage and the metastore and, on Spark, starts an executor, so the first query of the round does not pay for the server's start-up. The same statement is used for both servers, and its time is stored in `engine_run.warm_up`.
- **What the warm-up does not remove.** In the first round after a restart, the first queries of Trino are about 1 s slower. Compare cold times only between rounds with the same history: both reference rounds ran right after `just bench-scenario`, which recreated Spark Connect, the Spark worker and Trino, so a second `just bench`, or a DAG round on a stack that has been up for a while, has a different history. For Trino the warm-up time shows a restart: in two consecutive `smoke-servers` rounds at `4x4`, `engine_run.warm_up.wall_s` was 0.52 s right after a restart and 0.06 s in the next round (about 9 times). For Spark Connect it does not: in those rounds it was 2.2 s and 0.4 s (about 5.5 times), but in a full round Spark Connect runs eighth, its executor has been released by then (`minExecutors` 0, [ADR-003](../adr/0003-spark-delta-connect.md)) and the warm-up starts one, which took about 6.8 s in the reference rounds. What remains in the cold time of Spark Connect (about 1.6 times its warm time in the reference rounds) is the cost of a new session and of the first run of each query.
- **Both are stored.** The table keeps cold and warm rows apart; the notebook and the dashboard show them side by side and never average them together.

## Validation of every answer {#validation}

The reference answers are read when the tests and rounds run, from the answer sets stored in the `tpch` extension of DuckDB (`tpch_answers()`), which the engine-lab image bakes with a checksum from `versions.env`. They are never committed: the official answer files carry the TPC end-user licence, which does not allow redistributing them. Where an official answer does not exist for a scale, a row is marked `unvalidated` and its time is not a validated timing; the `agree` command of the harness then compares two engines against each other.

An answer passes when it has the same columns and the same number of rows, text and dates are equal, and every number is within half a unit of the last printed decimal or a relative error of 1e-9, whichever is larger. Rows are compared in result order, except that ties in an `ORDER BY ... LIMIT` may come in any order. The largest relative error is stored with the verdict, so a loose pass is visible. A failing answer is a row with `status = invalid`, never a silent timing.

## Numeric types per engine {#numeric-types}

The money columns of the files are `Decimal(15, 2)`. SQL engines compute on that type and give exact sums. Polars computes money as `Decimal(38, 6)`, exact like the SQL engines. pandas and Daft compute it as `float64`: pandas has no vectorised decimal arithmetic, and Daft's SQL failed on wide-decimal arithmetic in four queries. Both are stored in `money_type` and shown beside every result.

The type changes the speed. A Polars variant with `float64` money was measured at SF1 and `4x4` to see how much: the sum of the per-query medians was 2.97 s for `float64` and 3.05 s for `Decimal(38,6)`, so Polars gains no meaningful advantage from the cheaper type, and the lab uses the exact one. The variant is an experiment, not part of any round.

Two more engine facts are stored. Daft cannot read the Parquet files of the generator with its own reader (they use Arrow's string view type), so its adapter reads each file with pyarrow, converts the strings and hands Daft the Arrow table; its read time is `load_s`, not part of the query times. pandas does the same with its own load. Both hold the tables in memory, which is why they run at SF1 only.

## What a result row holds {#result-fields}

One row of `bench.results` is one repetition of one query of one engine in one round. The numbers an analysis needs are typed columns; nested facts are JSON text.

| Group | Columns |
|---|---|
| Identity | `round_id`, `run_id`, `round_name`, `round_started_at`, `round_complete`, `engine`, `scale`, `scenario`, `scenario_file_sha256`, `query`, `rep`, `rows` |
| What kind of run | `run_kind` (`cold`, `warm` or `first_of_query`), `status` (`ok`, `invalid`, `unvalidated` or `error`), `stage`, `error`, `validation_status`, `validation` |
| Time and CPU | `wall_s`, `cpu_s`, `setup_s`, `load_s`, `engine_wall_s`, `engine_cpu_s` |
| Memory | `peak_rss_mib`, `cgroup_memory_peak_mib`, `cgroup_memory_peak_scope`, `engine_cgroup_peak_start_mib`, `engine_cgroup_peak_end_mib`, `engine_cgroup_peak_rose`, `server_jvm_used_peak_mib`, `server_cgroup_peak_mib` |
| Fairness | `scenario_applied`, `cpus`, `memory_bytes`, `engine_memory_bytes`, `data_access`, `money_type`, `query_variant`, `source`, `server_persistent` |
| Provenance | `engine_versions`, `settings`, `host`, `harness_version`, `queries_sha256`, `package_sha256`, `package_matches_creation`, `data_manifest_sha256`, `data_reference_match`, `rustfs_mem_limit`, `git_commit`, `git_dirty`, `image`, `image_revision`, `round_file_sha256` |
| Raw | `round_context`, `engine_run` |

- **`scenario_applied`** is the result of the checks, not a statement: the runner's checks of Trino and the Spark cluster before the round and after the engine, and the container's own cgroup for the in-process engines. Only rows with `true` are results of the scenario.
- **`data_access`** is `lazy` or `in_memory`; **`money_type`** is the type of money; **`query_variant`** names the SQL variant file (for example `daft/q21.sql`) when the engine ran a dialect variant. The notebook labels the queries of each engine as `common SQL`; `common SQL, except daft/q15.sql, daft/q21.sql, daft/q22.sql`; `DataFrame code (bench/queries/polars_q.py)` (also for `polars_float64`); or `DataFrame code (bench/queries/pandas_q.py)`.
- **Provenance.** `git_commit` (the full SHA), `git_dirty` and `image_revision` describe the repository and image **when the runner container was created**. On the Airflow path that is `just bench-create`, possibly long before the round. The code that ran is identified by `package_sha256`, and `package_matches_creation` flags a row whose code differs from the one at creation. `data_reference_match` says whether the manifest of the data equals the committed reference. `rustfs_mem_limit` is the live memory limit of RustFS, in bytes, when the container was created.
- **`host`** records the CPU model, the logical CPUs, the memory, the kernel, the architecture and whether it is WSL.

### Memory and CPU instruments {#instruments}

| Instrument | What it measures | Caveat |
|---|---|---|
| `peak_rss_mib` | The largest sum of resident set sizes of the client process tree, sampled every 50 ms | A spike between two samples is missed. For Spark Connect and Trino it is the client only |
| `cgroup_memory_peak_mib` | `memory.peak` of the runner container | Cumulative since the container started; it includes page cache. The scope column says what it covered |
| `engine_cgroup_peak_*` | `memory.peak` before and after an engine | The cgroup cannot be reset from inside, so the figure is the engine's own only when `engine_cgroup_peak_rose` is true |
| `server_jvm_used_peak_mib` | Trino's JVM heap plus non-heap, sampled once a second | Sampled, so a short spike can be missed |
| `server_cgroup_peak_mib` | The sum of the Spark workers' cgroup `memory.peak` | Cumulative since the worker started, and it includes the page cache, so a bar at the worker's limit means the cgroup was full, not that Spark needed that much (in the `4x4` reference round the worker's cgroup reached its 2816 MiB limit at 2421 MiB of anonymous memory). The Spark driver is in neither server column, because a client cannot read its cgroup |
| `cpu_s`, `engine_cpu_s` | CPU seconds of the process tree; CPU seconds of the container around the engine | For servers `cpu_s` is the client's |

Memory in Spark's cgroup terms is cumulative across rounds, so compare it only after the worker was restarted. The three kinds of figure (client RSS, container cgroup, server) are different instruments and the notebook and the dashboard chart them separately.

## Failures are results {#failures}

An engine that runs out of memory, hangs or returns a wrong answer is a result of the comparison, not a gap in it.

- A query that exceeds the memory of its container is killed by the kernel (exit code -9). The child process of one query is killed, the runner records an error row for the repetitions it did not report, and the round goes on with the next query. Query children are also the first choice of the kernel's out-of-memory killer, so the runner survives.
- A query child that exceeds the round's `timeout_s` (all its repetitions together) is killed and recorded.
- An engine process that ends abnormally leaves one error row for every query and repetition it did not report, so no row disappears.
- The exit codes of `just bench` and `just bench-load` are listed in [Commands](../configuration/commands.md#bench).

In the first rounds, Daft was killed on one query at the 4 GiB budget in some rounds and not in others: that is how a result at the edge of a limit looks, and it is why the notebook always shows the failures.

## Scales {#scales}

- **SF1 is the scale of v2.** `just bench-data 1` generates it (about 6 million rows in `lineitem`) in roughly 15 seconds on an NVMe disk, with `tpchgen-cli`, and the same generator produces byte-identical files every time (a manifest with the sha256 of every file is the proof).
- **SF10 exists on demand and is not part of v2.** `just bench-data 10` takes about a minute on NVMe and about 4 GB of disk in RustFS, plus the same again in the staging volume. The round `full-sf10` lists seven engines (pandas and Daft stay at SF1). It was not run in v2 and its running time has not been measured; extrapolating the SF1 round gives from under an hour to about two hours per scenario, and an engine may run out of memory at `4x4`, which would be recorded as a result.
- **There is no SF100.**

## Reference rounds {#reference-rounds}

The reference rounds are `full-sf1` at SF1 in both scenarios: 9 engines, 22 queries, 3 repetitions. They were run after the last change to the harness (commit `f83a5a4`), on the development host (WSL2, a 24 GiB VM), on the night of 2026-12-19 to 2026-12-20: the round ids are `20261220T004349Z-full-sf1-4x4` and `20261220T010113Z-full-sf1-4x8` (UTC), for `ROUND_IDS` in the notebook. Both ran right after `just bench-scenario`, which had recreated Spark Connect, the Spark worker and Trino, so both are the first round after a restart: compare their cold times only with rounds that have the same history. They are one host and one run each: use them to see the shape of the comparison, not as a ranking that holds on other hardware. Everything here is derived from TPC-H and is not a TPC-H result.

| | `4x4` | `4x8` |
|---|---|---|
| How it was run | Through the DAG `example_benchmark_trigger`, with Airflow up | With `just bench`, Airflow down |
| Duration | 927 s | 902 s, with the load (861.9 s for the runner alone) |
| Peak of the host | 11339 of 24445 MiB | 14325 of 24445 MiB |
| Error rows | 3: the repetitions of Daft on Q21 | none |

The sum over the 22 queries of the cold time (repetition 1) and the warm time (the median of repetitions 2 and 3) of each engine, in seconds:

| Engine | `4x4` cold / warm | `4x8` cold / warm |
|---|---|---|
| `duckdb` | 3.0 / 1.1 | 3.0 / 1.1 |
| `daft` | 2.2 / 1.3 (21 queries; Q21 was killed) | 3.2 / 2.4 |
| `polars` | 3.8 / 3.0 | 3.7 / 2.9 |
| `datafusion` | 4.8 / 4.4 | 4.5 / 4.3 |
| `sail` | 5.2 / 4.6 | 4.6 / 4.5 |
| `pandas` | 8.3 / 5.8 | 7.8 / 5.8 |
| `trino` | 29.1 / 21.6 | 30.6 / 22.6 |
| `spark_local` | 87.0 / 32.1 | 85.8 / 30.9 |
| `spark_connect` | 55.3 / 33.5 | 50.8 / 30.9 |

- **Daft on Q21 at `4x4`.** The child process ended with exit code -9, which is usually the kernel running out of memory. With 8 GiB it ran all 22 queries. Its `4x4` sums cover 21 queries, so they are not comparable with the others.
- **Warm-ups.** The untimed warm-up statement took 6.771 s on Spark Connect and 0.612 s on Trino at `4x4`, and 6.863 s and 0.54 s at `4x8`. Spark Connect's includes starting an executor (see [Cold and warm runs](#cold-warm)); Trino's is the one that shows a restart.
- **SF1 favours the small engines.** The in-process engines finish the 22 queries in a few seconds; the servers pay planning, shuffles and network ([Limits](#limits)). Do not read these ratios as ratios at scale.
- **No SF10 in v2.** The reference rounds are SF1 only.

## Limits of the comparison {#limits}

- **Derived from TPC-H, not TPC-H.** The deviations from the specification are these. The data is generated by `tpchgen-cli` (an open-source reimplementation of TPC-H's `dbgen`) as Parquet files that every engine reads from RustFS. The SQL engines run one common SQL text that differs only in portable forms (date literals instead of interval arithmetic, `substr`, a CTE instead of Q15's view, and column names in Q13 and Q18); Daft runs rewritten SQL for Q15, Q21 and Q22; pandas and Polars run hand-written DataFrame translations of the 22 queries. The substitution parameters are the fixed ones of the validation run (no QGen). pandas and Daft compute money as `float64`. There are no refresh functions, no throughput test and no price. Read the warning at the top of this page.
- **Small data favours small engines.** At SF1 a Spark job's fixed cost (planning, shuffles, JVM start in local mode) is most of its time. Do not read SF1 ratios as ratios at scale.
- **pandas and Daft only at SF1.** They hold the tables in memory.
- **Cold means a new process** for the engines in the runner, not an empty file cache; for the servers it means a new client session on a warmed-up server ([Cold and warm runs](#cold-warm)).
- **Trino and Spark are servers.** Their budget is the container's, and their memory is read with other instruments than the engines' in the runner.
- **The Spark master and RustFS are outside the budget.** Both are disclosed above; every engine reads through the same RustFS.
- **WSL2 versus bare metal.** On WSL2 the host caches the virtual disk and shares its CPUs with Windows; on bare metal and on a server the disk is the disk. Rows record whether the host is WSL, so rounds from different hosts are not mixed by accident.
- **One host, one run.** The lab was developed on one machine. A different CPU, disk or kernel moves the numbers; compare engines inside one round, and rounds only on one host.
- **`4x4` has not been run on a real 16 GB host**, and `4x8` needs about 24 GB.
- **Not measured: the Spark Connect driver at 1 CPU against an unlimited one.** The driver is inside the budget with 1 CPU; what an unlimited driver would change was not compared.

## Hosts: WSL2, bare-metal Linux and a headless server {#hosts}

The stack and the recipes are the same on every host; what changes is how much memory Docker sees and how you read the results.

### WSL2

The budget of `4x8` and the memory of the stack need a VM of about 24 GB; the plan sizes `4x4` (the core plus `sql`, and `orchestration` only on the DAG path; no `bi`, no `scale`) at a `.wslconfig` of about 13 to 14 GB, a figure that was not tested on a VM that small. Set them in `%UserProfile%\.wslconfig` as described in [Host setup](../getting-started/host-setup.md#memory-and-profiles), run `wsl --shutdown`, and check with `free -h` and `nproc` inside the distro. The Windows file cache makes cold reads faster than the disk ([Cold and warm runs](#cold-warm)).

### Bare-metal Linux

Docker sees the machine's RAM and CPUs; `just bench-scenario 4x8` checks `MemTotal` and `nproc` and refuses a host that is too small (`BENCH_FORCE_SCENARIO=yes` overrides the memory check if you know the host can take it). Close other heavy programs during a round: the lab measures a container, not the machine, but a busy machine adds noise.

### Headless server on the LAN

Run the recipes over SSH on the server. Nothing in the lab is published to the network. To read the results, use the TLS gateway (`just gateway-on`: JupyterLab at `https://<PUBLIC_HOST>:8447/` and Superset at `/superset/` on the gateway port), or an SSH tunnel, as described in [Remote access](../getting-started/remote-access.md); JupyterLab and Superset have their own login and can also be published in plain HTTP with `BIND_ADDRESS` set to the server's LAN address, which is not recommended; or copy the CSV from `$DATA_DIR/bench/results/` on the server. Do not run a round while other people use the server's cores and disk.

## Running a round {#run-a-round}

A round needs the data, the stack and a scenario, in that order. `just bench-scenario` resizes services, and `just up` puts every default back, so apply the scenario last.

### Without Airflow {#without-airflow}

```bash
just up sql
just bench-data 1
just bench-scenario 4x4
just bench full-sf1 4x4
just bench-export
```

`just bench <round> <scenario>` runs the round in the runner of the scenario and then loads the rows into `bench.results`. The first argument is the file `bench/rounds/<round>.yaml` (`full-sf1` is the full SF1 comparison; `smoke` and `smoke-servers` are short rounds for tests) and the second is the scenario. It refuses while another round is running. `just bench-export` writes the table as a CSV to `$DATA_DIR/bench/results/`.

### With Airflow {#with-airflow}

```bash
just up sql orchestration
just bench-scenario 4x4
just bench-create full-sf1 4x4
just dag-run example_benchmark_trigger
```

`just bench-create` creates the runner container of the scenario without starting it, because Airflow never creates containers; the DAG `example_benchmark_trigger` starts it, waits for the round, and then runs the loader. The DAG has no parameters: the round and the scenario are the container's, and the DAG never changes a container. Both paths run the same code and give the same rows apart from times. See [Airflow](../services/airflow.md) for the DAG and its safety limits.

### Where the results go {#results-go}

The runner holds only a read-only key for `s3://bench/tpch/` and writes JSON lines to the `bench-results` volume. The loader (`just bench-load`, or the DAG's task) merges them into the Delta table `bench.results` through Spark Connect; loading twice changes nothing, and a round that was cut off is loaded with `round_complete = false` and completed by the next load. `just bench-reset` deletes the table and the volume, and removes every container of the project that references the volume (Airflow included), after you type `bench-reset` to confirm. [Commands](../configuration/commands.md) lists every argument.

## Reading the results {#read-results}

### Notebook `05_engine_lab` {#notebook}

`notebooks/examples/05_engine_lab.ipynb` reads `bench.results` through Spark Connect. By default it uses the latest complete reference round (`full-sf1` or `full-sf10`) for every scenario and scale that has an `ok` row in a confirmed scenario, and always includes failed rows, so an engine that was killed never disappears. A run that is `ok` but whose scenario was not confirmed is listed, not charted. Rounds of other names, rounds that did not finish and earlier rounds of the same scenario and scale are left out of the charts and listed in its last section; nothing is deleted. A grey cell in the grid of warm times means "no validated warm time in a confirmed scenario". It charts the warm time by query and engine, the ratio to the fastest engine on each query, the total warm time by engine, CPU time, memory (engines in the runner and servers apart), and cold against warm, with a table after each chart and a table of failed or invalid runs. Set `ROUND_IDS` in the parameter cell to read other rounds; `RESULTS_TABLE` and `RESULTS_CSV` (set by the environment variables `ENGINE_LAB_TABLE` and `ENGINE_LAB_CSV`) point it at another table or an exported CSV. With no results it prints how to produce them. See [Example notebooks](../guides/example-notebooks.md).

### Dashboard "Engine lab" {#dashboard}

`superset-init` provisions two datasets over `bench.results` (`bench_runs` and `bench_query_engine`) and the dashboard "Engine lab" (`engine-lab`) with a Scenario filter, using the same selection rule as the notebook, with scale factor 1 only. The Scenario filter is required and starts on the first scenario by name. It is rebuilt on every `just up bi`, so edit a copy if you want to keep changes. Before any round the charts say that the table does not exist; as soon as the loader creates the table they work, with no second `just up bi`. See [Superset](../services/superset.md).

## Related pages {#related}

- [ADR-009: engine benchmark](../adr/0009-engine-benchmark.md): the decisions behind these rules.
- [Add an engine](add-an-engine.md): the engine interface, a round file and the tests; also how to benchmark your own data.
- [Compatibility](../reference/compatibility.md): the security conditions of the runner and the pinned versions.
- The TPC fair-use policy: [Fair Use of TPC Benchmarks](https://www.tpc.org/TPC_Documents_Current_Versions/pdf/Fair_Use_Quick_Reference_v1.0.0.pdf).
