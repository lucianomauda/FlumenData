#!/usr/bin/env bash
# Every lint and consistency check of the CI, runnable locally with the same pinned
# tools (images from versions.env, Python tools from tools/ci/uv.lock). Needs only
# Docker; the repository is mounted read-only.
#
# Usage: scripts/ci/lint.sh [check...]
#   checks: hadolint shellcheck yamllint ruff actionlint dockerfile-epoch dockerfile-apt versions
#           bench-columns docs-versions bilingual trivyignore renovate pins gateway conf relock mkdocs   (default: all of them)
#   gateway  = conf/caddy/Caddyfile validates with the pinned Caddy in both certificate modes (internal CA, own files),
#              listens on 8443-8447 only (no :80, no admin endpoint, no HTTP/3), and start.sh refuses a missing secret
#   dockerfile-epoch = the Dockerfile cache rules (reproducible cached builds): every RUN stage
#                      declares SOURCE_DATE_EPOCH; in EVERY stage no COPY --from of a stage that
#                      has a RUN before the stage's first epoch-keyed RUN (a $ reference fails
#                      closed); no COPY --link --from, no RUN --mount=type=cache, no # syntax=
#                      directive, no unterminated heredoc, no ADD --checksum after a RUN of its
#                      stage (a download goes into a FROM scratch stage)
#   dockerfile-apt   = every apt-get update in a Dockerfile has -o APT::Update::Error-Mode=any
#                      (without it apt exits 0 when the archive cannot be reached)
#   versions = versions.env format, pairs, Renovate; its deny-list of environment-changing
#              keys has a built-in self-test
#   conf     = no runtime-download settings in conf/spark and conf/hive; the Trino configs carry the shared
#              secret and the scenario files differ from the defaults only in the memory keys
#   pins     = the check-pins.sh security-guard tests; relock = uv lock reproducibility
#   (the network checks of versions.env live in scripts/ci/check-pins-remote.sh)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

# Trees that are never linted: git metadata, runtime data, the CI tools' virtualenv.
skip=(./.git ./data ./tools/ci/.venv)

find_files() { # find_files <find expression...>
  local -a prune=()
  for d in "${skip[@]}"; do prune+=(-path "$d" -o); done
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
#   DL3008  apt resolves only from the frozen UBUNTU_SNAPSHOT / DEBIAN_SNAPSHOT archive (versions.env): the
#           snapshot date is the pin; only the named packages are upgraded (--only-upgrade),
#           and the jupyter image also installs git (`install --no-install-recommends`).
#   DL3066  the runtime user is created in the image (name, fixed uid in compose).
# DL4006 (pipes without pipefail), SC2010 and SC2035 are NOT ignored: the RUN scripts use
# globs and `case` instead of `ls | grep`, so a failing step cannot be masked by a pipe.
hadolint_ignores() {
  case "$1" in
    images/hive/Dockerfile) echo "DL3002 DL3003 DL3008 DL3020 DL3066" ;;
    images/spark/Dockerfile) echo "DL3002 DL3003 DL3008 DL3020" ;;
    images/unitycatalog/Dockerfile) echo "DL3002 DL3008" ;;
    images/bench/Dockerfile) echo "DL3002 DL3003 DL3008 DL3020" ;;
    images/tests/Dockerfile) echo "DL3008" ;;
    images/jupyter/Dockerfile) echo "DL3008" ;;
    images/superset/Dockerfile) echo "DL3008" ;;
    images/airflow/Dockerfile) echo "DL3008" ;;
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
check_bench_columns() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/check-bench-columns.py; }
check_docs_versions() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/ci/check-docs-versions.py; }
check_bilingual() { "$REPO_ROOT/scripts/ci/py.sh" python scripts/check-bilingual.py; }

