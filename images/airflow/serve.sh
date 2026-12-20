#!/bin/bash
# The `airflow` service (compose/orchestration.yaml): the four Airflow processes of a single-node
# installation in ONE container, the way `airflow standalone` runs them, but with the auth manager
# of the stack (standalone forces the dev-only SimpleAuthManager, runs the database migration itself
# and keeps going when a component dies, none of which suits a service).
#
#   api-server     the UI, the public REST API and the task Execution API (port 8080)
#   scheduler      schedules DAG runs and, with the LocalExecutor, starts the tasks as child processes
#   dag-processor  parses the DAG files
#   triggerer      runs the deferrable operators
#
# Start: if any of them exits, the others are stopped (see "Stop" below) and the container exits non-zero, so
# Docker restarts the whole group (restart: unless-stopped) instead of leaving a half-working service behind.
# A hang (alive but not heartbeating) is caught by healthcheck.py, which compares the heartbeats with the start
# mark written below. The database is migrated by airflow-init, never here. Splitting the four processes
# into separate containers is a documented option (the same image, one command each); it is not the default
# because the four would then each need their own memory limit with their own headroom, instead of sharing
# one limit that the 1.5 GiB budget can cover.
#
# Stop (SIGTERM from `docker stop`, or one process died). It must end inside Compose's stop_grace_period (30 s),
# or Docker kills the container, and with it the tasks, without a word. The order matters: a task reports its
# result to the api-server (http://localhost:8080/execution/, or /airflow/execution/ in gateway mode), so the
# api-server must stay up while the tasks finish. Therefore:
#   1. SCHEDULER_STOP_SECONDS (18): the scheduler gets SIGTERM and the time to let the running tasks end. It does
#      not start new ones. A task that ends within this time is recorded as success.
#   2. The others get SIGTERM and ONE shared limit of STOP_SECONDS (8) together, then SIGKILL. Total at most
#      18 + 8 = 26 s plus a moment, whatever the processes do (tested with all four ignoring SIGTERM).
# A task still running after step 1 is killed with the container. The scheduler resets it
# ("Adopting or resetting orphaned tasks") and runs it again from the beginning as a new try, even with
# retries=0. After a clean stop of the scheduler that happens as soon as the next start has finished (measured in
# task 3.1: running again 22 s after the start). After a KILL of the scheduler (this script's timeout, an OOM kill)
# the old scheduler's job is not marked finished, so the task stays "running" until a periodic check finds the
# heartbeat old: `[scheduler] orphaned_tasks_check_interval` in airflow.cfg (60 s). A task must therefore be
# idempotent (ADR-003): the first try may have written part of its output.
set -eu

logs=/opt/airflow/logs
retention="${AIRFLOW_LOG_RETENTION_DAYS:-14}"
case "$retention" in '' | *[!0-9]*) echo "airflow: AIRFLOW_LOG_RETENTION_DAYS must be a number of days" >&2; exit 1 ;; esac
SCHEDULER_STOP_SECONDS=18
STOP_SECONDS=8

names=()
pids=()
start() {
  local name="$1"
  shift
  "$@" &
  names+=("$name")
  pids+=("$!")
  echo "airflow: started $name (pid $!)"
}

alive() { kill -0 "$1" 2>/dev/null; }

# Wait up to $2 seconds for the process $1 to end.
wait_gone() {
  local i
  for ((i = 0; i < $2 * 10; i++)); do
    alive "$1" || return 0
    sleep 0.1
  done
  return 1
}

stop_all() {
  local scheduler="${pids[1]:-}" i
  # 1. The scheduler first, with a limit: the api-server stays up for the tasks that are finishing.
  if [ -n "$scheduler" ] && alive "$scheduler"; then
    kill -TERM "$scheduler" 2>/dev/null || true
    wait_gone "$scheduler" "$SCHEDULER_STOP_SECONDS" \
      || echo "airflow: the scheduler did not stop in ${SCHEDULER_STOP_SECONDS} s: tasks still running are killed with it" >&2
  fi
  # 2. Everything else gets SIGTERM and ONE shared limit; then KILL for whatever is left. (`kill -0` with several
  #    pids succeeds while at least one of them exists.)
  kill -TERM "${pids[@]}" ${prune_pid:+"$prune_pid"} 2>/dev/null || true
  for ((i = 0; i < STOP_SECONDS * 10; i++)); do
    kill -0 "${pids[@]}" 2>/dev/null || break
    sleep 0.1
  done
  kill -KILL "${pids[@]}" ${prune_pid:+"$prune_pid"} 2>/dev/null || true
  wait 2>/dev/null || true
}

# Task logs live in /opt/airflow/logs (a volume). Nothing in Airflow bounds them, so files older than the
# retention are deleted once at start and then every hour. An empty directory is removed only when it is
# older than 60 minutes: a task that is just starting has made its directory a moment ago.
prune_logs() {
  find "$logs" -type f -mtime "+$retention" -delete 2>/dev/null || true
  find "$logs" -mindepth 1 -type d -empty -mmin +60 -delete 2>/dev/null || true
}
prune_loop() {
  while sleep 3600; do prune_logs; done
}

trap 'echo "airflow: stop requested"; stop_all; exit 0' TERM INT

# The start mark: healthcheck.py ignores heartbeats older than this (after a restart or a recreate the database
# still holds the heartbeats of the previous run, which would make the service look healthy at once).
date +%s.%N > /tmp/airflow-started

prune_logs
# --skip-serve-logs: the scheduler and the triggerer would each start a log server (ports 8793 and 8794, on
# all interfaces of the client network). The api-server reads the task logs from the local volume, and this
# container is the only one that writes them, so the servers are not needed.
# Gateway mode (compose/gateway-mode.yaml): AIRFLOW_PROXY_HEADERS=1 makes the api-server read X-Forwarded-For and
# -Proto, and FORWARDED_ALLOW_IPS (read by uvicorn) limits that to the gateway's one fixed address. Never on
# otherwise: with the port published any client could forge the header.
api_flags=()
case "${AIRFLOW_PROXY_HEADERS:-}" in
  1) [ -n "${FORWARDED_ALLOW_IPS:-}" ] && [ "${FORWARDED_ALLOW_IPS:-}" != "*" ] \
       || { echo "airflow: AIRFLOW_PROXY_HEADERS=1 needs FORWARDED_ALLOW_IPS set to the gateway address (not *)" >&2; exit 1; }
     api_flags=(--proxy-headers) ;;
  '') ;;
  *) echo "airflow: AIRFLOW_PROXY_HEADERS must be 1 or empty" >&2; exit 1 ;;
esac
start api-server airflow api-server "${api_flags[@]}"
start scheduler airflow scheduler --skip-serve-logs
start dag-processor airflow dag-processor
start triggerer airflow triggerer --skip-serve-logs
prune_loop &
prune_pid=$!

# The first of the four to exit decides: report which, stop the rest, fail.
set +e
wait -n "${pids[@]}"
status=$?
set -e
for i in "${!pids[@]}"; do
  if ! alive "${pids[$i]}"; then
    echo "airflow: ${names[$i]} exited (status $status): stopping the other processes" >&2
  fi
done
stop_all
exit "$((status == 0 ? 1 : status))"
