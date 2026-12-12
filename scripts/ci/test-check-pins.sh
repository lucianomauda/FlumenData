#!/usr/bin/env bash
# Tests of scripts/check-pins.sh (security guards on .env and the process environment).
# Runs in a temporary copy of the repository with a stub `docker`, so it needs neither
# Docker nor a stack. Every way of writing a setting that Compose accepts is tried as a
# bypass: an appended second definition (Compose uses the LAST one), "export KEY=",
# leading whitespace and "KEY: value".
#
# Usage: scripts/ci/test-check-pins.sh   (exit 1 on any failed case)
set -uo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
set +e # lib.sh enables errexit; the cases below expect failing commands

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/scripts" "$work/compose" "$work/bin"
# CHECK_PINS_SCRIPT lets the suite run against another version of the script (for
# example `git show HEAD:scripts/check-pins.sh`) to prove it catches the old bypasses.
cp "${CHECK_PINS_SCRIPT:-$REPO_ROOT/scripts/check-pins.sh}" "$work/scripts/check-pins.sh"
cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$work/"
cp "$REPO_ROOT"/compose/*.yaml "$work/compose/"
# Stub: `docker compose config --images` prints no image, so the image check passes.
printf '#!/bin/sh\nexit 0\n' >"$work/bin/docker"
chmod +x "$work/bin/docker" "$work/scripts/check-pins.sh"

failures=0
# case_ <name> <expected: pass|fail> <.env content, printf format> [VAR=value for the process]
case_() {
  local name="$1" want="$2" content="$3"; shift 3
  # shellcheck disable=SC2059  # the case list passes printf escapes (\n, \t) on purpose
  printf "$content" >"$work/.env"
  local out rc
  out="$(cd "$work" && env -i PATH="$work/bin:/usr/bin:/bin" "$@" bash scripts/check-pins.sh 2>&1)"; rc=$?
  if { [ "$want" = pass ] && [ "$rc" -eq 0 ]; } || { [ "$want" = fail ] && [ "$rc" -ne 0 ]; }; then
    printf '  ok    %s\n' "$name"
  else
    printf '  FAIL  %s (expected %s, exit %s)\n' "$name" "$want" "$rc"
    printf '%s\n' "$out" | sed 's/^/        /'
    failures=$((failures + 1))
  fi
}

echo "== positive cases"
case_ "loopback addresses and explicit CORS" pass 'LOCAL_BIND_ADDRESS=127.0.0.1\nBIND_ADDRESS=127.0.0.1\nRUSTFS_CORS_ORIGINS=http://localhost:9001\n'
case_ "IPv6 loopback" pass 'LOCAL_BIND_ADDRESS=::1\n'
case_ "other 127/8 address" pass 'LOCAL_BIND_ADDRESS=127.0.0.2\n'
case_ "quoted loopback" pass 'LOCAL_BIND_ADDRESS="127.0.0.1"\n'
case_ "export prefix with a loopback value" pass 'export LOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "leading space with a loopback value" pass ' LOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "trailing comment on an unquoted value" pass 'LOCAL_BIND_ADDRESS=127.0.0.1 # local only\n'
case_ "LAN BIND_ADDRESS is allowed (services with authentication)" pass 'BIND_ADDRESS=192.168.1.10\nLOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "unset settings (defaults are loopback)" pass 'SOMETHING_ELSE=1\n'

echo "== negative cases: the guard must not be bypassable"
case_ "LOCAL_BIND_ADDRESS=0.0.0.0" fail 'LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "LOCAL_BIND_ADDRESS on a LAN address" fail 'LOCAL_BIND_ADDRESS=192.168.1.10\n'
case_ "appended second definition (Compose uses the last)" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nLOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "second definition also loopback (defined twice)" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nLOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "export KEY= form" fail 'export LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "leading space form" fail ' LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "leading tab form" fail '\tLOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "KEY: value form" fail 'LOCAL_BIND_ADDRESS: 0.0.0.0\n'
case_ "quoted wildcard" fail 'LOCAL_BIND_ADDRESS="0.0.0.0"\n'
case_ "loopback first, export wildcard last" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nexport LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "process environment wildcard beats a loopback .env" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\n' LOCAL_BIND_ADDRESS=0.0.0.0
case_ "RUSTFS_CORS_ORIGINS=*" fail 'RUSTFS_CORS_ORIGINS=*\n'
case_ "CORS wildcard in a list" fail 'RUSTFS_CORS_ORIGINS=http://localhost:9001,*\n'
case_ "CORS appended second definition" fail 'RUSTFS_CORS_ORIGINS=http://localhost:9001\nRUSTFS_CORS_ORIGINS=*\n'
case_ "CORS export form" fail 'export RUSTFS_CORS_ORIGINS=*\n'
case_ "CORS leading space form" fail ' RUSTFS_CORS_ORIGINS=*\n'
case_ "BIND_ADDRESS defined twice" fail 'BIND_ADDRESS=127.0.0.1\nBIND_ADDRESS=0.0.0.0\n'
case_ "BIND_ADDRESS export duplicate" fail 'BIND_ADDRESS=127.0.0.1\nexport BIND_ADDRESS=0.0.0.0\n'
case_ "a versions.env key in .env" fail 'HIVE_VERSION=9.9.9\n'
case_ "a versions.env key in .env, export form" fail 'export SPARK_VERSION=9.9.9\n'

# A versions.env key that the compose files interpolate, set in the process environment.
# The single quotes are intended: the pattern matches a literal "${".
# shellcheck disable=SC2016
used_key="$(cat "$work"/compose.yaml "$work"/compose/*.yaml | grep -o '\${[A-Z][A-Z0-9_]*' | sed 's/^\${//' | sort -u \
  | grep -Fx -f <(sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p' "$work/versions.env") | head -n 1 || true)"
if [ -n "$used_key" ]; then
  case_ "process environment overrides $used_key" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\n' "$used_key=x"
else
  echo "  note  no compose file interpolates a versions.env key yet; the process-environment case is skipped"
fi

if [ "$failures" -gt 0 ]; then echo "test-check-pins: $failures case(s) FAILED" >&2; exit 1; fi
echo "test-check-pins: all cases passed"
