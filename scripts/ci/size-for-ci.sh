#!/usr/bin/env bash
# Optional CI overrides of .env settings (never versions.env, never the compose files).
#
# By default NOTHING is overridden: the core profile fits a 16 GB hosted runner (4 vCPU)
# with its normal limits. That runner size is the one of PUBLIC repositories; a private
# repository gets 2 vCPU and 7 GB on the standard runner and needs a larger runner or
# CI_ENV_OVERRIDES (the core and core + bi entries passed on the public runner with no
# override, 2026-12-16). Core container limits (compose, task 1.6): postgres 512m +
# rustfs 1g (RUSTFS_MEM_LIMIT) + hive-metastore 1g + spark-master 512m + spark-worker-1 4.5g
# (SPARK_WORKER_MEM_LIMIT, about SPARK_EXECUTOR_MEMORY + 1.5g) + spark-connect 2.75g +
# spark-history 768m + jupyterlab 1g = 12288 MiB (12 GiB), which leaves room for the runner
# OS and Docker. The smoke-test container adds 2 GiB while `just test` runs; the `bi` profile
# (Trino 3 GiB + Superset 1 GiB, and its init one-shot, 0.75 GiB, only while it starts) is the
# second entry of the CI `stack` job: 18 GiB of limits, about 8.8 GiB of measured use for
# core + sql under the full `just test` before JupyterLab joined the core (sum of the
# per-service peaks, 9006 MiB; the whole VM used at most about 9.9 GiB) plus Superset's half
# GiB, and no override. The `orchestration` profile (Airflow 1.5 GiB, and its init one-shot, 0.75
# GiB, only while it starts) is the third entry: 12 + 1.5 + 2 = 15.5 GiB of limits with the tests
# container, about 1 GiB of measured use for Airflow (task 3.1), and no override either.
# SPARK_EXECUTOR_MEMORY drives both the memory the worker offers and the executor heap;
# SPARK_WORKER_MEMORY no longer exists.
#
# The `scale` profile (a second 4.5 GiB worker) does not fit a hosted runner at full size
# (12 + 4.5 + 2 = 18.5 GiB of limits on a 16 GB machine), so the CI runs it only on the
# weekly schedule and on manual runs, with the executors shrunk:
#   CI_ENV_OVERRIDES="SPARK_EXECUTOR_MEMORY=2g SPARK_WORKER_MEM_LIMIT=3584m"
# (core + scale = 14.5 GiB of limits, 16.5 GiB with the tests container). See the `stack`
# job of .github/workflows/ci.yml.
#
# To size a smaller runner, set CI_ENV_OVERRIDES to space-separated KEY=VALUE pairs as above.
# Only keys already present in .env are changed, so a typo or a retired setting fails instead
# of being ignored.
#
# Usage: scripts/ci/size-for-ci.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"
[ -f .env ] || { echo "size-for-ci: .env not found (run 'just init' first)" >&2; exit 1; }

# shellcheck disable=SC2206  # word splitting of the list is intended
overrides=(${CI_ENV_OVERRIDES:-})
if [ "${#overrides[@]}" -eq 0 ]; then
  echo "size-for-ci: no overrides; the core stack fits a 16 GB runner with its default limits"
  exit 0
fi
for kv in "${overrides[@]}"; do
  key="${kv%%=*}"; value="${kv#*=}"
  grep -q "^${key}=" .env || { echo "size-for-ci: $key is not set in .env" >&2; exit 1; }
  sed -i "s|^${key}=.*|${key}=${value}|" .env
  echo "size-for-ci: $key=$value"
done
