#!/usr/bin/env bash
# Export the named keys of versions.env to the next steps of a GitHub Actions job
# ($GITHUB_ENV), so workflow files never repeat a version. Only the keys named on the
# command line are exported: the stack job must not see every key, because
# scripts/check-pins.sh rejects a process environment that overrides versions.env.
#
# Usage: scripts/ci/load-versions.sh KEY [KEY...]
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[ "$#" -gt 0 ] || { echo "usage: $0 KEY [KEY...]" >&2; exit 2; }
: "${GITHUB_ENV:?GITHUB_ENV is not set (run inside GitHub Actions)}"
for key in "$@"; do
  printf '%s=%s\n' "$key" "$(ver "$key")" >>"$GITHUB_ENV"
done
