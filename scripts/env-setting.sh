#!/usr/bin/env bash
# Sourced (never run): the value of a setting the way Docker Compose reads it, for the scripts and recipes that must
# agree with Compose on it (scripts/check-pins.sh, `just init`, `just up`, `just clean`, `just bench-export`).
# One implementation, so the first/last-definition rule cannot differ between a guard and a recipe.
#
#   env_defs NAME   the lines of .env that define NAME, in every form Compose accepts: "NAME=", "NAME:", "export NAME="
#                   and leading whitespace
#   setting NAME    the effective value: the process environment wins over .env, and within .env the LAST definition
#                   wins. The value is trimmed, a trailing " # comment" of an unquoted value is dropped and one pair of
#                   quotes is removed. Prints nothing when the setting is not defined.
# Run from the repository root (.env is read from the current directory).

#   gateway_mode    succeeds when the gateway MODE is on: COMPOSE_FILE (the process environment or .env) names
#                   compose/gateway-mode.yaml (`just gateway-on`)
#   gateway_url     the public address of the gateway for an application: gateway_url [/path] prints
#                   https://<PUBLIC_HOST>:<GATEWAY_PORT>[/path]; gateway_url /path GATEWAY_JUPYTER_PORT 8447 uses the
#                   port of another gateway site (variable name, default)
gateway_mode() {
  case ":$(setting COMPOSE_FILE):" in *:compose/gateway-mode.yaml:*) return 0 ;; esac
  return 1
}

gateway_url() {
  local host port
  host="$(setting PUBLIC_HOST)"; host="${host:-localhost}"
  port="$(setting "${2:-GATEWAY_PORT}")"; port="${port:-${3:-8443}}"
  printf 'https://%s:%s%s' "$host" "$port" "${1:-}"
}

env_defs() {
  [ -f .env ] || return 0
  grep -E "^[[:space:]]*(export[[:space:]]+)?${1}[[:space:]]*[=:]" .env || true
}

setting() {
  if [ -n "${!1+x}" ]; then printf '%s' "${!1}"; return; fi
  local line v
  line="$(env_defs "$1" | tail -n 1)"
  [ -n "$line" ] || return 0
  v="${line#*[=:]}"
  v="$(sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' <<<"$v")"
  case "$v" in
    \"*\") v="${v#\"}"; v="${v%\"}" ;;
    \'*\') v="${v#\'}"; v="${v%\'}" ;;
    *) v="$(sed -e 's/[[:space:]]\{1,\}#.*$//' -e 's/[[:space:]]*$//' <<<"$v")" ;;
  esac
  printf '%s' "$v"
}
