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
