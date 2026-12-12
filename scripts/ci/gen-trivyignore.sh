#!/usr/bin/env bash
# Regenerate .trivyignore.yaml from the accepted-risk table of
# docs/reference/compatibility.md (see scripts/ci/gen-trivyignore.py).
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
"$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/gen-trivyignore.py >"$REPO_ROOT/.trivyignore.yaml"
echo ".trivyignore.yaml written ($(grep -c '^  - id:' "$REPO_ROOT/.trivyignore.yaml") entries)"
