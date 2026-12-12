#!/usr/bin/env bash
# Rebuild every image with `--no-cache` and require the same digests as the normal
# (cached) build of the same commit: proves the cache does not hide a non-reproducible
# step (an unpinned download, a timestamp). Run by the weekly schedule, not on every push.
#
# Usage: scripts/ci/repro-check.sh <digests of the cached build>
#   <digests> is the "digests=" value printed by `scripts/ci/record-images.sh record`.
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd just
cd "$REPO_ROOT"

expected="${1:?digests of the cached build}"
meta="$(mktemp -d)"
trap 'rm -rf "$meta"' EXIT
just build --no-cache --metadata-file "$meta/bake-metadata.json"
scripts/ci/record-images.sh compare "$meta/bake-metadata.json" "$expected"
