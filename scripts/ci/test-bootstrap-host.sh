#!/usr/bin/env bash
# Run the bootstrap-host.sh function tests (scripts/ci/bootstrap-checks.sh) in clean
# distribution containers, as root and as an unprivileged user. The images are the
# *_IMAGE entries of versions.env.
#
# Usage: scripts/ci/test-bootstrap-host.sh [UBUNTU_2404_IMAGE UBUNTU_2604_IMAGE DEBIAN_12_IMAGE DEBIAN_13_IMAGE]
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker

keys=("$@")
[ "${#keys[@]}" -gt 0 ] || keys=(UBUNTU_2404_IMAGE UBUNTU_2604_IMAGE DEBIAN_12_IMAGE DEBIAN_13_IMAGE)

failed=()
for key in "${keys[@]}"; do
  image="$(ver "$key")"
  # root, and the unprivileged "nobody" (65534 has a passwd entry in every image; the
  # script runs `id -un`, which fails for a uid with no name, as uid 1000 is on Debian).
  for user in 0:0 65534:65534; do
    echo "::group::$key as uid ${user%%:*}"
    if ! docker run --rm --user "$user" -v "$REPO_ROOT:/repo:ro" -w /repo --tmpfs /tmp \
      "$image" bash /repo/scripts/ci/bootstrap-checks.sh; then
      failed+=("$key/uid-${user%%:*}")
    fi
    echo "::endgroup::"
  done
done
if [ "${#failed[@]}" -gt 0 ]; then
  echo "bootstrap tests FAILED: ${failed[*]}" >&2
  exit 1
fi
echo "bootstrap tests: passed for ${keys[*]}"
