#!/usr/bin/env bash
# Guards the "single source of versions" and "secure by default" rules at run
# time (reusable by CI).
#
# Fails when:
#   (a) the .env FILE defines a key that versions.env declares, written as
#       KEY=, KEY =, KEY: or "export KEY" (a value there would beat the pin); or
#       the PROCESS ENVIRONMENT sets a versions.env key that the compose files
#       actually interpolate (shell variables win over the include env_file in
#       compose.yaml). Other exported names, such as PYTHON_VERSION or
#       SPARK_VERSION set by official images or CI, are harmless and ignored;
#   (b) an image of the resolved configuration (all profiles) has no @sha256:
#       digest, or is not exactly one of the *_IMAGE values in versions.env.
#       The only exceptions are the images this repository builds, with the
#       exact tags flumendata.local/hive:<HIVE_VERSION> and
#       flumendata.local/spark:<SPARK_VERSION> (values from versions.env);
#   (c) LOCAL_BIND_ADDRESS is not a loopback address (it publishes endpoints
#       that have no authentication), or RUSTFS_CORS_ORIGINS contains "*".
#
# Usage: scripts/check-pins.sh        (needs .env for parts (b) and (c) of .env)
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f versions.env ] || { echo "check-pins: versions.env not found" >&2; exit 1; }

mapfile -t keys < <(sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p' versions.env)
mapfile -t pinned < <(sed -n 's/^[A-Z][A-Z0-9_]*_IMAGE=//p' versions.env)
# Variables the compose files interpolate (${NAME...}).
# The single quotes are intended: the patterns match a literal "${".
# shellcheck disable=SC2016
mapfile -t used < <(cat compose.yaml compose/*.yaml | grep -o '\${[A-Z][A-Z0-9_]*' | sed 's/^\${//' | sort -u)
bad=0

for k in "${keys[@]}"; do
  if [ -f .env ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?${k}[[:space:]]*[=:]" .env; then
    echo "check-pins: .env defines $k, which versions.env owns; remove it from .env" >&2
    bad=1
  fi
  if [ -n "${!k+x}" ]; then
    for u in "${used[@]}"; do
      if [ "$u" = "$k" ]; then
        echo "check-pins: $k is set in the process environment and would override versions.env; unset it" >&2
        bad=1
        break
      fi
    done
  fi
done

# Lines of .env that define a key, in every form Compose accepts: "KEY=", "KEY:",
# "export KEY=" and leading whitespace (the same pattern as part (a) above).
env_defs() {
  [ -f .env ] || return 0
  grep -E "^[[:space:]]*(export[[:space:]]+)?${1}[[:space:]]*[=:]" .env || true
}

# Effective value of a setting, as Compose reads it: the process environment wins
# over .env, and within .env the LAST definition wins. The value is trimmed, a
# trailing " # comment" of an unquoted value is dropped and one pair of quotes removed.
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

# A guarded setting must be defined at most once: with two definitions the one the
# guard reads and the one Compose uses could differ.
for g in LOCAL_BIND_ADDRESS BIND_ADDRESS RUSTFS_CORS_ORIGINS; do
  n="$(env_defs "$g" | wc -l)"
  if [ "$n" -gt 1 ]; then
    echo "check-pins: $g is defined $n times in .env; define it once" >&2
    bad=1
  fi
done

lba="$(setting LOCAL_BIND_ADDRESS)"
case "$lba" in
  ""|::1|\[::1\]) ;;
  *) if ! grep -Eq '^127(\.[0-9]{1,3}){3}$' <<<"$lba"; then
       echo "check-pins: LOCAL_BIND_ADDRESS='$lba' is not a loopback address (127.0.0.0/8 or ::1); those endpoints have no authentication" >&2
       bad=1
     fi ;;
esac
cors="$(setting RUSTFS_CORS_ORIGINS)"
case "$cors" in
  *\**) echo "check-pins: RUSTFS_CORS_ORIGINS must not contain '*'" >&2; bad=1 ;;
esac

if [ -f .env ]; then
  hive_v="$(sed -n 's/^HIVE_VERSION=//p' versions.env | head -n 1)"
  spark_v="$(sed -n 's/^SPARK_VERSION=//p' versions.env | head -n 1)"
  images="$(docker compose --profile '*' config --images)" \
    || { echo "check-pins: docker compose config failed" >&2; exit 1; }
  while IFS= read -r img; do
    [ -n "$img" ] || continue
    if [ "$img" = "flumendata.local/hive:$hive_v" ] || [ "$img" = "flumendata.local/spark:$spark_v" ]; then
      continue
    fi
    case "$img" in
      *@sha256:*) ;;
      *) echo "check-pins: image '$img' has no @sha256: digest" >&2; bad=1; continue ;;
    esac
    found=0
    for p in "${pinned[@]}"; do [ "$img" = "$p" ] && { found=1; break; }; done
    if [ "$found" -eq 0 ]; then
      echo "check-pins: image '$img' is not a *_IMAGE value of versions.env" >&2
      bad=1
    fi
  done <<< "$images"
else
  echo "check-pins: .env not found, skipping the image check (run 'just init')" >&2
fi

[ "$bad" -eq 0 ] && echo "check-pins: ok"
exit "$bad"
