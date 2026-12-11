#!/usr/bin/env bash
# STOP-GAP: remove this script in task 1.6.
#
# Waits until the services selected by the given compose flags are ready:
# long-running services "running" and, when they define a healthcheck,
# "healthy"; one-shot services "exited" with code 0. Fails fast on a non-zero
# exit, an unhealthy service or a timeout.
#
# Why it exists: `docker compose up --wait` does honour
# `service_completed_successfully` for a one-shot that another service depends
# on. Today storage-init and postgres-init have no dependents yet (the Hive
# Metastore and Spark services arrive in task 1.6), so `up --wait` reports their
# normal exit as an error. Once the dependents exist, `just up` goes back to
# `docker compose up -d --wait` and this script is deleted.
#
# Usage: scripts/wait-stack.sh [compose flags, e.g. --profile sql ...]
#   Only the services of the selected profiles are watched (the same flags are
#   given to `docker compose config --services`). WAIT_TIMEOUT (seconds,
#   default 300) bounds the wait.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
timeout="${WAIT_TIMEOUT:-300}"
deadline=$((SECONDS + timeout))

mapfile -t wanted < <(docker compose "$@" config --services)
[ "${#wanted[@]}" -gt 0 ] || { echo "No services selected." >&2; exit 1; }

while :; do
  declare -A state=() health=() code=()
  while IFS='|' read -r service st hl ec; do
    [ -n "$service" ] || continue
    state[$service]="$st"; health[$service]="$hl"; code[$service]="$ec"
  done < <(docker compose --profile '*' ps -a --format '{{.Service}}|{{.State}}|{{.Health}}|{{.ExitCode}}')

  pending=()
  failed=()
  for service in "${wanted[@]}"; do
    st="${state[$service]:-missing}"
    case "$st" in
      running)
        case "${health[$service]:-}" in
          ""|healthy) ;;
          unhealthy) failed+=("$service (unhealthy)") ;;
          *) pending+=("$service (${health[$service]})") ;;
        esac ;;
      exited)
        [ "${code[$service]:-}" = "0" ] || failed+=("$service (exited ${code[$service]:-?})") ;;
      dead) failed+=("$service (dead)") ;;
      *) pending+=("$service ($st)") ;;
    esac
  done
  unset state health code

  if [ "${#failed[@]}" -gt 0 ]; then
    echo "Not ready: ${failed[*]}" >&2
    exit 1
  fi
  if [ "${#pending[@]}" -eq 0 ]; then
    echo "All selected services are ready."
    exit 0
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "Timed out after ${timeout}s waiting for: ${pending[*]}" >&2
    exit 1
  fi
  sleep 2
done
