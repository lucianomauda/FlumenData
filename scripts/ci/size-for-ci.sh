#!/usr/bin/env bash
# Size the core stack for a CI runner by overriding settings in .env (never
# versions.env, never the compose files). Defaults fit a 16 GB hosted runner with
# the core profile only; override with CI_ENV_OVERRIDES (space-separated KEY=VALUE).
# Only keys already present in .env are changed, so a typo or a setting that no
# longer exists fails instead of being ignored.
#
# Usage: scripts/ci/size-for-ci.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"
[ -f .env ] || { echo "size-for-ci: .env not found (run 'just init' first)" >&2; exit 1; }

# shellcheck disable=SC2206  # word splitting of the list is intended
overrides=(${CI_ENV_OVERRIDES:-SPARK_WORKER_MEMORY=3g})
for kv in "${overrides[@]}"; do
  key="${kv%%=*}"; value="${kv#*=}"
  grep -q "^${key}=" .env || { echo "size-for-ci: $key is not set in .env" >&2; exit 1; }
  sed -i "s|^${key}=.*|${key}=${value}|" .env
  echo "size-for-ci: $key=$value"
done
