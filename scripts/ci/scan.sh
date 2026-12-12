#!/usr/bin/env bash
# Vulnerability scan of the images built from this repository (task 1.8) with the
# pinned Trivy (TRIVY_IMAGE), after verifying its cosign signature. HIGH and CRITICAL
# findings fail the run, except the accepted risks of .trivyignore.yaml (generated
# from docs/reference/compatibility.md; entries expire; the file also fails the run
# when the versions.env inputs it was written against changed). Trivy is only ever
# run from the digest-pinned image, never through an action or an install script, and
# the Docker socket is NOT mounted into it: each image is exported with
# `docker image save` and scanned from the archive (`trivy image --input`).
#
# Usage: scripts/ci/scan.sh [image...]
#   default images: the default group of docker-bake.hcl (scripts/ci/image-list.sh)
# Environment:
#   TRIVY_CACHE_DIR  vulnerability and Java DB cache (default ~/.cache/trivy)
#   SCAN_REPORT_DIR  where the JSON reports and trivy-version.json go (default scan-reports/)
#   TRIVY_OFFLINE=1  reuse the cache without network (--skip-db-update ...)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

images=("$@")
if [ "${#images[@]}" -eq 0 ]; then mapfile -t images < <(scripts/ci/image-list.sh); fi
[ "${#images[@]}" -gt 0 ] || { echo "scan: no image to scan" >&2; exit 1; }
cache="${TRIVY_CACHE_DIR:-$HOME/.cache/trivy}"
reports="${SCAN_REPORT_DIR:-$REPO_ROOT/scan-reports}"
mkdir -p "$cache" "$reports"
archives="$(mktemp -d)"
trap 'rm -rf "$archives"' EXIT

"$REPO_ROOT/scripts/ci/verify-signatures.sh" trivy
# Fails when the table or the versions.env inputs moved since the ignore file was written.
scripts/ci/py.sh python scripts/ci/gen-trivyignore.py --check .trivyignore.yaml

trivy_image="$(ver TRIVY_IMAGE)"
trivy() {
  docker run --rm --user "$(id -u):$(id -g)" \
    -v "$cache:/cache" -e TRIVY_CACHE_DIR=/cache -e HOME=/tmp \
    -v "$REPO_ROOT/.trivyignore.yaml:/.trivyignore.yaml:ro" \
    -v "$reports:/reports" -v "$archives:/in:ro" \
    "$trivy_image" "$@"
}
offline=()
if [ "${TRIVY_OFFLINE:-0}" = 1 ]; then offline=(--skip-db-update --skip-java-db-update --offline-scan); fi

failed=()
for image in "${images[@]}"; do
  safe="${image//[\/:]/_}"
  echo "::group::trivy $image"
  docker image save --output "$archives/$safe.tar" "$image"
  # JSON to the report; the exit code is the gate. The Spark image needs the 60 minute
  # timeout (many jars).
  if ! trivy image --input "/in/$safe.tar" --scanners vuln --severity HIGH,CRITICAL --exit-code 1 \
    --timeout 60m --no-progress --ignorefile /.trivyignore.yaml \
    --format json --output "/reports/$safe.json" ${offline[@]+"${offline[@]}"}; then
    failed+=("$image")
  fi
  rm -f "$archives/$safe.tar"
  echo "::endgroup::"
  if [ -f "$reports/$safe.json" ]; then
    left="$(grep -c '"VulnerabilityID"' "$reports/$safe.json" || true)"
    echo "trivy: $image: $left HIGH/CRITICAL finding(s) not covered by the ignore file"
  fi
done

# Tool and database versions with their timestamps (after the scan, so the DBs are
# in the cache), saved next to the findings.
trivy version --format json >"$reports/trivy-version.json"

if [ "${#failed[@]}" -gt 0 ]; then
  echo "scan FAILED for: ${failed[*]} (see $reports)" >&2
  exit 1
fi
echo "scan: no unaccepted HIGH/CRITICAL findings in ${images[*]}"
