#!/usr/bin/env bash
# After a test run with the `orchestration` profile: the logs of the Airflow containers (the service and
# its init one-shot) and the TASK logs (/opt/airflow/logs of the service: the output of the DAGs, which holds
# what the benchmark runner prints) must not contain a credential of .env: the admin password, the database
# password, the Fernet key, the API secret key or the JWT secret. A pytest module cannot read a container log
# (the tests container has no Docker socket), so this check runs from `just test`, like check-hms-log.sh.
#
# The values are read from .env into shell variables, compared with `grep -F -q -f <(...)` (a pipe, not an
# argument) and NEVER printed or put on a command line: a failure names the variable and the log only. The
# container logs are scoped with `--since <StartedAt>`, as in check-hms-log.sh.
#
# Usage: scripts/ci/check-airflow-log.sh   (needs the stack up with the orchestration profile)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"
[ -f .env ] || { echo "check-airflow-log: no .env" >&2; exit 1; }

secrets=(AIRFLOW_ADMIN_PASSWORD AIRFLOW_DB_PASSWORD AIRFLOW_FERNET_KEY AIRFLOW_API_SECRET_KEY AIRFLOW_JWT_SECRET)
failed=0

# scan <what> <text>: every secret of .env against the text.
scan() {
  local name value
  for name in "${secrets[@]}"; do
    value="$(sed -n "s/^${name}=//p" .env | tail -n 1)"
    # A value that is empty or very short would match anything: .env has none (gen-secrets.sh), so refuse.
    if [ "${#value}" -lt 12 ]; then
      echo "check-airflow-log: $name is missing or shorter than 12 characters in .env" >&2
      failed=1
      continue
    fi
    # The secret goes to grep through a pipe (a process substitution), never as an argument: another local user
    # would see an argument in the process list.
    if grep -qF -f <(printf '%s\n' "$value") <<<"$2"; then
      echo "check-airflow-log: $1 contains the value of $name" >&2
      failed=1
    fi
  done
}

for svc in airflow airflow-init; do
  cid="$(docker compose --profile '*' ps -a -q "$svc" | head -n 1)"
  [ -n "$cid" ] || { echo "check-airflow-log: no container for service $svc (is the orchestration profile up?)" >&2; exit 1; }
  started="$(docker inspect -f '{{.State.StartedAt}}' "$cid")"
  log="$(docker logs --since "$started" "$cid" 2>&1)"
  lines="$(printf '%s\n' "$log" | wc -l)"
  # An empty log proves nothing: a service that wrote no line cannot be said to be clean.
  if [ "$lines" -lt 3 ]; then
    echo "check-airflow-log: $svc wrote only $lines line(s) since $started: nothing to check" >&2
    failed=1
    continue
  fi
  before=$failed
  scan "the log of $svc" "$log"
  [ "$failed" -ne "$before" ] || echo "check-airflow-log: $svc ok ($lines log lines since $started, none holds a credential of .env)"
  if [ "$svc" = airflow ]; then
    # The task logs are files of the volume /opt/airflow/logs: read them out through the pipe of `docker exec`.
    nfiles="$(docker exec "$cid" find /opt/airflow/logs -type f | wc -l)" # a failing exec ends the script
    tasklogs="$(docker exec "$cid" find /opt/airflow/logs -type f -exec cat {} + 2>/dev/null)" || true
    tlines="$(printf '%s\n' "$tasklogs" | wc -l)"
    if [ "$nfiles" -eq 0 ]; then
      echo "check-airflow-log: no task log yet (no DAG has run on this stack)"
    elif [ -z "$tasklogs" ]; then
      echo "check-airflow-log: $nfiles file(s) in /opt/airflow/logs, but nothing could be read" >&2
      failed=1
    else
      before=$failed
      scan "the task logs (/opt/airflow/logs)" "$tasklogs"
      [ "$failed" -ne "$before" ] || echo "check-airflow-log: task logs ok ($tlines lines, none holds a credential of .env)"
    fi
  fi
done
exit "$failed"
