#!/usr/bin/env bash
# Record and compare the digests of the images built from a commit (task 1.8).
#
# What is recorded: the BuildKit digests from `docker buildx bake --metadata-file`
# (containerimage.digest, and containerimage.config.digest when the exporter reports it).
# They are computed from the image content, so they are the same whatever image store
# the engine uses; `docker image inspect .Id` is the config digest on the classic store
# but the manifest/index digest on the containerd store, so it is NOT recorded. Next to
# them: docker version, the image-store driver, buildx and compose versions, which are
# the build conditions a different digest has to be explained by.
#
# The same values on a developer machine (the builds are reproducible: same commit, same
# digests):
#   just build --metadata-file /tmp/bake-metadata.json
#   scripts/ci/record-images.sh record /tmp/bake-metadata.json /tmp/image-record.txt
#
# Local reproduction needs the same exporter behaviour: the containerd image store (the
# default on fresh Docker Engine 29 installs; an upgraded engine keeps the classic store,
# check `docker info` for io.containerd.snapshotter.v1) or a docker-container builder on
# BUILDKIT_IMAGE. The classic
# store with the docker driver may report different fields (e.g. only the config digest),
# so its values are not comparable with a CI record.
#
# Usage:
#   record-images.sh record  METADATA OUTPUT   write OUTPUT, print "digests=<compact>"
#                                              (also appended to $GITHUB_OUTPUT and the job summary)
#   record-images.sh compare METADATA COMPACT  exit 1 when the digests differ from COMPACT
#                                              (the "digests=" value of the record step)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

mode="${1:-}"; metadata="${2:-}"
[ -f "$metadata" ] || { echo "usage: $0 record|compare METADATA [OUTPUT|COMPACT]" >&2; exit 2; }
meta_dir="$(cd "$(dirname "$metadata")" && pwd -P)"

# "<image>=<manifest digest>/<config digest>;..." sorted, one value for the whole build.
rows="$(PY_DOCKER_ARGS="-v $meta_dir:/meta:ro" scripts/ci/py.sh python scripts/ci/image-record.py "/meta/$(basename "$metadata")")"
compact="$(awk -F'\t' '{ printf "%s%s=%s/%s", (NR > 1 ? ";" : ""), $1, $2, $3 }' <<<"$rows")"

case "$mode" in
  record)
    out="${3:?output file}"
    {
      echo "commit $(git rev-parse HEAD 2>/dev/null || echo unknown)"
      echo "docker $(docker version --format 'client {{.Client.Version}} server {{.Server.Version}}')"
      echo "image-store $(docker info --format '{{.DriverStatus}} driver={{.Driver}}')"
      echo "buildx $(docker buildx version)"
      echo "compose $(docker compose version)"
      echo "# image <TAB> containerimage.digest <TAB> containerimage.config.digest"
      echo "$rows"
    } >"$out"
    cat "$out"
    echo "digests=$compact"
    if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "digests=$compact" >>"$GITHUB_OUTPUT"; fi
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      {
        echo "### Built images"
        echo
        echo '```'
        cat "$out"
        echo '```'
      } >>"$GITHUB_STEP_SUMMARY"
    fi
    ;;
  compare)
    expected="${3:?expected compact record}"
    if [ "$compact" != "$expected" ]; then
      echo "record-images: image digests differ from the bake job's record" >&2
      echo "  expected: $expected" >&2
      echo "  actual:   $compact" >&2
      exit 1
    fi
    echo "record-images: digests identical to the bake job's record"
    ;;
  *) echo "unknown mode: $mode" >&2; exit 2 ;;
esac
