#!/usr/bin/env bash
# Collect diagnostics of the compose stack into a directory (uploaded as an artifact
# when a CI job fails): container states, per-service logs and the effective
# configuration WITHOUT secrets (`docker compose config -q` only validates).
#
# Usage: scripts/ci/collect-logs.sh [output directory]   (default: ci-logs)
set -uo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
set +e # lib.sh enables errexit; keep collecting whatever is still reachable
cd "$REPO_ROOT"

out="${1:-ci-logs}"
mkdir -p "$out"
docker compose --profile '*' ps -a >"$out/ps.txt" 2>&1
docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}' >"$out/docker-ps.txt" 2>&1
docker stats --no-stream >"$out/stats.txt" 2>&1
free -m >"$out/memory.txt" 2>&1
df -h >"$out/disk.txt" 2>&1
for svc in $(docker compose --profile '*' ps -a --services 2>/dev/null); do
  docker compose --profile '*' logs --no-color --timestamps "$svc" >"$out/$svc.log" 2>&1
done
# Inspect without printing environment variables (they hold the generated secrets).
mapfile -t ids < <(docker compose --profile '*' ps -a -q 2>/dev/null)
if [ "${#ids[@]}" -gt 0 ]; then
  docker inspect --format '{{.Name}} {{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}' \
    "${ids[@]}" >"$out/states.txt" 2>&1
fi
# Airflow (profile orchestration): the logs of the tasks, the DAG processor and the scheduler's runs live in
# the airflow-logs volume (/opt/airflow/logs), not in the container log, and are what explains a failed DAG
# run. `docker cp` works on a stopped container too; the volume is pruned to 14 days by serve.sh, so the copy
# is small. Redacted below with everything else.
airflow_id="$(docker compose --profile '*' ps -a -q airflow 2>/dev/null | head -n 1)"
if [ -n "$airflow_id" ]; then
  mkdir -p "$out/airflow-task-logs"
  docker cp "$airflow_id:/opt/airflow/logs/." "$out/airflow-task-logs/" >"$out/airflow-task-logs.txt" 2>&1
fi
# Artifacts are not masked by GitHub: remove every generated secret from what was collected.
# Fail closed: if redaction fails, nothing is left to upload.
if [ -f .env ]; then
  "$REPO_ROOT/scripts/ci/mask-secrets.sh" redact "$out" || {
    rm -rf "$out"
    echo "collect-logs: redaction failed, logs removed" >&2
    exit 1
  }
fi
echo "collect-logs: written to $out"
