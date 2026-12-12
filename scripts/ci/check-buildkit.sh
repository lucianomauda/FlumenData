#!/usr/bin/env bash
# Assert that the BuildKit of the current buildx builder is the version of the tag of
# BUILDKIT_IMAGE (docs/reference/compatibility.md, group "docker-engine"): CI builds
# must use the same BuildKit, so the same Dockerfile frontend, as the pinned engine.
#
# What this proves, and what it does not: only that the builder was created from
# BUILDKIT_IMAGE (that setup-buildx-action honoured `driver-opts: image=`). It does NOT
# prove that BUILDKIT_IMAGE is the BuildKit of the pinned Docker Engine; that
# equality is a manual check on every docker-engine bump (see the compatibility page).
#
# Usage: scripts/ci/check-buildkit.sh [builder name]
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker

image="$(ver BUILDKIT_IMAGE)"
want="${image#*:}"; want="${want%%@*}"
got="$(docker buildx inspect --bootstrap ${1:+"$1"} | sed -n 's/^BuildKit version:[[:space:]]*//p' | head -n 1)"
if [ "$got" != "$want" ]; then
  echo "check-buildkit: the builder reports BuildKit '$got'; BUILDKIT_IMAGE is $want" >&2
  exit 1
fi
echo "check-buildkit: BuildKit $got matches BUILDKIT_IMAGE"
