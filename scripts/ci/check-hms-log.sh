#!/usr/bin/env bash
# After a full test run: the Hive Metastore log must have no ClassNotFoundException or
# NoClassDefFoundError. The jar pruning of the Hive image (task 1.4) removed what the
# metastore does not need; a class that something still asks for shows up here, and only
# when the code path runs, which is what the smoke tests do.
#
# The log is scoped with `--since <StartedAt of the container>`: `docker logs` of a container
# that was restarted also holds the output of its earlier starts, and a failure of an earlier
# start (fixed since) must not count. Other services can be named, e.g.
#   scripts/ci/check-hms-log.sh hive-metastore spark-connect
#
# Usage: scripts/ci/check-hms-log.sh [compose service...]   (default: hive-metastore)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

services=("$@")
[ "${#services[@]}" -gt 0 ] || services=(hive-metastore)
pattern='ClassNotFoundException|NoClassDefFoundError'
failed=0

for svc in "${services[@]}"; do
  cid="$(docker compose --profile '*' ps -a -q "$svc" | head -n 1)"
  [ -n "$cid" ] || { echo "check-hms-log: no container for service $svc (is the stack up?)" >&2; exit 1; }
  started="$(docker inspect -f '{{.State.StartedAt}}' "$cid")"
  log="$(docker logs --since "$started" "$cid" 2>&1)"
  lines="$(printf '%s\n' "$log" | wc -l)"
  # An empty log proves nothing: a service that wrote no line cannot be said to be clean.
  if [ "$lines" -lt 5 ]; then
    echo "check-hms-log: $svc wrote only $lines line(s) since $started: nothing to check" >&2
    failed=1
    continue
  fi
  if hits="$(printf '%s\n' "$log" | grep -E "$pattern" || true)" && [ -n "$hits" ]; then
    echo "check-hms-log: $svc: $(printf '%s\n' "$hits" | wc -l) line(s) with $pattern since $started:" >&2
    printf '%s\n' "$hits" | head -n 20 | cut -c1-300 >&2
    failed=1
  else
    echo "check-hms-log: $svc ok ($lines log lines since $started, no ClassNotFoundException or NoClassDefFoundError)"
  fi
done
exit "$failed"
