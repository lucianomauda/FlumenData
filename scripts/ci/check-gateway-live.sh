#!/usr/bin/env bash
# The gateway MODE of the running stack (task 5.1, ADR-008, G3): Superset and Airflow publish NO port at all, and Caddy
# publishes exactly its five TLS ports on GATEWAY_BIND_ADDRESS. A test inside the Docker network cannot see the host's port
# bindings, so this is checked from the host: the container's port bindings (docker inspect, only HostConfig.PortBindings),
# `docker compose port`, and a TCP connect to the ports Superset and Airflow publish when the mode is off.
# Part of `just test` when caddy is running. Prints no secret.
#
# Usage: scripts/ci/check-gateway-live.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"
# shellcheck source=scripts/env-setting.sh
. scripts/env-setting.sh

failed=0
fail() { echo "check-gateway-live: $*" >&2; failed=1; }
cid() { docker compose --profile '*' ps -q "$1" | head -n 1; }
setting_or() { local v; v="$(setting "$1")"; printf '%s' "${v:-$2}"; }

caddy="$(cid caddy)"
[ -n "$caddy" ] || { echo "check-gateway-live: caddy is not running" >&2; exit 1; }
gateway_mode || fail "caddy is running but the gateway mode (COMPOSE_FILE with compose/gateway-mode.yaml) is not on"

# A `--profile` flag REPLACES COMPOSE_PROFILES, so recipes such as `just dag-run`, `just airflow-password` and
# `just superset-password` resolve the project without the gateway profile: it must stay valid (superset and airflow
# depend on caddy with `required: false`) and must still find the running containers.
for prof in bi orchestration; do
  docker compose --profile "$prof" config -q >/dev/null 2>&1 || fail "the project does not resolve with only --profile $prof in the gateway mode (depends_on caddy must be required: false)"
done
for svc in superset airflow; do
  prof=bi; [ "$svc" != airflow ] || prof=orchestration
  id="$(cid "$svc")"
  if [ -n "$id" ] && [ "$(docker compose --profile "$prof" ps -q "$svc" 2>/dev/null | head -n 1)" != "$id" ]; then
    fail "docker compose --profile $prof does not find the running $svc"
  fi
done
for svc in superset airflow; do
  id="$(cid "$svc")"
  [ -n "$id" ] || continue
  bindings="$(docker inspect -f '{{json .HostConfig.PortBindings}}' "$id")"
  case "$bindings" in
    '{}' | 'null') ;;
    *) fail "$svc publishes a port in the gateway mode: $bindings" ;;
  esac
  # `docker compose port` prints ":0" for a port that is not published.
  reported="$(docker compose --profile '*' port "$svc" "$([ "$svc" = superset ] && echo 8088 || echo 8080)" 2>/dev/null || true)"
  case "$reported" in
    '' | ':0') ;;
    *) fail "docker compose port reports a published port for $svc: $reported" ;;
  esac
done
# The ports of Superset and Airflow (the values the mode off would publish) answer nothing on this host.
for port in "$(setting_or SUPERSET_PORT 8088)" "$(setting_or AIRFLOW_PORT 8085)"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then fail "something listens on 127.0.0.1:$port (Superset/Airflow must not be published)"; fi
done

# Caddy: its five ports, on GATEWAY_BIND_ADDRESS, nothing else.
want="$(setting_or GATEWAY_BIND_ADDRESS 127.0.0.1)"
published="$(docker inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{.HostIp}}:{{$p}} {{end}}{{end}}' "$caddy")"
count=0
for entry in $published; do
  count=$((count + 1))
  case "$entry" in
    "$want:8443/tcp" | "$want:8444/tcp" | "$want:8445/tcp" | "$want:8446/tcp" | "$want:8447/tcp") ;;
    *) fail "caddy publishes $entry (expected the container ports 8443-8447 on $want only)" ;;
  esac
done
[ "$count" -eq 5 ] || fail "caddy publishes $count ports (expected 5: $published)"

if [ "$failed" -ne 0 ]; then exit 1; fi
echo "check-gateway-live: ok (superset and airflow publish nothing; caddy publishes 8443-8447 on $want only)"
