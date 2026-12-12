#!/usr/bin/env bash
# Shared helpers of the CI scripts (sourced, never run). Provides:
#   REPO_ROOT          absolute path of the repository
#   ver KEY            value of KEY in versions.env (parsed, never sourced)
#   require_cmd NAME   fail when a command is missing
#   run_image IMAGE_KEY [docker run options] -- [command...]
#                      run a tool image from versions.env with the repository
#                      mounted read-only at /repo (working directory /repo)
# versions.env is the only place that declares a tool version (CLAUDE.md rule 3).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
export REPO_ROOT

ver() {
  local v
  v="$(sed -n "s/^$1=//p" "$REPO_ROOT/versions.env" | head -n 1)"
  [ -n "$v" ] || { echo "versions.env: $1 is not defined" >&2; return 1; }
  printf '%s' "$v"
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || { echo "missing command: $1" >&2; exit 1; }
}

run_image() {
  local key="$1"; shift
  local -a opts=()
  while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do opts+=("$1"); shift; done
  [ "${1:-}" = "--" ] && shift
  docker run --rm --user "$(id -u):$(id -g)" \
    -v "$REPO_ROOT:/repo:ro" -w /repo \
    ${opts[@]+"${opts[@]}"} "$(ver "$key")" "$@"
}
