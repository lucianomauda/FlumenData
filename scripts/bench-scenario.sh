#!/usr/bin/env bash
# Applies a benchmark scenario to the running stack (`just bench-scenario <4x4|4x8>`, plan task 4.3, ADR-009).
#
# A scenario is a TOTAL budget of CPUs and memory that every engine of the engine lab gets. The numbers of every
# scenario are in ONE file, bench/scenarios/<name>.env, which the harness reads as well (bench/flumendata_bench/
# scenario.py): the benchmark runner container has the budget as its own limit, and this script gives the budget to the
# engines that run in other containers:
#
#   Spark cluster  the driver (spark-connect: CPUs, memory, heap) and the workers (count, cores, memory, executor heap)
#                  as the file lists them; the master stays as it is (512 MiB, outside the budget, measured and
#                  reported). No container of a scenario can use swap: the memory limit and the memory-plus-swap
#                  limit are the same number.
#   Trino          the whole budget: cpus and mem_limit of the scenario (no swap), a heap of 75% of the container,
#                  query memory per node 50% and headroom 25% of that heap (conf/trino-scenario/, fixed before any
#                  round).
#   RustFS         2 GiB (the staging of nb04 showed that 512 MiB stalls reads); a round that is not a smoke round is
#                  refused by `just bench` and `just bench-create` when RustFS is not at it.
#
# It works by setting variables in the environment of ONE `docker compose up` (never .env, never a new default), so a
# service whose settings changed is recreated, and it labels the services it changes (flumendata.scenario): `just up`
# brings every default back: a labelled service of a profile that is not selected (Trino without `sql`, spark-worker-2
# without `scale`) is removed, and one that is selected is recreated with the defaults. The DAG never changes containers; the runner reads the live
# Spark cluster and Trino and refuses a round whose scenario they do not match.
#
# Needs the core stack and the `sql` profile. 4x8 needs a host with 24 GB of memory or more (MemTotal of about 22 GiB).
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=scripts/bench-env.sh
. scripts/bench-env.sh

scenario="${1:-}"
case "$scenario" in
  4x4 | 4x8) ;;
  *) echo "usage: scripts/bench-scenario.sh <4x4|4x8>" >&2; exit 2 ;;
esac
# shellcheck source=/dev/null
. "bench/scenarios/$scenario.env"

if [ "$scenario" = 4x8 ]; then
  total_kib="$(sed -n 's/^MemTotal:[[:space:]]*\([0-9]*\) kB.*/\1/p' /proc/meminfo)"
  if [ "${total_kib:-0}" -lt 21000000 ] && [ "${BENCH_FORCE_SCENARIO:-}" != yes ]; then
    echo "bench-scenario: 4x8 needs a host with about 24 GB of memory (MemTotal is $((${total_kib:-0} / 1024)) MiB here)." >&2
    echo "Use 4x4, or set BENCH_FORCE_SCENARIO=yes if you know the host can take it." >&2
    exit 1
  fi
fi
# Docker refuses a CPU limit above the number of CPUs of the host, with a terse error: say it here.
host_cpus="$(nproc)"
for needed in "$SCENARIO_CPUS" "$SPARK_WORKER_CORES" "$SPARK_DRIVER_CPUS"; do
  if [ "$host_cpus" -lt "$needed" ]; then
    echo "bench-scenario: scenario $scenario needs $needed CPUs for one container, this host has $host_cpus (nproc)." >&2
    exit 1
  fi
done

# What the scenario changes (names: compose/spark.yaml, compose/sql.yaml, compose/storage.yaml). A limit of memory plus
# swap equal to the memory limit is "no swap".
export BENCH_SCENARIO="$scenario"
export RUSTFS_MEM_LIMIT="$BENCH_RUSTFS_SCENARIO_LIMIT"
export SPARK_CONNECT_MEM_LIMIT="${SPARK_DRIVER_MIB}m"
export SPARK_CONNECT_MEMSWAP_LIMIT="${SPARK_DRIVER_MIB}m"
export SPARK_CONNECT_CPUS="$SPARK_DRIVER_CPUS"
export SPARK_DRIVER_MEMORY="${SPARK_DRIVER_HEAP_MIB}m"
export SPARK_WORKER_MEM_LIMIT="${SPARK_WORKER_MIB}m"
export SPARK_WORKER_MEMSWAP_LIMIT="${SPARK_WORKER_MIB}m"
export SPARK_EXECUTOR_MEMORY="${SPARK_EXECUTOR_HEAP_MIB}m"
export SPARK_WORKER_CORES
export SPARK_WORKER_CPUS="$SPARK_WORKER_CORES"  # the worker container has as many CPUs as the executor has cores
export TRINO_MEM_LIMIT="${SCENARIO_MEMORY_GIB}g"
export TRINO_MEMSWAP_LIMIT="${SCENARIO_MEMORY_GIB}g"
export TRINO_CPUS="$SCENARIO_CPUS"
export TRINO_JVM_CONFIG=./conf/trino-scenario/jvm.config
export TRINO_CONFIG_PROPERTIES=./conf/trino-scenario/config.properties

scripts/check-pins.sh
echo "bench-scenario $scenario: Spark driver ${SPARK_DRIVER_MIB}m / ${SPARK_DRIVER_CPUS} CPU(s) + ${SPARK_WORKERS} worker(s) of ${SPARK_WORKER_MIB}m (${SPARK_WORKER_CORES} cores each), Trino ${TRINO_MEM_LIMIT} / ${SCENARIO_CPUS} CPUs, RustFS ${RUSTFS_MEM_LIMIT}; no swap"

services=(rustfs spark-master spark-worker-1)
flags=(--profile sql)
if [ "$SPARK_WORKERS" -gt 1 ]; then
  flags+=(--profile scale)
  services+=(spark-worker-2)
else
  # A scenario of one worker must not have the second one running (it would add cores and memory).
  docker compose --profile scale rm -sf spark-worker-2 >/dev/null 2>&1 || true
fi
services+=(spark-connect trino)

docker compose "${flags[@]}" up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" "${services[@]}"
echo "bench-scenario $scenario applied. A runner of this scenario: 'just bench <round> $scenario' or 'just bench-create <round> $scenario'."
echo "'just up' puts every default back."
