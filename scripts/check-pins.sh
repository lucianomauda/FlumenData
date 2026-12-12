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
mapfile -t used < <(cat compose.yaml compose/*.yaml | grep -o '\${[A-Z][A-Z0-9_]*' | sed 's/^\${//' | sort -u)
bad=0

for k in "${keys[@]}"; do
  if [ -f .env ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?$k[[:space:]]*[=:]" .env; then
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

# Effective value of a setting: the process environment wins over .env.
setting() {
  if [ -n "${!1+x}" ]; then printf '%s' "${!1}"; return; fi
  [ -f .env ] && sed -n "s/^$1=//p" .env | head -n 1
  return 0
}

lba="$(setting LOCAL_BIND_ADDRESS)"
case "$lba" in
  ""|::1|\[::1\]) ;;
  *) if ! printf '%s' "$lba" | grep -Eq '^127(\.[0-9]{1,3}){3}$'; then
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
