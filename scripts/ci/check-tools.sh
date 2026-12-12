#!/usr/bin/env bash
# Print the Docker, Buildx and Compose versions of this machine and compare them with the
# pins of versions.env (DOCKER_CE_VERSION, DOCKER_BUILDX_PLUGIN_VERSION,
# DOCKER_COMPOSE_PLUGIN_VERSION). A hosted runner ships its own versions; a mismatch is a
# warning annotation until CI_STRICT_TOOLS=1.
# TODO(task 1.7): install the pinned plugins on the runner before the stack job is enabled,
# then set CI_STRICT_TOOLS=1 in the workflow so a mismatch fails the job.
#
# Usage: scripts/ci/check-tools.sh
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker

mismatch=0
compare() { # name actual pinned
  echo "check-tools: $1 $2 (pinned $3)"
  if [ "$2" != "$3" ]; then
    echo "::warning title=Unpinned tool::$1 is $2 on this runner; versions.env pins $3"
    mismatch=1
  fi
}
engine="$(docker version --format '{{.Server.Version}}')"
buildx="$(docker buildx version | awk '{ print $2 }')"; buildx="${buildx#v}"
compose="$(docker compose version --short)"; compose="${compose#v}"
compare docker "$engine" "$(ver DOCKER_CE_VERSION | sed 's/-[0-9]*$//')"
compare buildx "$buildx" "$(ver DOCKER_BUILDX_PLUGIN_VERSION | sed 's/-[0-9]*$//')"
compare compose "$compose" "$(ver DOCKER_COMPOSE_PLUGIN_VERSION | sed 's/-[0-9]*$//')"
if [ "$mismatch" -ne 0 ] && [ "${CI_STRICT_TOOLS:-0}" = 1 ]; then exit 1; fi
exit 0
