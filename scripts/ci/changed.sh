#!/usr/bin/env bash
# Decide whether a job that is expensive (downloads) has to run: true on the weekly
# schedule and on a manual run, and otherwise when one of the given paths changed between
# the base and the head of the event. Writes `run=true|false` to $GITHUB_OUTPUT (and stdout).
#
# Usage: EVENT_NAME=... BASE_SHA=... HEAD_SHA=... scripts/ci/changed.sh <glob pathspec>...
#   scripts/ci/changed.sh versions.env 'images/**/Dockerfile'
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

event="${EVENT_NAME:-}"; base="${BASE_SHA:-}"; head="${HEAD_SHA:-HEAD}"
run=false
case "$event" in
  schedule | workflow_dispatch) run=true ;;
  *)
    # A new branch has no base (all zeros): treat as changed.
    if [ -z "$base" ] || [ "$base" = 0000000000000000000000000000000000000000 ] || ! git cat-file -e "$base^{commit}" 2>/dev/null; then
      run=true
    else
      specs=(); for p in "$@"; do specs+=(":(glob)$p"); done
      if ! git diff --quiet "$base" "$head" -- "${specs[@]}"; then run=true; fi
    fi
    ;;
esac
echo "changed: event=${event:-local} run=$run"
if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "run=$run" >>"$GITHUB_OUTPUT"; fi
