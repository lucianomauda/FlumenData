#!/usr/bin/env bash
# Free disk space on a GitHub-hosted runner before an image-heavy job, and print `df -h /`
# before and after, so the headroom is visible in the job log.
#
# Removes only toolchains that ship preinstalled on the ubuntu-24.04 image and that no step of
# this workflow uses (the jobs run Docker, Buildx, just and the pinned tool images; Python, Java
# and Node come from containers, and the actions are Node actions that run on the runner's own
# bundled Node, not on /opt/hostedtoolcache):
#   /usr/share/dotnet          .NET SDKs
#   /usr/local/lib/android     Android SDK and NDK
#   /opt/ghc, /usr/local/.ghcup  Haskell
#   /opt/hostedtoolcache/CodeQL  CodeQL bundles
# Nothing under /var/lib/docker, the workspace or RUNNER_TEMP is touched.
#
# It acts only on a GitHub-hosted runner: on a developer machine or a self-hosted runner (which
# also sets GITHUB_ACTIONS) these paths belong to the host.
#
# Usage: scripts/ci/free-disk.sh
set -euo pipefail

if [ "${GITHUB_ACTIONS:-}" != "true" ] || [ "${RUNNER_ENVIRONMENT:-}" != "github-hosted" ]; then
  echo "free-disk: not on a GitHub-hosted runner; nothing removed" >&2
  exit 0
fi

paths=(
  /usr/share/dotnet
  /usr/local/lib/android
  /opt/ghc
  /usr/local/.ghcup
  /opt/hostedtoolcache/CodeQL
)

echo "free-disk: before"
df -h /
for p in "${paths[@]}"; do
  if [ -e "$p" ]; then
    echo "free-disk: removing $p"
    sudo rm -rf -- "$p"
  fi
done
echo "free-disk: after"
df -h /
