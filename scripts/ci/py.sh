#!/usr/bin/env bash
# Run a command inside the CI tools image (tools/ci/Dockerfile): ruff, yamllint,
# mkdocs and the Python checks, all from tools/ci/uv.lock. The image is built
# here from versions.env and reused while its inputs are unchanged (Docker's
# layer cache). The repository is mounted read-only at /repo, the container runs
# as the caller's uid, and the only writable place is /tmp.
#
# Usage: scripts/ci/py.sh <command> [args...]
#   scripts/ci/py.sh ruff check .
#   scripts/ci/py.sh python scripts/ci/lint-versions.py
# Environment:
#   PY_DOCKER_ARGS  extra `docker run` arguments, word-split (e.g. "-v /tmp/x:/in:ro")
# Standard input is passed through, so a pipe into `py.sh python script.py` works.
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[ "$#" -gt 0 ] || { echo "usage: $0 <command> [args...]" >&2; exit 2; }
require_cmd docker

tag="flumendata.local/ci-tools:local"
docker build --quiet --tag "$tag" \
  --build-arg "PYTHON_SLIM_IMAGE=$(ver PYTHON_SLIM_IMAGE)" \
  --build-arg "UV_IMAGE=$(ver UV_IMAGE)" \
  --build-arg "EXPECTED_PYTHON_VERSION=$(ver PYTHON_VERSION)" \
  --target tools "$REPO_ROOT/tools/ci" >/dev/null

# shellcheck disable=SC2086  # PY_DOCKER_ARGS is a word-split list on purpose
exec docker run --rm -i --user "$(id -u):$(id -g)" \
  -v "$REPO_ROOT:/repo:ro" -w /repo --tmpfs /tmp \
  -e HOME=/tmp -e COLUMNS ${PY_DOCKER_ARGS:-} \
  "$tag" "$@"
