# Example notebooks

The repository ships five notebooks in `notebooks/examples/`. In [JupyterLab](../services/jupyterlab.md) they appear in the `examples/` folder, which is **read-only**: copy a notebook into `notebooks/` (right-click in the file browser, or `cp` in a terminal) when you want to change it.

| Notebook | What it shows |
|---|---|
| [`01_quickstart`](#notebook-01) | Spark Connect, a Delta table, the 64 MiB limit and its way around, and polars, DuckDB and `deltalake` reading the same table |
| [`02_parallelism`](#notebook-02) | Tasks, cores and partitions on one worker, and what a second worker changes |
| [`03_delta_time_travel`](#notebook-03) | `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `RESTORE`, `OPTIMIZE` and `VACUUM` through SQL |
| [`04_stress_test`](#notebook-04) | A measured stress test of Spark, parallelism and Delta, with a scale you choose |
| [`05_engine_lab`](#notebook-05) | The results of the engine lab: nine engines on data and queries derived from TPC-H, charted from the Delta table `bench.results` |

All of them reach the cluster through Spark Connect (`SPARK_REMOTE`, `sc://spark-connect:15002`): the notebook is a thin client and the work runs on the executors. `05_engine_lab` only reads a table and creates nothing. Each of the others removes what it creates, with two exceptions. `fd_quickstart`, `fd_timetravel` and `fd_stress` are databases without an explicit `LOCATION` and are dropped by the last cell, and the first notebook also deletes its Parquet file from S3. The two exceptions are the JSON that `04_stress_test` saves (see [Clean-up](#stress-cleanup)) and the database of a run that was interrupted: it stays, with several GB at scale `3`, until the notebook runs again or you drop it. They can be run again at any time.

There are two ways to run them:

- **Interactively**, in JupyterLab (or in VS Code, with the server as an existing Jupyter server): *Run > Run All Cells*.
- **Headless**, from the host, with `just test-notebooks`. It executes the notebooks top to bottom with `jupyter nbconvert --execute` inside the running `jupyterlab` container and discards the executed copies. With no argument it runs every notebook in `notebooks/examples/`; names pick some:

```bash
just up
just test-notebooks
just test-notebooks 01_quickstart.ipynb 03_delta_time_travel.ipynb
```

`04_stress_test` is the exception: headless it runs only as a smoke test, at scale `0.02`, in the database `fd_stress_check` and with its results in `/tmp`. Set another size with `STRESS_SCALE=0.1 just test-notebooks 04_stress_test.ipynb`; for a real measurement, run it in JupyterLab.

`05_engine_lab` needs no results to run headless: with no rounds in `bench.results` it ends cleanly after printing "Nothing to chart".

The recipe is described in [Commands](../configuration/commands.md#test-notebooks).

!!! note "About the outputs below"
    The excerpts come from the project owner's own runs of 01 to 03 on 2026-12-14, with the default profile: **one Spark worker with 2 cores**, on the owner's machine. Counts and results will be the same on yours with the same profile; **timings depend on the host**.

## 01 Quick start {#notebook-01}

What it shows, in order:

1. Connects with `SparkSession.builder.remote(...)` and runs a query.
2. Creates the database `fd_quickstart` (no `LOCATION`) and a Delta table of ten rows, then reads its format, file count and location with `DESCRIBE DETAIL`.
3. Builds a pandas frame of about 70 MB and passes it to `spark.createDataFrame`: the server refuses it above its 64 MiB limit.
4. Takes the way around: writes the frame as Parquet to S3 with polars and the workload key, and lets Spark read it from there.
5. Reads the same Delta table with `deltalake`, polars and DuckDB, straight from S3 and without Spark (DuckDB through an Arrow dataset, so no extension is downloaded).
6. Drops the database and deletes the Parquet file.

**What you will see**

The table is Delta, with two files, under the warehouse of the `lakehouse` bucket, and the count by bucket:

```text
format: delta | files: 2
location: s3a://lakehouse/warehouse/fd_quickstart.db/events
+------+---+
|bucket|  n|
+------+---+
|     0|  3|
|     1|  4|
|     2|  3|
+------+---+
```

The 64 MiB refusal, and the 700000 rows that Spark reads back from S3 once the data goes the other way:

```text
70 MB of text, the server's limit is 64 MiB
Rejected by the server: LOCAL_RELATION_SIZE_LIMIT_EXCEEDED
rows read by Spark from S3: 700000
```

The same table from the three other libraries, none of which uses Spark:

```text
deltalake: version 0 | files 2
polars:
shape: (3, 3)
┌─────┬────────┬─────────┐
│ id  ┆ bucket ┆ label   │
│ --- ┆ ---    ┆ ---     │
│ i64 ┆ i64    ┆ str     │
╞═════╪════════╪═════════╡
│ 1   ┆ 1      ┆ event-1 │
│ 2   ┆ 2      ┆ event-2 │
│ 3   ┆ 0      ┆ event-3 │
└─────┴────────┴─────────┘
duckdb:
   bucket  n
0       0  3
1       1  4
2       2  3
```

The last cell prints `databases left: []`. The limit is explained in [Known limitations](../reference/known-limitations.md#local-data).

## 02 Parallelism {#notebook-02}

A Spark job is cut into tasks, and the cluster runs as many at once as it has cores. Every task here sleeps for 2 seconds and reports the host name of the worker it ran on, so you can see where the work goes and how long it takes.

What it shows, in order:

1. **Warm-up.** With no work the cluster holds no executor (dynamic allocation from zero). Batches of 24 tasks make Spark start them, and the loop stops when the set of workers that took part stops growing.
2. **Default parallelism**: the number of cores of the running executors, read from the partition count of a `spark.range`.
3. **Tasks per worker**: 16 tasks of 2 seconds run in `ceil(16 / cores)` waves, so the job takes about `2 * ceil(16 / cores)` seconds.
4. **Parallelism comes from partitions**: one task takes the same time as `cores` tasks, because the other cores sit idle when there is only one partition.

**What you will see** (one worker, 2 cores)

Only the first batch pays for the executor start-up; 24 tasks of 2 s on 2 cores need 24 s:

```text
warm-up 1: {'spark-worker-1': 24} in 26 s
warm-up 2: {'spark-worker-1': 24} in 24 s
warm-up 3: {'spark-worker-1': 24} in 24 s
workers that took part: ['spark-worker-1']
```

The default parallelism is 2, and 16 tasks take 16 s, as the formula predicts (8 waves of 2 seconds):

```text
default parallelism (cores of the running executors): 2
workers: 1 -> cores per worker: 2
spark-worker-1: 16 tasks
took 16 s (about 16 s expected with 2 cores)
```

One task and two tasks take the same time, because two cores run them side by side:

```text
1 task : {'spark-worker-1': 1} in 2 s
2 tasks: {'spark-worker-1': 2} in 2 s (all at once, same wall time as one task)
```

**With two workers (`just up scale`, or `just scale-on` on a running stack)**

Nothing in the notebook changes; the numbers do. This is what its own code and text lead you to expect, not a measurement:

- The warm-up reports both workers, and the final line lists `spark-worker-1` and `spark-worker-2`. Run it without long pauses: idle executors are released after 60 seconds, and an executor that has to start again adds its start-up time to the next measurement.
- The default parallelism becomes 4 (two executors of 2 cores each), and the cores-per-worker line still says 2.
- The 16 tasks spread over both workers, 8 each, in `ceil(16 / 4)` waves: about `2 * 4 = 8` s, roughly half of the one-worker time. The notebook prints that expectation next to the measured time.
- The last section uses `default_parallelism` tasks, so it runs 4 tasks in the time of one.

A second worker needs about 4.5 GiB more memory (see [Commands](../configuration/commands.md#scale-on-and-scale-off)); the [plan](../roadmap/v2-plan.md) recommends `scale` for hosts with 24 GB or more. Run `just scale-off` afterwards to remove it. What a second worker, or more cores per worker, buys on bigger work is measured in [Cluster size and data growth](cluster-size.md).

## 03 Delta time travel {#notebook-03}

Delta keeps every version of a table in its transaction log. The notebook uses SQL through Spark Connect for everything, because Delta's Python `DeltaTable` API needs Delta Connect, which this stack does not use. It creates `fd_timetravel` and an `accounts` table.

What it shows, in order:

1. **Build a history**: an `INSERT` (version 1) and a `MERGE` (version 2) that updates one account and inserts another.
2. **`DESCRIBE HISTORY`**: one row per version.
3. **`VERSION AS OF`**: read version 1, before the `MERGE`, with SQL and with the DataFrame reader.
4. **A mistake and `RESTORE`**: `DELETE` empties the table (version 3), `RESTORE ... TO VERSION AS OF 2` brings it back (version 4).
5. **`OPTIMIZE`**: five small inserts leave small files, which `OPTIMIZE` compacts into one.
6. **`VACUUM`**: a dry run with the default 7-day retention, and a request for 0 hours, which Delta refuses.

**What you will see**

The history from version 0 to version 4 after the `RESTORE` (a pandas table in the notebook, reproduced here as text):

```text
 version  operation     rows_written
       0  CREATE TABLE  None
       1  WRITE         2
       2  MERGE         2
       3  DELETE        None
       4  RESTORE       None
```

Version 1 as it was before the `MERGE`, with SQL and with the DataFrame reader, and the restore:

```text
version 1 (before the MERGE):
   id  owner  balance
0   1    ana    100.0
1   2  bruno     50.0
the same with the DataFrame reader:
   id  owner  balance
0   1    ana    100.0
1   2  bruno     50.0
rows now: 0
rows after RESTORE: 3
```

`OPTIMIZE` and the `VACUUM` refusal; the table can still be read at version 1 afterwards:

```text
files before OPTIMIZE: 7, after: 1
Refused: DELTA_VACUUM_RETENTION_PERIOD_TOO_SHORT
version 1 is still readable: 2 rows
```

The last cell prints `databases left: []`.

## 04 Stress test {#notebook-04}

`04_stress_test` pushes the cluster as hard as the default setup allows and **measures** every step: CPU-bound work and strong scaling, semi-structured data (`from_json`, `get_json_object`, `VARIANT`), Delta write and read throughput, shuffles, AQE and spill, joins and skew, window functions, Python on the executors, caching, Delta under load, concurrent jobs and cancellation, per-task overhead and task retries. Every test checks its own answer, so a fast wrong answer fails the notebook.

| Section | What it loads |
|---|---|
| 1 | Warm-up and the shape of the cluster |
| 2 | CPU-bound work and strong scaling (1 partition to 8 per core) |
| 3 | `from_json`, `get_json_object`, `VARIANT` |
| 4-5 | Delta write and read throughput, high-cardinality aggregations, exact versus approximate |
| 6-7 | Shuffle partitions and AQE, global sort with spill |
| 8-9 | Broadcast, sort-merge and shuffled hash joins; data skew and AQE's skew join |
| 10 | Window functions, and the window without `partitionBy` |
| 11 | Python on the executors: UDF, Arrow UDF, pandas UDF, `mapInPandas`, `applyInPandas`, UDTF |
| 12 | Caching, with a time limit on each cached step |
| 13 | Delta: `MERGE`, `DELETE` with deletion vectors, small files and `OPTIMIZE`, Z-order and data skipping, time travel, concurrent writers |
| 14-16 | Concurrent jobs and cancellation, per-task overhead, task failures and retries |
| 17 | Summary, saved as JSON and compared with earlier runs |

### Parameters and scale {#stress-parameters}

The first code cell defines the parameters. The environment variables exist for automated runs; in a notebook you edit the cell (in a copy under `notebooks/`, since `examples/` is read-only). The defaults in the table are the interactive ones: `just test-notebooks` sets the database and the results directory itself (see above), and the scale too unless you set `STRESS_SCALE`.

| Parameter | Environment variable | Default | Meaning |
|---|---|---|---|
| `SCALE` | `STRESS_SCALE` | `1` | Multiplies the size of the main datasets: `0.1` is a quick pass, `1` processes 50 million sales, `3` is the extreme run (150 million sales, several GB in RustFS) |
| `DATABASE` | `STRESS_DATABASE` | `fd_stress` | The database it creates and drops |
| `RESULTS_DIR` | `STRESS_RESULTS_DIR` | `~/notebooks/stress-results` | Where section 17 saves the run as JSON |
| `CACHE_LIMIT_S` | `STRESS_CACHE_LIMIT_S` | `600` | Section 12: the most seconds each cached step may take. A step that passes it is cancelled and recorded as infeasible, without a timing, and the notebook goes on |
| `KEEP_TABLES` | none | `False` | `True` keeps the tables after the run, to explore them |
| `RUN_WORKER_LOSS` | none | `False` | Section 16b, a manual experiment that needs two workers |
| `COMPARE_ENGINES` | none | `False` | `True` lets section 17 also compare runs made with other Spark or Delta versions; by default it compares only runs made with the versions of the current one |

**Picking a scale.** Start with `0.1`: it shows how long one pass takes on your machine, and `1` does about ten times the work. Use `1` for a real measurement and `3` only when you want to hold the cluster for a long time. The size of the Delta tables grows with the scale, so check the free space before `3` in two places: under `DATA_DIR` (RustFS) and under Docker's data directory, where the workers' named volumes hold shuffle, spill and cache (`spark.local.dir`).

### Cost {#stress-cost}

It is heavy on purpose. A run at scale `1` or above keeps every core of the cluster busy for a long time, and it spills to disk, so while it runs the cluster is not available for other work: other heavy notebooks at the same time slow it down and change its numbers. The Spark Connect driver is shared by every session, so keep other people off the stack during a run. The notebook sends only small results back (counts and aggregates): almost nothing large goes through the Connect server or into the JupyterLab container (the exception is section 8: up to scale `1` its broadcast join collects `customers`, 2 million rows at scale `1`, in the shared driver), and the container's 1 GiB limit also covers every other open kernel (see [Kernels and memory](../services/jupyterlab.md#kernels)). Run all cells in one go (*Run > Run All Cells*), because idle executors are released after 60 seconds and a pause adds their start-up time to the next test.

To watch it, open the Spark master UI at `http://localhost:8080` (from another machine, through an SSH tunnel), then *Running Applications*, *FlumenData Spark Connect*, *Application Detail UI*: *Stages* shows tasks per executor, shuffle sizes, spill and skew.

Run it with one worker, then `just scale-on` in a terminal on the host and run it again with the same `SCALE`: section 17 compares the saved runs test by test, one column per size (workers, cores and executor memory), for complete runs at the same `SCALE`. The second worker costs about 4.5 GiB, and the plan recommends `scale` for hosts with 24 GB or more.

### Results {#stress-results}

How the notebook behaves with three data sizes on four cluster sizes, with the tables, the method and its limits, is on the page [Cluster size and data growth](cluster-size.md).

### Clean-up {#stress-cleanup}

The last cell drops `fd_stress` (or the database you chose) with all its Delta tables, unless `KEEP_TABLES` is `True`. The JSON of each run stays in `RESULTS_DIR`, under `notebooks/stress-results/` by default, so that later runs can be compared with it. The file is rewritten after every test, so an interrupted run keeps what it measured; only a run that reaches section 17 is marked complete and compared.

### `REORG ... APPLY (PURGE)` {#stress-reorg}

Section 13 deletes one store with deletion vectors and then runs `REORG TABLE ... APPLY (PURGE)`, which rewrites the files that carry vectors. With the Delta version of this stack it runs and is timed like any other step. With Delta 4.4.1 and earlier it failed on a cluster with `INTERNAL_ERROR` "No active or default Spark session found", and the notebook still has code for that case: it records the step in its summary as a known limit, without a timing, and continues. Run `VACUUM` afterwards to delete the old files. The versions and the check are in the [ADR-003 amendment](../adr/0003-spark-delta-connect.md#amendment-2026-12-15) and on the [Apache Spark page](../services/spark.md).

## 05 Engine lab {#notebook-05}

`05_engine_lab` reads the Delta table `bench.results`, which the [engine lab](../benchmark/methodology.md) fills, and charts what the nine engines did on data and queries derived from TPC-H. It reads the table through Spark Connect and draws static charts with matplotlib. It does not start a round: it needs results from `just bench` or from the `example_benchmark_trigger` DAG (see [Commands](../configuration/commands.md#bench)).

| Section | What it shows |
|---|---|
| 0 | How to produce results: the `just` commands of a reference round |
| 1 | Which rounds are charted, the environment of each (host, harness version, image, git state) and the engine versions |
| 2-3 | Warm time by query and engine, and the distance from the fastest engine on each query |
| 4 | Totals: wall time and CPU time, and the two scenarios side by side |
| 5 | Memory: the largest resident set of the engines inside the runner, and the figure kept for each server |
| 6 | Cold against warm, for each engine |
| 7 | Failed, timed-out and invalid runs, and `ok` runs whose scenario limits were not confirmed |
| 8 | What is in the table and not charted |

By default it charts the latest complete round of each scenario and scale, among the rounds `full-sf1` and `full-sf10` that have at least one `ok` run in a confirmed scenario. Failures are always shown, and an `ok` run whose scenario was not confirmed is listed but not charted. The rule and its exclusions are in [Methodology](../benchmark/methodology.md).

### Parameters {#notebook-05-parameters}

The first code cell defines the parameters. Edit it in a copy under `notebooks/`, since `examples/` is read-only.

| Parameter | Environment variable | Default | Meaning |
|---|---|---|---|
| `RESULTS_TABLE` | `ENGINE_LAB_TABLE` | `bench.results` | The table to read |
| `ROUND_IDS` | none | `None` | A list of round ids (`<UTC time>-<round>-<scenario>`, for example `20261218T171440Z-full-sf1-4x4`) to chart instead of the default rule, at most one round per scenario and scale. The table of section 1 lists the rounds there are |
| `REFERENCE_ROUNDS` | none | `("full-sf1", "full-sf10")` | The round names the default rule considers |
| `RESULTS_CSV` | `ENGINE_LAB_CSV` | none | The path of a CSV export to analyse instead of the table |

To work from a CSV, run `just bench-export` on the host. It writes the file to `$DATA_DIR/bench/results/`; copy it into `$DATA_DIR/notebooks/` and set `RESULTS_CSV = "/home/jupyter/notebooks/<file>.csv"` in your copy of the notebook.

The numbers are derived from TPC-H and are not comparable to published TPC-H results: the notebook repeats this in its introduction, with the list of deviations from the specification. The same data is in the [engine-lab dashboard of Superset](../services/superset.md#engine-lab).
