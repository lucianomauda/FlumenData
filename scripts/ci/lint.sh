#!/usr/bin/env bash
# Every lint and consistency check of the CI, runnable locally with the same pinned
# tools (images from versions.env, Python tools from tools/ci/uv.lock). Needs only
# Docker; the repository is mounted read-only.
#
# Usage: scripts/ci/lint.sh [check...]
#   checks: hadolint shellcheck yamllint ruff actionlint versions docs-versions
#           bilingual trivyignore renovate pins relock mkdocs   (default: all of them)
#   pins     = the check-pins.sh security-guard tests; relock = uv lock reproducibility
#   (the network checks of versions.env live in scripts/ci/check-pins-remote.sh)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

# Legacy 1.x trees that phase 1.10 deletes; never linted.
legacy=(./docker ./templates ./scripts/flumendata ./flumen ./.git ./data ./tools/ci/.venv)

find_files() { # find_files <find expression...>
  local -a prune=()
  for d in "${legacy[@]}"; do prune+=(-path "$d" -o); done
  find . \( "${prune[@]}" -false \) -prune -o \( "$@" \) -type f -print | sed 's|^\./||' | sort
}

# hadolint rules ignored PER Dockerfile, never globally: a new Dockerfile starts with
# the full rule set and each exception below is visible next to its reason.
#   DL3020  `ADD --checksum=sha256:... <https URL>` is how JARs and CPython are fetched
#           and verified (CLAUDE.md rule 2); COPY cannot download.
#   DL3002  "last USER should not be root" is raised for the intermediate build stages
#           (pruning, copying); the final stage sets the non-root runtime user and the
#           build checks (verify-classes.sh, verify-build.sh) assert it.
#   DL3003  `cd` inside a single `set -eux` RUN script of an intermediate stage.
#   DL3008  apt resolves only from the frozen UBUNTU_SNAPSHOT archive (versions.env): the
#           snapshot date is the pin; only libc6, libc-bin and locales are upgraded.
#   DL3066  the runtime user is created in the image (name, fixed uid in compose).
#   DL4006 / SC2010 / SC2035  REAL RISK, tracked for the image owners: pipelines inside the
#           `set -eux` RUN scripts have no `pipefail`, so a failing left side is masked by
#           the right side (hive Dockerfile lines 51-52 `ls ... | head`, `printf | sort | tail`
#           in the avro-version check, and line 67 `ls "$f" | grep -q`; spark Dockerfile
#           line 51 `cp -p $(ls *.jar | grep -v ...)`). A failing `ls` can turn the avro
#           ordering check or the jar pruning into a silent no-op. Not fixed here: the
#           Dockerfiles are owned by the image engineers.
hadolint_ignores() {
  case "$1" in
    images/hive/Dockerfile) echo "DL3002 DL3003 DL3008 DL3020 DL3066 DL4006 SC2010" ;;
    images/spark/Dockerfile) echo "DL3002 DL3003 DL3008 DL3020 DL4006 SC2035" ;;
    *) echo "" ;;
  esac
}

check_hadolint() {
  mapfile -t files < <(find_files -name Dockerfile -o -name '*.Dockerfile')
  [ "${#files[@]}" -gt 0 ] || { echo "hadolint: no Dockerfile found" >&2; return 1; }
  local f rule
  for f in "${files[@]}"; do
    local -a args=()
    for rule in $(hadolint_ignores "$f"); do args+=(--ignore "$rule"); done
    run_image HADOLINT_IMAGE -- hadolint --config .hadolint.yaml ${args[@]+"${args[@]}"} "$f"
  done
  echo "hadolint: ok (${#files[@]} Dockerfiles, ignores scoped per file)"
}

check_shellcheck() {
  mapfile -t files < <(find_files -name '*.sh')
  [ "${#files[@]}" -gt 0 ] || { echo "shellcheck: no script found" >&2; return 1; }
  run_image SHELLCHECK_IMAGE -- --external-sources "${files[@]}"
  echo "shellcheck: ok (${#files[@]} scripts)"
}

