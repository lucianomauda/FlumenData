#!/usr/bin/env bash
# The gateway MODE (task 5.1, ADR-008) as `just gateway-on`, `gateway-off` and `gateway-ca` use it.
#
#   scripts/gateway-mode.sh on <marker>   write `gateway` into COMPOSE_PROFILES and COMPOSE_FILE=compose.yaml:
#                                         compose/gateway-mode.yaml into .env (atomic, mode 600, through gen-secrets.sh)
#   scripts/gateway-mode.sh off           remove both, and REMOVE the caddy container (so "off" means no listener on the LAN)
#   scripts/gateway-mode.sh ca            export the PUBLIC root certificate of the gateway's CA and print its fingerprint
#
# <marker> is the file `just init` leaves in DATA_DIR (the justfile's `marker`). Nothing is started: run `just up` next.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f .env ] || { echo "No .env yet: run 'just init' first." >&2; exit 1; }
# shellcheck source=scripts/env-setting.sh
. scripts/env-setting.sh

data_dir() { local d; d="$(setting DATA_DIR)"; printf '%s' "${d:-./data}"; }

cmd_on() {
  local marker="${1:?usage: gateway-mode.sh on <marker>}" d cur new="" have=0 p
  d="$(data_dir)"
  [ -f "$d/$marker" ] || { echo "No data directory yet: run 'just init' first." >&2; exit 1; }
  [ -n "$(setting GATEWAY_PASSWORD)" ] && [ -n "$(setting SPARK_CONNECT_GATEWAY_TOKEN)" ] \
    || { echo "The gateway secrets are missing from .env: run 'just init' first." >&2; exit 1; }
  mkdir -p "$d/gateway"; chmod 700 "$d/gateway"
  IFS=, read -r -a cur <<<"$(setting COMPOSE_PROFILES)"
  for p in ${cur[@]+"${cur[@]}"}; do
    [ -n "$p" ] || continue
    [ "$p" != gateway ] || have=1
    new="${new:+$new,}$p"
  done
  [ "$have" -eq 1 ] || new="${new:+$new,}gateway"
  printf '%s\n' "$new" | scripts/gen-secrets.sh --set COMPOSE_PROFILES
  printf '%s\n' "compose.yaml:compose/gateway-mode.yaml" | scripts/gen-secrets.sh --set COMPOSE_FILE
  scripts/check-pins.sh
  echo "Gateway mode is on. Next: 'just up' (add your profiles: just up bi), then 'just gateway-ca' for the certificate to trust."
}

cmd_off() {
  local cur new="" p
  IFS=, read -r -a cur <<<"$(setting COMPOSE_PROFILES)"
  for p in ${cur[@]+"${cur[@]}"}; do
    [ -n "$p" ] && [ "$p" != gateway ] || continue
    new="${new:+$new,}$p"
  done
  if [ -n "$new" ]; then printf '%s\n' "$new" | scripts/gen-secrets.sh --set COMPOSE_PROFILES; else scripts/gen-secrets.sh --clear COMPOSE_PROFILES; fi
  scripts/gen-secrets.sh --clear COMPOSE_FILE
  scripts/check-pins.sh
  # The container is removed now: with the mode off nothing may keep listening on GATEWAY_BIND_ADDRESS. (The profile is
  # named explicitly, since it is no longer in COMPOSE_PROFILES.) Superset and Airflow get their own ports back at the next
  # `just up`; the Caddy data (the internal CA) stays in DATA_DIR/gateway, so turning the mode on again keeps the same root.
  docker compose --profile gateway rm -sf caddy
  echo "Gateway mode is off and the caddy container is removed. Next: 'just up' recreates Superset and Airflow with their own ports."
}

cmd_ca() {
  local d root out
  d="$(data_dir)"
  root="$d/gateway/caddy/pki/authorities/local/root.crt"
  [ -f "$root" ] || { echo "No root certificate yet: 'just gateway-on', then 'just up', and the gateway creates it at its first start." >&2; exit 1; }
  out="$d/gateway/flumendata-root.crt"
  cp -- "$root" "$out"; chmod 644 "$out"
  echo "Root certificate: $(cd "$(dirname "$out")" && pwd -P)/$(basename "$out")"
  openssl x509 -in "$out" -noout -subject -enddate -fingerprint -sha256
}

case "${1:-}" in
  on) shift; cmd_on "$@" ;;
  off) cmd_off ;;
  ca) cmd_ca ;;
  *) echo "usage: $0 on <marker> | off | ca" >&2; exit 2 ;;
esac
