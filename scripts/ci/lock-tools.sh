#!/usr/bin/env bash
# Regenerate tools/ci/uv.lock from tools/ci/pyproject.toml with the pinned uv in
# the pinned Python container (the same method as `just lock`, whose generic
# recipe only targets images/<name>). An existing uv.lock is an input, so a
# re-run changes nothing unless pyproject.toml changed. To move packages, edit
# pyproject.toml (or delete uv.lock) and re-run. `scripts/ci/lint.sh relock`
# re-locks every uv project in a temporary directory and fails on any difference.
#
# Usage: scripts/ci/lock-tools.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker

docker build \
  --build-arg "PYTHON_SLIM_IMAGE=$(ver PYTHON_SLIM_IMAGE)" \
  --build-arg "UV_IMAGE=$(ver UV_IMAGE)" \
  --build-arg "EXPECTED_PYTHON_VERSION=$(ver PYTHON_VERSION)" \
  --target lock-out --output "type=local,dest=$REPO_ROOT/tools/ci" \
  "$REPO_ROOT/tools/ci"
echo "tools/ci/uv.lock written"