check_mkdocs() {
  # NO_MKDOCS_2_WARNING only silences Material's end-of-life banner (a notice, not a
  # build warning); every real warning still fails --strict.
  # NOT --quiet: it raises the log level to ERROR, so WARNING records (broken nav, links,
  # anchors) are never emitted and --strict never counts them. The INFO noise is kept out
  # of the log unless the build fails; mkdocs' own exit status decides.
  local log rc=0
  log="$(mktemp)"
  "$REPO_ROOT/scripts/ci/py.sh" env NO_MKDOCS_2_WARNING=1 mkdocs build --strict -d /tmp/site >"$log" 2>&1 || rc=$?
  if [ "$rc" -ne 0 ]; then
    grep -v '^INFO' "$log" >&2 || true
    rm -f "$log"
    echo "mkdocs: build --strict failed (exit $rc)" >&2
    return 1
  fi
  rm -f "$log"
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

check_dockerfile_epoch() { "$REPO_ROOT/scripts/ci/check-dockerfile-epoch.sh"; }

check_dockerfile_apt() { "$REPO_ROOT/scripts/ci/check-dockerfile-apt.sh"; }

check_gateway() { "$REPO_ROOT/scripts/ci/check-gateway.sh"; }

# CLAUDE.md rule 2: no download at runtime. The Spark and Hive configuration must not ask
# Spark to resolve jars from Maven or Ivy (spark.jars.packages, spark.jars.repositories,
# spark.jars.ivy*) or the metastore client from Maven (spark.sql.hive.metastore.jars=maven;
# `path` is the allowed mode). Comment lines are ignored.
check_conf() {
  local hits
  hits="$(grep -rEn \
    'spark\.jars\.(packages|repositories|ivy[A-Za-z.]*)|spark\.sql\.hive\.metastore\.jars[[:space:]=:>"]+maven' \
    conf/spark conf/hive pipelines dags | grep -vE '^[^:]+:[0-9]+:[[:space:]]*(#|!|<!--)' || true)"
  if [ -n "$hits" ]; then
    echo "$hits" >&2
    echo "conf: forbidden runtime-download setting (CLAUDE.md rule 2)" >&2
    return 1
  fi
  check_trino_conf
  check_bench_reset_order
  echo "conf: ok (no spark.jars.packages/repositories/ivy*, no metastore.jars=maven in conf/spark, conf/hive, pipelines, dags; Trino configs: shared secret, scenario files differ only in the memory keys)"
}

# `just bench-reset` removes the volume BEFORE it drops the table: a volume that cannot be removed then leaves the rows in
# place instead of a half-deleted state. Checked on the order of the two commands in the recipe.
check_bench_reset_order() {
  local volume table
  volume="$(awk '/^bench-reset/ {on = 1} on && /docker volume rm/ {print NR; exit}' justfile)"
  table="$(awk '/^bench-reset/ {on = 1} on && /bench-load reset/ {print NR; exit}' justfile)"
  if [ -z "$volume" ] || [ -z "$table" ] || [ "$volume" -ge "$table" ]; then
    echo "conf: justfile bench-reset must remove the volume before it drops the table (lines ${volume:-?} and ${table:-?})" >&2
    return 1
  fi
}

# The Trino files of an engine-lab scenario (conf/trino-scenario, mounted over /etc/trino in place of the defaults by
# `just bench-scenario`): every config.properties that is mounted carries the internal-communication shared secret
# (without it the internal endpoints of Trino accept any caller of the client network), and the scenario files differ
# from conf/trino only in the memory keys (a copied line that drifted would run the benchmark on another Trino).
check_trino_conf() {
  local f failed=0 secret='^internal-communication\.shared-secret=\$\{ENV:TRINO_SHARED_SECRET\}[[:space:]]*$'
  for f in conf/trino/config.properties conf/trino-scenario/config.properties; do
    if ! grep -Eq "$secret" "$f"; then
      echo "conf: $f lacks internal-communication.shared-secret=\${ENV:TRINO_SHARED_SECRET}" >&2
      failed=1
    fi
  done
  # Comments and blank lines aside, the lines that are not memory settings must be the same.
  trino_lines() { grep -vE '^[[:space:]]*(#|$)' "$1" | grep -vE "$2" || true; }
  if ! diff <(trino_lines conf/trino/config.properties '^(query\.max-memory|query\.max-memory-per-node|memory\.heap-headroom-per-node)=') \
    <(trino_lines conf/trino-scenario/config.properties '^(query\.max-memory|query\.max-memory-per-node|memory\.heap-headroom-per-node)=') >&2; then
    echo "conf: conf/trino-scenario/config.properties differs from conf/trino/config.properties outside the memory keys" >&2
    failed=1
  fi
  if ! diff <(trino_lines conf/trino/jvm.config '^-(Xms|Xmx|XX:InitialRAMPercentage|XX:MaxRAMPercentage)') \
    <(trino_lines conf/trino-scenario/jvm.config '^-(Xms|Xmx|XX:InitialRAMPercentage|XX:MaxRAMPercentage)') >&2; then
    echo "conf: conf/trino-scenario/jvm.config differs from conf/trino/jvm.config outside the heap size" >&2
    failed=1
  fi
  return "$failed"
}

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

all=(hadolint shellcheck yamllint ruff actionlint dockerfile-epoch dockerfile-apt versions bench-columns docs-versions bilingual trivyignore renovate pins gateway conf relock mkdocs)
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
