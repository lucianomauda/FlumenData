#!/usr/bin/env bash
# Non-blocking Trivy report of the upstream runtime images the stack runs but does not
# build (task 5.2): PostgreSQL, RustFS, Trino and the Docker socket proxy. Each image is
# pulled by its digest from versions.env and scanned by `scripts/ci/scan.sh --report-only`
# (the same pinned Trivy, the same cosign check and ignore file; HIGH and CRITICAL
# findings are listed and never fail the run; only a Trivy error does). The Caddy image
# is not here: it is in the blocking scan (scripts/ci/scan.sh).
#
# Output: the JSON reports in $SCAN_REPORT_DIR (default scan-reports/upstream/), and a
# table (HIGH, CRITICAL, with a fix, without one) on stdout and, when set, appended to
# $GITHUB_STEP_SUMMARY.
#
# Usage: scripts/ci/scan-upstream.sh
# Environment: as scripts/ci/scan.sh (TRIVY_CACHE_DIR, SCAN_REPORT_DIR, TRIVY_OFFLINE)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

images=()
for key in POSTGRES_IMAGE RUSTFS_IMAGE TRINO_IMAGE DOCKER_SOCKET_PROXY_IMAGE; do
  images+=("$(ver "$key")")
done
export SCAN_REPORT_DIR="${SCAN_REPORT_DIR:-$REPO_ROOT/scan-reports/upstream}"

scan_rc=0
scripts/ci/scan.sh --report-only "${images[@]}" || scan_rc=$?

# The summary reads the reports from the repository mount of the tools image, so the
# directory must be inside the repository (the default is).
rel="${SCAN_REPORT_DIR#"$REPO_ROOT"/}"
summary_rc=0
table="$(scripts/ci/py.sh python scripts/ci/upstream-summary.py "$rel" "${images[@]}")" || summary_rc=$?
{
  echo "### Upstream runtime images (report only, they do not fail the run)"
  echo
  echo "$table"
  echo
  echo "Findings not covered by \`.trivyignore.yaml\`. \"With a fix\" means the vendor has a fixed package or release: a rebuilt image or a bump removes them."
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"

[ "$scan_rc" -eq 0 ] && [ "$summary_rc" -eq 0 ]
