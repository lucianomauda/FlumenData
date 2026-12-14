#!/usr/bin/env bash
# Put the pinned Docker Engine, containerd, Buildx and Compose plugin (versions.env:
# DOCKER_CE_VERSION, CONTAINERD_IO_VERSION, DOCKER_BUILDX_PLUGIN_VERSION,
# DOCKER_COMPOSE_PLUGIN_VERSION) on a CI runner, with the same apt pinning every FlumenData
# host gets: it runs scripts/bootstrap-host.sh (Docker's apt repository, signing key checked
# against the fingerprint built into that script, exact package versions, apt-mark hold),
# which is already tested on Ubuntu 24.04/26.04 and Debian 12/13 by the `bootstrap` CI job.
# Packages that already are at the pinned versions are left alone. The user is not added to
# the docker group (the runner user already is in it; nothing else needs it).
#
# A hosted runner ships its own Docker; without this step scripts/ci/check-tools.sh can only
# warn about the difference. Run it BEFORE docker/setup-buildx-action. On a developer machine
# prefer running scripts/bootstrap-host.sh yourself.
#
# Usage: scripts/ci/install-docker.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

sudo_cmd=()
if [ "$(id -u)" -ne 0 ]; then
  require_cmd sudo
  sudo_cmd=(sudo)
fi
${sudo_cmd[@]+"${sudo_cmd[@]}"} "$REPO_ROOT/scripts/bootstrap-host.sh" --yes --no-docker-group

# The daemon was restarted by the package change: wait for it, then show what is installed.
for _ in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 2; done
docker version --format 'docker engine {{.Server.Version}}'
docker buildx version
docker compose version
