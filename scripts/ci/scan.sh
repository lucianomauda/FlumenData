#!/usr/bin/env bash
# Vulnerability scan of the images built from this repository (task 1.8), and of the
# Caddy gateway image (task 5.2: the one upstream image that faces the LAN, pulled by its
# digest from versions.env), with the
# pinned Trivy (TRIVY_IMAGE), after verifying its cosign signature. HIGH and CRITICAL
# findings fail the run, except the accepted risks of .trivyignore.yaml (generated
# from docs/reference/compatibility.md; entries expire; the file also fails the run
# when the versions.env inputs it was written against changed). Trivy is only ever
# run from the digest-pinned image, never through an action or an install script, and
# the Docker socket is NOT mounted into it: each image is exported with
# `docker image save` and scanned from the archive (`trivy image --input`).
#
# The other upstream runtime images (PostgreSQL, RustFS, Trino, the socket proxy) are not
# gated here: scripts/ci/scan-upstream.sh reports them without failing (weekly).
#
# Usage: scripts/ci/scan.sh [--report-only] [image...]
#   default images: the default group of docker-bake.hcl (scripts/ci/image-list.sh) and
#   CADDY_IMAGE. An image reference with a digest that is not present locally is pulled.
#   --report-only: findings do not fail the run (only a Trivy error does). Only
#   scripts/ci/scan-upstream.sh passes it, and the mode refuses CADDY_IMAGE and the images
#   built here (flumendata.local/*): those are always gated.
# Environment:
#   TRIVY_CACHE_DIR  vulnerability and Java DB cache (default ~/.cache/trivy)
#   SCAN_REPORT_DIR  where the JSON reports and trivy-version.json go (default scan-reports/)
#   TRIVY_OFFLINE=1  reuse the cache without network (--skip-db-update ...)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

report_only=0
if [ "${1:-}" = --report-only ]; then report_only=1; shift; fi
images=("$@")
if [ "$report_only" = 1 ]; then
  [ "${#images[@]}" -gt 0 ] || { echo "scan: --report-only needs the images to report" >&2; exit 2; }
  caddy_ref="$(ver CADDY_IMAGE)"
  for image in "${images[@]}"; do
    case "$image" in
      "$caddy_ref" | flumendata.local/*) echo "scan: --report-only refuses $image: it is gated" >&2; exit 2 ;;
    esac
  done
fi
if [ "${#images[@]}" -eq 0 ]; then
  mapfile -t images < <(scripts/ci/image-list.sh)
  [ "${#images[@]}" -gt 0 ] || { echo "scan: no image to scan" >&2; exit 1; }
  images+=("$(ver CADDY_IMAGE)")
fi
cache="${TRIVY_CACHE_DIR:-$HOME/.cache/trivy}"
reports="${SCAN_REPORT_DIR:-$REPO_ROOT/scan-reports}"
mkdir -p "$cache" "$reports"
archives="$(mktemp -d)"
trap 'rm -rf "$archives"' EXIT

"$REPO_ROOT/scripts/ci/verify-signatures.sh" trivy
# Fails when the table or the versions.env inputs moved since the ignore file was written.
if [ "$report_only" = 1 ]; then
  scripts/ci/py.sh python scripts/ci/gen-trivyignore.py --check .trivyignore.yaml || echo "scan: warning, the ignore file is stale (the lint job fails on it)" >&2
else
  scripts/ci/py.sh python scripts/ci/gen-trivyignore.py --check .trivyignore.yaml
fi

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

exit_code=1
if [ "$report_only" = 1 ]; then exit_code=0; fi

failed=()
for image in "${images[@]}"; do
  safe="${image//[\/:@]/_}"
  echo "::group::trivy $image"
  # An upstream image (pinned by digest) is pulled by that digest; built images have none.
  case "$image" in
    *@sha256:*) docker image inspect "$image" >/dev/null 2>&1 || docker pull --quiet "$image" >/dev/null ;;
  esac
  docker image save --output "$archives/$safe.tar" "$image"
  # JSON to the report; the exit code is the gate (0 in report mode: only a Trivy error
  # fails). The Spark image needs the 60 minute timeout (many jars).
  if ! trivy image --input "/in/$safe.tar" --scanners vuln --severity HIGH,CRITICAL --exit-code "$exit_code" \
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
if [ "$exit_code" = 0 ]; then
  echo "scan (report only): findings are in $reports; they do not fail this run"
else
  echo "scan: no unaccepted HIGH/CRITICAL findings in ${images[*]}"
fi
