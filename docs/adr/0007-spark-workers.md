# ADR-007: Two Spark workers, the second one off by default

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-11 (figures re-measured on 2026-12-13, task 1.7) |
| Tasks | 1.6 (cluster), 1.7 (measurements) |

## Context

The stack has to show Spark parallelism, which needs at least two workers, and also has to fit a 16 GB host (principle P6: every service has a memory limit and the default profile set fits 16 GB). The dev host is a WSL2 VM that had 16 GB when the plan was written and now has about 24 GB. Many users will have 16 GB. Two always-on workers of 4 GB do not leave room for the rest of the core on such a host.

## Decision

1. **Two workers, 4 GB class each, with `spark-worker-2` behind the `scale` profile.** The default core has one worker. `just scale-on` and `just scale-off` turn the second one on and off; `just up scale` starts it with the rest. Both workers use the same service definition.
2. **One executor per worker, sized by one pair of variables.** A worker offers exactly `SPARK_EXECUTOR_MEMORY` to executors, so it always hosts one executor, and runs inside the container limit `SPARK_WORKER_MEM_LIMIT`. `SPARK_WORKER_MEMORY` no longer exists. `SPARK_WORKER_CORES` sets the cores (default 2).
3. **The sizing rule.** `SPARK_WORKER_MEM_LIMIT` is about `SPARK_EXECUTOR_MEMORY` plus 1.5 GB. The extra covers the worker daemon JVM (heap 256 MB plus bounded off-heap), the executor's capped off-heap memory and the Python workers; standalone mode does not account `memoryOverhead`. The pairs in `.env.example`:

    | `SPARK_EXECUTOR_MEMORY` | `SPARK_WORKER_MEM_LIMIT` | |
    |---|---|---|
    | `2g` | `3584m` | small host |
    | `3g` | `4608m` | default |
    | `6g` | `7680m` | large host |

4. **Every other JVM is bounded the same way**: heap plus capped metaspace, code cache and direct memory fit inside the container limit by construction, and `MALLOC_ARENA_MAX=2` is set on every JVM role (see below).
5. **The budget is measured, not guessed.** `scripts/ci/measure-memory.sh` samples `docker stats`, restarts and OOM kills during `just test`, and flags any service at 90% or more of its limit. The figures in the [plan, section 4.1](../roadmap/v2-plan.md) come from it.

### What the measurements showed

- The phase 1 core's limits add up to about 10.5 GiB (11.5 GiB with JupyterLab from task 2.1, and 12 GiB since the RustFS limit went from 512 MiB to 1 GiB on 2026-12-15). Measured use is about 2.2 to 2.5 GiB idle and about 7.1 GiB of per-service peaks during `just test`.
- A worker peaks at about 54 to 70% of its limit under the tests; with `scale`, the two workers share the tasks. Update of 2026-12-16: the spill test added to the `large` module on 2026-12-15 takes the worker to its limit; process memory reaches 89% of it (swap included), and most of the rest is page cache (plan, section 4.1).
- `spark-connect` was the tightest in the task 1.7 runs (about 77 to 81% of its 2.75 GiB limit); on 2026-12-16 the worker (above) and the History Server (91%) came closer to theirs. Its anonymous memory grew from one test run to the next because glibc creates eight malloc arenas per CPU core; `MALLOC_ARENA_MAX=2` on every JVM role (one shared `jvm` template) keeps it flat. The limit was raised only to match the measured peak.
- The master and the worker daemons run with capped metaspace, code cache and direct memory, `ExitOnOutOfMemoryError` and `-XX:ActiveProcessorCount=2`, so their footprint no longer grows with the host's CPU count.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Two workers always on | Does not fit the core plus Jupyter, Trino or Airflow on a 16 GB host |
| One worker only | The stack could not show distributed execution |
| A separate `SPARK_WORKER_MEMORY` next to the executor memory | Two variables that must agree can disagree; offering exactly one executor's memory inside the container limit removes the second one |
| Raising every limit to be safe | Limits are caps and their sum has to fit the host; the measured figures show where headroom is needed |

## Consequences

Positive:

- The default fits a 16 GB host, and `scale` shows parallelism when memory exists (about 10.5 GiB used by the whole machine during `just test` on the 24 GB dev VM, including the VM's own 1.7 to 1.8 GiB).
- A user can resize the cluster by editing two variables in `.env`.
- The 90% flag in `measure-memory.sh` makes a tight service visible before it is killed.

Negative:

- With one worker there is no parallelism across workers; shuffles use one executor's cores.
- Dynamic allocation starts from zero executors, so the first query after idle waits for one to start.
- The sizing rule is empirical. A different Spark or workload may need a different margin, and the figures were measured on one host (WSL2, 24 GiB, 32 CPUs).
- `just test` adds a 2 GB container. On a 16 GB host, stop the optional profiles before running the full suite; `just test -m "not large"` fits with `sql` or `bi` up.
- On a 16 GB host only the core plus one of `orchestration` or `sql` fits comfortably; `sql` and `bi` together leave no headroom. Update of 2026-12-16: core + `bi` (Trino and Superset) passes the CI smoke tests (without the `large` module) on a 16 GB runner with the default limits, so it fits, without `orchestration` or `scale` next to it.

## Implementation

- `compose/spark.yaml`: `spark-worker-1`, `spark-worker-2` (`profiles: [scale]`), `mem_limit: ${SPARK_WORKER_MEM_LIMIT:-4608m}`, the daemon bounds (`x-spark-daemon`).
- `compose/_common.yaml`: the `jvm` template with `MALLOC_ARENA_MAX`.
- `.env.example`: `SPARK_EXECUTOR_MEMORY`, `SPARK_WORKER_MEM_LIMIT`, `SPARK_WORKER_CORES`; `scripts/ci/size-for-ci.sh` shrinks the executors for a hosted runner.
- `justfile`: `scale-on`, `scale-off`.
- `scripts/ci/measure-memory.sh`: the measurement tool. Host classes and the memory table are in [Host setup](../getting-started/host-setup.md).

## References

- Spark standalone mode: <https://spark.apache.org/docs/latest/spark-standalone.html>
- Spark dynamic resource allocation: <https://spark.apache.org/docs/latest/job-scheduling.html#dynamic-resource-allocation>
- glibc malloc tunables (`MALLOC_ARENA_MAX`): <https://www.gnu.org/software/libc/manual/html_node/Memory-Allocation-Tunables.html>
- [Plan, section 4.1, memory budget and measured use](../roadmap/v2-plan.md)
