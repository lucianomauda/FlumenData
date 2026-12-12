#!/usr/bin/env bash
# Print the images built by the default group of docker-bake.hcl, one per line
# (e.g. flumendata.local/hive:4.2.1). Reads the group from `docker buildx bake --print`
# with the same variables `just build` passes, so nothing is hard-coded here.
#
# Usage: scripts/ci/image-list.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

mapfile -t pins < <(grep -E '^[A-Z][A-Z0-9_]*=' versions.env)
env "${pins[@]}" SOURCE_DATE_EPOCH=0 GIT_REVISION=print \
  docker buildx bake -f docker-bake.hcl --print \
  | scripts/ci/py.sh python scripts/ci/bake-images.py
