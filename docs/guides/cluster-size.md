# Cluster size and data growth

How much faster does the lakehouse get with more cores or a second worker, and what happens to the time when the data grows? This page answers with [notebook 04](example-notebooks.md#notebook-04), the stress test, run at three data scales on four cluster sizes (Spark 4.3.0 and Delta 4.5.0). Read the conclusions first; the tables follow, and the [method and its limits](#method) close the page.

## What to conclude {#conclusions}

- **More data costs a little less than proportionally.** Twice the data took about 1.7 times as long and three times the data about 2.6 times, on every cluster size ([table](#growth)).
- **One worker with 6 cores is the best value.** Compared with the default (one worker, 2 cores) it ran the tests about 1.8 times as fast, for 3.5 GiB more worker memory (plus 1 GiB for RustFS). A second 2-core worker made them about 1.5 times as fast, for 4.5 GiB more. A second 6-core worker saved only 13 to 16% of the time of one 6-core worker, for 8 GiB more ([table](#sizes)).
- **Work that splits into many tasks gains the most from more cores.** From 2 to 12 cores at scale 3, a Python table function ran about 4 times as fast and a window per customer 2.7 times. Work that is one task, or that mostly waits for storage, gained less: 1.6 for a window without `partitionBy`, 1.4 for `REORG`, 1.3 for a plain full scan, 1.2 for small appends, and nothing for a single shuffle partition ([table](#cores)).
- **Leave the shuffle partitions to AQE** (adaptive query execution, on by default). Overall it was not faster than the default of 200, but it saves you from a bad number. Forcing 1 or 4000 shuffle partitions made the same query 1.8 to 6.6 times as slow as AQE at scale 3, and a second worker did not rescue a bad partition count: with 4000 partitions two 6-core workers were slower than one at every scale ([table](#shuffle)).
- **The cache pays only after several queries.** Filling it costs about one more read of the table, so it needs 3 to 8 queries on the same table to come out ahead. On the smallest cluster it was no gain at scale 1, slower than reading Delta at scale 2, and it did not finish at scale 3, which has a cause and a fix ([table](#cache), [cause](#cache-cause)).

## Which size to configure {#sizes}

The four sizes are named by their total cores. Each worker runs one executor with all of its cores. The speedup is the sum of the test times of the 2-core size divided by that of the size, from the [sums](#sums) without the two deliberately bad shuffle settings; it is shown as the range over the three scales.

| Size | Settings | Worker memory limits | Speedup | Lowest free host memory |
|---|---|---|---|---|
| 2 cores: 1 worker × 2 cores (the default) | none | 4.5 GiB | 1.00 | 14.8 GiB |
| 4 cores: 2 workers × 2 cores | the default settings, plus the `scale` profile | 2 × 4.5 GiB | 1.50 to 1.56 | 11.2 GiB |
| 6 cores: 1 worker × 6 cores | `SPARK_WORKER_CORES=6`, `SPARK_EXECUTOR_MEMORY=6g`, `SPARK_WORKER_MEM_LIMIT=8192m`, `RUSTFS_MEM_LIMIT=2g` | 8 GiB | 1.77 to 1.81 | 11.5 GiB |
| 12 cores: 2 workers × 6 cores | the same four settings, plus the `scale` profile | 2 × 8 GiB | 2.07 to 2.15 | 4.5 GiB |

To apply a size, set the variables in `.env` and run `just up` (it recreates the services whose settings changed). The second worker is the `scale` profile: `just up scale`, or `just scale-on` on a running stack, and `just scale-off` removes it again. The variables and the rule that ties the two memory values together are in [Environment variables](../configuration/environment.md); the runs used `8192m` for a 6 GiB executor, a little above the `7680m` of the sizing table there. Six cores per worker is above the 2 to 4 that page recommends, which is why `RUSTFS_MEM_LIMIT` goes up to 2 GiB for it: [Memory for the storage](../configuration/environment.md#storage-memory) explains why RustFS needs more as cores grow.

"Lowest free host memory" is the least memory the host reported as available during the runs of scales 1 to 3, on a host with 24 GB for Linux. The 12-core size left 4.5 GiB, so it needs a host of this size or larger; the default fits a 16 GB host ([memory budget](../getting-started/host-setup.md#memory-and-profiles)).

## How the time grows with the data {#growth}

The scale sets the number of rows. The number of files follows the rows and not the cores, so every cluster size reads and writes the same files.

| Scale | `sales` rows (millions) | `sales` size (GiB) | `sales` files | `customers` rows (millions) | `sales` files after the `MERGE` |
|---|---|---|---|---|---|
| 1 | 50 | 1.3 | 17 | 2 | 34 |
| 2 | 100 | 2.7 | 34 | 4 | 67 |
| 3 | 150 | 4.0 | 50 | 6 | 100 |

Sum of the 49 tests that finished at every scale and every size, without the two bad shuffle settings:

| Size | Scale 1 (min) | Scale 2 (min) | Scale 3 (min) | Scale 2 ÷ scale 1 | Scale 3 ÷ scale 1 |
|---|---|---|---|---|---|
| 2 cores | 12.2 | 21.1 | 31.5 | 1.73 | 2.58 |
| 4 cores | 8.1 | 13.7 | 20.6 | 1.69 | 2.54 |
| 6 cores | 6.8 | 11.9 | 17.7 | 1.74 | 2.60 |
| 12 cores | 5.9 | 10.0 | 15.0 | 1.70 | 2.54 |

With the two bad settings in the sum the ratios are lower (scale 3 ÷ scale 1 from 2.11 to 2.41), because the 4000-partition test is mostly fixed overhead.

### Sums for each scale {#sums}

The sums add the tests that are identical on all four sizes and finished on all of them at that scale (58, 57 and 55 tests). Seven tests whose number of partitions or tasks follows the cores are left out; including them changes a speedup by about 0.1 at most. "The two bad" are `AQE off, 1 shuffle partition` and `AQE off, 4000 shuffle partitions` (section 6 of the notebook), which are slow on purpose and dominate the total. The whole run is the time from the stack restart to the end of the notebook; the 2-core run of scale 3 includes about 10 minutes of waiting for the [cache step](#cache).

| Scale | Measure | 2 cores | 4 cores | 6 cores | 12 cores |
|---|---|---|---|---|---|
| 1 | Whole run (min) | 23.4 | 17.1 | 13.2 | 13.7 |
| 1 | All tests (min) | 20.4 | 14.7 | 11.3 | 12.0 |
| 1 | The two bad (min) | 7.0 | 5.8 | 3.9 | 5.6 |
| 1 | Without the two bad (min) | 13.4 | 9.0 | 7.5 | 6.5 |
| 1 | Speedup without the two bad | 1.00 | 1.50 | 1.80 | 2.08 |
| 2 | Whole run (min) | 37.1 | 25.6 | 21.2 | 20.6 |
| 2 | All tests (min) | 32.3 | 22.2 | 18.4 | 17.9 |
| 2 | The two bad (min) | 9.0 | 7.3 | 5.5 | 7.1 |
| 2 | Without the two bad (min) | 23.2 | 14.9 | 12.9 | 10.8 |
| 2 | Speedup without the two bad | 1.00 | 1.56 | 1.81 | 2.15 |
| 3 | Whole run (min) | 61.1 | 36.3 | 31.9 | 29.8 |
| 3 | All tests (min) | 44.1 | 30.7 | 26.9 | 25.3 |
| 3 | The two bad (min) | 10.9 | 8.9 | 8.1 | 9.2 |
| 3 | Without the two bad (min) | 33.3 | 21.8 | 18.9 | 16.1 |
| 3 | Speedup without the two bad | 1.00 | 1.53 | 1.77 | 2.07 |

From the "without the two bad" rows, a second worker takes this share off the time: 33%, 36% and 35% with 2-core workers (4 cores against 2), and 13%, 16% and 15% with 6-core workers (12 cores against 6), at scales 1, 2 and 3. Counting the two bad settings the second 6-core worker looks worse (12.0 min against 11.3 at scale 1), but that difference is in the 4000-partition test, which took 250, 272 and 299 s on 12 cores against 154, 172 and 212 s on 6 at scales 1, 2 and 3. It repeats at every scale, so it is not noise; see [Shuffle partitions](#shuffle).

## What gains from more cores {#cores}

Seconds per test at scale 3, and the speedup from 2 to 12 cores at scales 3 and 1. The first rows split into many tasks; the last ones are one task, or wait for storage.

| Test (notebook section) | 2 cores | 4 cores | 6 cores | 12 cores | Speedup, scale 3 | Speedup, scale 1 |
|---|---|---|---|---|---|---|
| Python UDTF (11) | 48.9 | 27.1 | 18.8 | 11.9 | 4.1 | 3.8 |
| `count(DISTINCT customer_id)`, exact (5) | 40.4 | 25.5 | 24.3 | 15.1 | 2.7 | 3.7 |
| Window `row_number`, `lag`, running sum per customer (10) | 154.0 | 93.2 | 73.3 | 57.9 | 2.7 | 2.9 |
| Write `sales` as Delta (4) | 77.8 | 50.2 | 37.4 | 32.6 | 2.4 | 2.8 |
| Global sort with AQE (7) | 115.9 | 70.0 | 70.3 | 46.3 | 2.5 | 2.9 |
| `OPTIMIZE ... ZORDER BY` (13) | 224.3 | 139.2 | 130.3 | 112.6 | 2.0 | 2.3 |
| `MERGE` (13) | 204.3 | 143.2 | 125.7 | 110.9 | 1.8 | 1.8 |
| `sum(price * qty)`, full scan (5) | 9.0 | 7.1 | 7.3 | 6.9 | 1.3 | 1.6 |
| `rank()` over a window without `partitionBy` (10) | 57.8 | 39.3 | 38.4 | 36.2 | 1.6 | 1.3 |
| `DELETE` with deletion vectors (13) | 9.4 | 7.3 | 6.0 | 6.4 | 1.5 | 1.5 |
| `OPTIMIZE` compaction (13) | 8.5 | 6.0 | 4.7 | 5.2 | 1.6 | 1.8 |
| 30 small appends, one commit each (13) | 23.0 | 18.1 | 15.8 | 18.6 | 1.2 | 1.2 |
| `REORG TABLE ... APPLY (PURGE)` (13) | 83.4 | 63.9 | 51.0 | 58.2 | 1.4 | 1.0 |
| SHA-256 of 60 million rows in 1 partition (2) | 13.8 | 12.3 | 13.3 | 13.4 | 1.0 | 0.9 |

The speedup at scale 1 for the SHA-256 row is for 20 million rows, the size that scale uses. The last row is the control: one partition is one task, which uses one core, so the other cores change nothing. `REORG` at scale 1 took 32.4, 33.6, 34.1 and 33.3 s on the four sizes: it is mostly a single step that does not grow with the cores.

## Shuffle partitions {#shuffle}

Section 6 of the notebook runs the same aggregation with AQE off and a fixed number of shuffle partitions, then with AQE on. Seconds, at the three scales:

| Scale | Setting | 2 cores | 4 cores | 6 cores | 12 cores |
|---|---|---|---|---|---|
| 1 | AQE on (starts from 200, coalesces) | 44.2 | 22.7 | 22.3 | 14.0 |
| 1 | AQE off, 200 partitions (the default) | 37.1 | 23.8 | 16.6 | 13.0 |
| 1 | AQE off, as many partitions as cores | 47.0 | 26.5 | 18.8 | 11.0 |
| 1 | AQE off, 1 partition | 88.4 | 75.0 | 78.5 | 84.2 |
| 1 | AQE off, 4000 partitions | 332.1 | 270.6 | 154.2 | 249.9 |
| 2 | AQE on (starts from 200, coalesces) | 79.1 | 45.0 | 42.0 | 26.7 |
| 2 | AQE off, 200 partitions (the default) | 83.7 | 45.0 | 42.0 | 28.9 |
| 2 | AQE off, as many partitions as cores | 93.9 | 62.1 | 44.9 | 43.8 |
| 2 | AQE off, 1 partition | 159.9 | 145.1 | 159.5 | 154.0 |
| 2 | AQE off, 4000 partitions | 382.7 | 290.0 | 172.4 | 271.5 |
| 3 | AQE on (starts from 200, coalesces) | 125.6 | 75.1 | 71.5 | 44.9 |
| 3 | AQE off, 200 partitions (the default) | 112.3 | 69.2 | 66.5 | 45.0 |
| 3 | AQE off, as many partitions as cores | 138.9 | 95.2 | 72.9 | 71.4 |
| 3 | AQE off, 1 partition | 230.5 | 214.9 | 273.9 | 253.3 |
| 3 | AQE off, 4000 partitions | 420.7 | 318.2 | 211.6 | 298.6 |

One partition is one task, so it does not use the cores you add (at scale 3 it was slower on 6 and 12 cores than on 2). Four thousand partitions are thousands of tiny tasks whose scheduling overhead dominates. AQE was between 8% faster and 34% slower than the default of 200, in one run each. Its advantage here is that you do not have to choose a number.

With 4000 partitions, two 6-core workers were slower than one at every scale, in three separate runs. A second worker does not rescue a bad partition count. The cause was not investigated; a likely explanation, not a finding, is that with two workers part of the thousands of small shuffle blocks has to be fetched from the other executor.

## The cache {#cache}

Section 12 runs the same query on `sales` three times: straight from Delta, while filling the cache (`persist(MEMORY_AND_DISK)`), and from the cache. Seconds, and the number of queries after which filling plus reading from the cache beats reading from Delta every time (the fill time divided by the time each query saves):

| Scale | Size | From Delta | Fill the cache | From the cache | Queries to break even |
|---|---|---|---|---|---|
| 1 | 2 cores | 11.1 | 13.5 | 11.0 | more than 100 |
| 1 | 4 cores | 8.0 | 8.3 | 6.8 | 6.8 |
| 1 | 6 cores | 6.3 | 6.3 | 4.9 | 4.6 |
| 1 | 12 cores | 5.1 | 4.9 | 4.3 | 5.8 |
| 2 | 2 cores | 20.4 | 28.3 | 36.7 | never: slower than Delta |
| 2 | 4 cores | 14.0 | 14.5 | 11.7 | 6.3 |
| 2 | 6 cores | 11.3 | 11.2 | 9.4 | 5.9 |
| 2 | 12 cores | 9.7 | 9.2 | 7.9 | 5.0 |
| 3 | 2 cores | 35.0 | not finished | not run | not feasible |
| 3 | 4 cores | 23.3 | 21.9 | 20.1 | 7.0 |
| 3 | 6 cores | 18.0 | 16.6 | 15.8 | 7.5 |
| 3 | 12 cores | 17.6 | 15.2 | 12.9 | 3.2 |

What happened on the 2-core size at scale 3: the step that fills the cache did not end. The executor ran out of Java heap and was replaced, the step started over, and this repeated until the notebook's own time limit (`CACHE_LIMIT_S`, 600 s) cancelled it. The notebook recorded that step and the next one, which reads from the cache, as infeasible, and went on with the other sections. Spark counted 66 failed tasks in that run; the other eleven runs of scales 1 to 3 counted between 2 and 13 (almost all of them on purpose, in the retry test).

### Why it did not finish, and what to do {#cache-cause}

The notebook caches with `persist(StorageLevel.MEMORY_AND_DISK)`. In PySpark and Spark Connect that constant is the **serialized** level; `df.cache()` and `StorageLevel.MEMORY_AND_DISK_DESER` are not, and were not affected. A serialized block is written in chunks of `spark.storage.unrollMemoryThreshold`, 1 MiB by default. The JVM's garbage collector (G1) treats an object larger than half of its heap regions as *humongous* and gives it whole regions. Regions are 1 MiB up to a 2 GiB heap, 2 MiB at 3 to 4 GiB and 4 MiB from 5 GiB, so on a 3 GiB executor each 1 MiB chunk takes 2 MiB of heap while Spark counts 1 MiB. The heap is full when Spark believes it holds about 1.4 GiB of its 1.62 GiB storage limit, so Spark never evicts or spills to disk, the executor dies with `java.lang.OutOfMemoryError: Java heap space` (exit code 3), and the master starts another one.

Nothing standard ends that loop: the tasks that had finished on the dead executor are run again without counting as failures, and every replacement executor registers before the master has counted ten failures in a row. Only the notebook's own time limit did. The same effect explains the slow case at scale 2 on the 2-core size (36.7 s from the cache against 20.4 s from Delta): there the cache fitted, but filled the heap so much that the garbage collector took about half of the time. It also explains why the other sizes worked: with two 2-core workers each executor holds half of the cache, and with 6 GiB executors the regions are 4 MiB.

What to do:

- **Cache with `df.cache()`** (or `StorageLevel.MEMORY_AND_DISK_DESER`) instead of `persist(StorageLevel.MEMORY_AND_DISK)`. What does not fit in memory is written to the local disk of the worker.
- **The platform now has a guard for the rest.** `conf/spark/spark-defaults.conf` sets `spark.storage.unrollMemoryThreshold` to 256 KiB, so a chunk is never humongous, and the caching section of the [Apache Spark page](../services/spark.md#caching) describes the symptom and the setting. It is an executor setting: a Spark Connect session cannot change it.

**What this page measured and what it did not.** The benchmark ran with the old default of 1 MiB, so the failing case above is that default. In a separate single run (not part of the benchmark) on one 3 GiB executor with 2 cores and the 150 million rows of scale 3, the same cache steps with 256 KiB chunks finished: 46.7 s from Delta, 38.2 s to fill the cache and 37.7 s from the cache. With `df.cache()` the same steps took 49.6, 38.4 and 34.5 s. This run used another table with the same rows, and its read from Delta was slower than the one in the table above (46.7 s against 35.0 s), so do not compare the two. One run each, so differences of a few seconds are noise. The benchmark was not repeated: the table above still shows the failure, and every cache row of it was measured with the old default.

## Method and limits {#method}

**What was run.** Notebook 04 ran headless, once for each of 3 scales × 4 sizes, with the stack restarted between runs and the size taken from the environment before `just up`: 2 cores per worker used the default memory pair (3 GiB executor, 4608 MiB worker limit), 6 cores per worker used 6 GiB and 8192 MiB. The executor memory is also the memory the worker offers, so every worker holds exactly one executor. Every run had the same Spark and Delta versions, so section 17 compared all of them. To repeat a size, run the notebook with the same `SCALE`; section 17 prints the comparison with the other sizes you saved.

**What the numbers are.** The sums and ratios on this page are computed from the saved results of the runs, test by test. A "test" is one timed step of the notebook; the warm-up (about 28 s on 2 cores and 14 s on 12) and the test that cancels a query (under 0.3 s) are in the sums; without them the speedups stay the same.

**Limits.**

- **Each size ran once.** Differences of a few percent mean nothing, and a single test can vary by more than that.
- **Scale 0.02 was only a smoke test** to check that every size starts and finishes; its times are not on this page.
- **All containers share one host** with 32 threads and 24 GB of memory for Linux (under WSL2): the workers, RustFS, Spark Connect, the metastore and JupyterLab. A second worker here is another process on the same machine, with the same disk and memory bandwidth and no network between workers, so this is not a comparison with a real multi-machine cluster.
- **The host had CPU to spare.** With 32 threads, the whole stack used up to about 10 CPUs most of the time on the 6-core size and 15 to 18 on the 12-core one. On a host with fewer threads, expect less from these sizes.
- **The 6-core sizes also have twice the executor memory** (6 GiB against 3 GiB). The gain comes from both, and these runs cannot separate them: change the settings of the table together.
- **The runs used the old cache chunk size** (1 MiB, Spark's default), and the benchmark was not repeated with the new one ([cause](#cache-cause)).
- **RustFS had a 2 GiB limit in every run of scales 1 to 3**; the default is 1 GiB (`RUSTFS_MEM_LIMIT`). Its own memory, file cache not counted, peaked at 808 MiB, so the 2 GiB was never the limit; these runs say nothing about how the 1 GiB default behaves at 6 cores (see [Memory for the storage](../configuration/environment.md#storage-memory) for that).
- **Two deliberately bad shuffle settings dominate the totals**: 7.0 of 20.4 minutes at scale 1 on 2 cores. That is why the page gives the sums with and without them.
- **The number of files follows the number of rows**, not the cores, which limits how much the writes can gain from more cores.
- **The data is synthetic and uniform**, apart from the one skew test, and the mix of tests is the notebook's: another workload can behave differently.
