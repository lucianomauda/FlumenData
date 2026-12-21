#!/usr/bin/env bash
# Rebuild every image with `--no-cache` and require the same digests as the normal
# (cached) build of the same commit: proves the cache does not hide a non-reproducible
# step (an unpinned download, a timestamp). Run by the weekly schedule, not on every push.
#
# The jars come from the Maven mirror and Central as in build-cached.sh (build_retry, lib.sh):
# the checksums are the same, so the digests do not depend on the source, and the weekly run
# on a hosted runner is not stopped by Central's refusals.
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
targets_out="$(scripts/ci/build-plan.sh targets)" \
  || { echo "repro-check: 'build-plan.sh targets' failed" >&2; exit 1; }
[ -n "$targets_out" ] || { echo "repro-check: no target in the default group" >&2; exit 1; }
mapfile -t targets <<<"$targets_out"
build_retry "$meta/build.log" "${targets[*]}" -- --no-cache --metadata-file "$meta/bake-metadata.json"
echo "repro-check: the --no-cache build was configured with ${BUILD_SOURCE_LABEL}"
scripts/ci/record-images.sh compare "$meta/bake-metadata.json" "$expected"