check_yamllint() {
  "$REPO_ROOT/scripts/ci/py.sh" yamllint --strict --config-file .yamllint.yaml .
  echo "yamllint: ok"
}

check_ruff() {
  "$REPO_ROOT/scripts/ci/py.sh" ruff check --no-cache .
}

check_actionlint() {
  run_image ACTIONLINT_IMAGE -- -color
  echo "actionlint: ok"
}

check_versions() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/lint-versions.py; }
check_docs_versions() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/check-docs-versions.py; }
check_bilingual() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/check-bilingual.py; }

check_mkdocs() {
  # NO_MKDOCS_2_WARNING only silences Material's end-of-life banner (a notice, not a
  # build warning); every real warning still fails --strict.
  "$REPO_ROOT/scripts/ci/py.sh" env NO_MKDOCS_2_WARNING=1 mkdocs build --strict --quiet -d /tmp/site
  echo "mkdocs: ok (build --strict)"
}

check_trivyignore() {
  "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/gen-trivyignore.py --selftest
  # Fails when the accepted-findings table or a versions.env input of it changed since
  # .trivyignore.yaml was generated: review the table, then scripts/ci/gen-trivyignore.sh.
  "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/gen-trivyignore.py --check .trivyignore.yaml
}

check_renovate() {
  # Repository mode: validates renovate.json as the repository's own configuration.
  run_image RENOVATE_IMAGE --entrypoint renovate-config-validator -- --strict
  echo "renovate: ok (renovate-config-validator --strict)"
}

check_pins() { "$REPO_ROOT/scripts/ci/test-check-pins.sh"; }

# Re-lock every uv project with the pinned uv in the pinned Python and fail on any
# difference with the committed lock. Renovate's lock maintenance runs its own uv, which
# this catches; the existing lock is an input, so only a stale or foreign lock differs.
check_relock() {
  local tmp args p image
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN
  args=(--build-arg "PYTHON_SLIM_IMAGE=$(ver PYTHON_SLIM_IMAGE)" --build-arg "UV_IMAGE=$(ver UV_IMAGE)")
  docker build --progress=quiet "${args[@]}" --build-arg "EXPECTED_PYTHON_VERSION=$(ver PYTHON_VERSION)" \
    --target lock-out --output "type=local,dest=$tmp/tools-ci" tools/ci >/dev/null
  diff -u tools/ci/uv.lock "$tmp/tools-ci/uv.lock"
  for p in images/*/pyproject.toml; do
    image="$(basename "$(dirname "$p")")"
    [ -f "images/$image/uv.lock" ] || { echo "relock: images/$image has a pyproject.toml but no uv.lock" >&2; return 1; }
    docker build --progress=quiet "${args[@]}" --build-arg "IMAGE_DIR=$image" -f images/lock.Dockerfile \
      --target out --output "type=local,dest=$tmp/$image" . >/dev/null
    diff -u "images/$image/uv.lock" "$tmp/$image/uv.lock"
  done
  echo "relock: ok (tools/ci and every images/*/uv.lock reproduce with the pinned uv)"
}

all=(hadolint shellcheck yamllint ruff actionlint versions docs-versions bilingual trivyignore renovate pins relock mkdocs)
checks=("$@")
[ "${#checks[@]}" -gt 0 ] || checks=("${all[@]}")

failed=()
for c in "${checks[@]}"; do
  echo "::group::$c"
  # A subshell outside any condition, so `set -e` still stops a check at its first
  # failing command (inside `if` or `||` bash disables it).
  set +e
  ( set -e; "check_${c//-/_}" )
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then failed+=("$c"); fi
  echo "::endgroup::"
done
if [ "${#failed[@]}" -gt 0 ]; then
  echo "lint FAILED: ${failed[*]}" >&2
  exit 1
fi
echo "lint: all checks passed (${checks[*]})"
