# FlumenData 2.0 - project CLI. Every recipe is a thin wrapper over
# `docker compose`; the compose files do the real work. Works on any Linux host
# (bash, docker with the compose plugin, just). Run `just` to list the recipes.
#
# Variables for Compose come from versions.env + .env through the `include`
# entries in compose.yaml, so plain `docker compose ...` behaves the same.

set shell := ["bash", "-euo", "pipefail", "-c"]
set positional-arguments

# FlumenData-owned subdirectories of DATA_DIR (the only places `clean --data`
# may delete). Keep this list in one place; init creates exactly these.
owned_dirs := "rustfs"

# Marker written by `init` into DATA_DIR; `clean --data` refuses to touch a
# directory without it.
marker := ".flumendata-data"

# List recipes.
default:
    @just --list

# Private guard: the containers read conf/ (mounted read-only) as uid 10001/10002 and tests/
# as uid 10003, so every file there must be world-readable and every directory searchable (a
# umask 027 or 077 checkout would make the services fail at start with a permission error).
[private]
_conf_perms:
    #!/usr/bin/env bash
    set -euo pipefail
    bad="$(find conf tests \( -type f ! -perm -o=r \) -o \( -type d ! -perm -o=rx \))"
    if [ -n "$bad" ]; then
      echo "These files are not world-readable, so the containers cannot read them:" >&2
      echo "$bad" >&2
      echo "Fix with: chmod -R a+rX conf tests" >&2
      exit 1
    fi

# Private guard: recipes that need Compose variables require .env.
[private]
_env:
    @test -f .env || { echo "No .env yet: run 'just init' first." >&2; exit 1; }

# First-time setup: .env with random secrets (never overwrites) + data directories.
init:
    #!/usr/bin/env bash
    set -euo pipefail
    just _conf_perms
    scripts/gen-secrets.sh
    d="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"; d="${d:-./data}"
    for sub in {{ owned_dirs }}; do mkdir -p "$d/$sub"; done
    chmod 700 "$d/rustfs"
    touch "$d/{{ marker }}"
    echo "Data directory: $(cd "$d" && pwd -P)"
    scripts/check-pins.sh

# Everything the built images consume. SOURCE_DATE_EPOCH and the revision label
# derive from the last commit touching these paths, so a docs-only commit leaves
# every image and its build cache untouched. Add the directory of a new image here, and its
# target to the right bake group: "stack" if `just up` runs it, and always "default" (CI
# scan, record and repro read the default group, so a target missing there is never scanned).
image_inputs := "images/hive images/spark images/tests conf/hive conf/spark versions.env docker-bake.hcl"

# SOURCE_DATE_EPOCH when there is no git history to read (a tarball without .git, or
# image files not committed yet): 2026-01-01T00:00:00Z. Fixed, so builds from a
# tarball are still reproducible; the revision label is then "unknown".
fallback_epoch := "1767225600"

# Build the project images (docker-bake.hcl); versions.env is passed as bake
# variables (the file is parsed, never sourced). Works without .env and without git.
build *targets:
    #!/usr/bin/env bash
    set -euo pipefail
    mapfile -t pins < <(grep -E '^[A-Z][A-Z0-9_]*=' versions.env)
    epoch="{{ fallback_epoch }}"; rev="unknown"
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      if c="$(git log -1 --format='%ct %H' -- {{ image_inputs }} 2>/dev/null)" && [ -n "$c" ]; then
        epoch="${c%% *}"; rev="${c#* }"
      fi
      if [ -n "$(git status --porcelain --ignored -- {{ image_inputs }})" ]; then rev="$rev-dirty"; fi
    fi
    env "${pins[@]}" SOURCE_DATE_EPOCH="$epoch" GIT_REVISION="$rev" \
      docker buildx bake -f docker-bake.hcl "$@"

# Regenerate images/<image>/uv.lock from its pyproject.toml, with the pinned uv in
# the pinned Python container; the file is written as the current user. Extra
# arguments go to `uv lock`: just lock spark --upgrade-package pyarrow
lock image *args:
    #!/usr/bin/env bash
    set -euo pipefail
    # Positional arguments ($1 = image, the rest go to uv lock); each one is shell-quoted
    # so the container shell gets them back exactly as typed.
    image="$1"; shift
    [ -f "images/$image/pyproject.toml" ] || { echo "images/$image/pyproject.toml not found" >&2; exit 1; }
    uv_args=""; if [ "$#" -gt 0 ]; then uv_args="$(printf '%q ' "$@")"; fi
    mapfile -t pins < <(grep -E '^[A-Z][A-Z0-9_]*=' versions.env)
    env "${pins[@]}" SOURCE_DATE_EPOCH="{{ fallback_epoch }}" GIT_REVISION="lock" \
      IMAGE_DIR="$image" UV_LOCK_ARGS="$uv_args" \
      docker buildx bake -f docker-bake.hcl lock

# Start the core plus the given profiles: just up | just up sql bi | just up scale.
# Waits until services are healthy and one-shots exited 0.
up *profiles: _env
    #!/usr/bin/env bash
    set -euo pipefail
    for p in "$@"; do
      [ "$p" != test ] || { echo "the test profile is run by 'just test'" >&2; exit 1; }
    done
    just _conf_perms
    scripts/check-pins.sh
    # Only the images the stack runs; the tests image is built by `just test`. Cached when
    # nothing changed; never run a stale local image after a pull.
    just build stack
    flags=(); for p in "$@"; do flags+=(--profile "$p"); done
    docker compose ${flags[@]+"${flags[@]}"} up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}"

# Stop and remove containers and networks (volumes and data are kept).
down: _env
    docker compose --profile '*' down --remove-orphans

# Show containers.
ps: _env
    docker compose --profile '*' ps -a

# Follow logs (all services, or the ones named): just logs postgres
logs *svc: _env
    docker compose --profile '*' logs -f --tail=100 "$@"

# One line per service: state and health.
health: _env
    docker compose --profile '*' ps -a --format 'table {{ "{{.Service}}" }}\t{{ "{{.State}}" }}\t{{ "{{.Status}}" }}'

# Validate the configuration without printing it (secrets stay hidden). Profiles
# may be named (just config sql bi); default is all. Add --full to print the
# interpolated file, which CONTAINS SECRETS.
config *args: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    full=0; flags=()
    for a in "$@"; do
      if [ "$a" = "--full" ]; then full=1; else flags+=(--profile "$a"); fi
    done
    [ "${#flags[@]}" -gt 0 ] || flags=(--profile '*')
    if [ "$full" -eq 1 ]; then
      echo "WARNING: the output below contains passwords and keys from .env." >&2
      docker compose "${flags[@]}" config
    else
      docker compose "${flags[@]}" config -q && echo "Configuration is valid."
    fi

# psql as the PostgreSQL superuser; arguments go to psql: just psql -d metastore
psql *args: _env
    docker compose exec postgres sh -c 'exec psql -U "$POSTGRES_USER" "$@"' psql "$@"

# Start Spark worker 2 (profile "scale"); needs about 4.5 GB more memory.
scale-on: _env
    scripts/check-pins.sh
    docker compose --profile scale up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" spark-worker-2

# Stop and remove Spark worker 2.
scale-off: _env
    docker compose --profile scale rm -sf spark-worker-2

# Smoke tests: pytest (tests/) in the `tests` container, on the client network, against the
# running stack (needs `just up`, or `just up scale`, first); the expected executor placement
# follows the Spark workers that are running. Then the Hive Metastore log is checked. The suite
# writes only under `fdsmoke/` and the databases `fdsmoke_*`. Because the large module (test_90)
# loads the shared Spark Connect driver, run `just test -m "not large"` on a stack that is in
# use. Extra arguments go to pytest: just test -k delta
test *args: _env
    #!/usr/bin/env bash
    set -euo pipefail
    just _conf_perms
    scripts/check-pins.sh
    workers="$(docker compose --profile '*' ps --status running --services | grep -E '^spark-worker-[0-9]+$' | sort | paste -sd, -)" || true
    [ -n "$workers" ] || { echo "No Spark worker is running: run 'just up' (or 'just up scale') first." >&2; exit 1; }
    # Cached when nothing changed; the tests image is built locally (pull_policy: never).
    just build tests
    echo "Running workers: $workers"
    rc=0
    TEST_EXPECTED_WORKERS="$workers" docker compose --profile test run --rm --no-deps tests pytest "$@" || rc=$?
    # The metastore log is checked even when a test failed: it explains some failures.
    scripts/ci/check-hms-log.sh || rc=$?
    exit "$rc"

# Remove containers and networks; data is kept. Asks first (skip with --yes).
#   just clean --data   ALSO deletes the PostgreSQL volume and the FlumenData
#                       directories under DATA_DIR (RustFS objects). Needs the
#                       marker written by `just init`, and you must type the
#                       full path of DATA_DIR to confirm. Not skippable.
clean *flags: _env
    #!/usr/bin/env bash
    set -euo pipefail
    yes=0; data=0
    for f in "$@"; do
      case "$f" in
        --yes) yes=1 ;;
        --data) data=1 ;;
        *) echo "unknown flag: $f (use --yes, --data)" >&2; exit 2 ;;
      esac
    done

    if [ "$data" -eq 1 ]; then
      # Validate everything before any destructive action.
      raw="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"; raw="${raw:-./data}"
      d="$(realpath -m -- "$raw")"
      repo="$(pwd -P)"; home="$(realpath -m -- "${HOME:-/nonexistent}")"
      if [ -z "$d" ] || [ "$d" = "/" ] || [ "$d" = "$home" ] || [ "$d" = "$repo" ] \
         || case "$repo/" in "$d"/*) true ;; *) false ;; esac; then
        echo "Refusing: DATA_DIR resolves to '$d' (root, home, or contains the repository)." >&2
        exit 1
      fi
      [ -d "$d" ] || { echo "DATA_DIR '$d' does not exist; nothing to delete." >&2; exit 1; }
      [ -f "$d/{{ marker }}" ] || {
        echo "Refusing: '$d' has no {{ marker }} marker (created by 'just init')." >&2; exit 1; }
      echo "This removes ALL FlumenData containers, networks, the PostgreSQL volume and:"
      for sub in {{ owned_dirs }}; do echo "  $d/$sub"; done
      read -r -p "Type the full DATA_DIR path to confirm: " answer
      [ "$answer" = "$d" ] || { echo "Aborted."; exit 1; }
    elif [ "$yes" -ne 1 ]; then
      echo "This removes all FlumenData containers and networks (volumes and data are kept)."
      read -r -p "Type 'yes' to continue: " answer
      [ "$answer" = "yes" ] || { echo "Aborted."; exit 1; }
    fi

    if [ "$data" -eq 1 ]; then
      docker compose --profile '*' down -v --remove-orphans
      for sub in {{ owned_dirs }}; do rm -rf -- "${d:?}/$sub"; done
      echo "Deleted the PostgreSQL volume and the FlumenData directories under $d"
    else
      docker compose --profile '*' down --remove-orphans
    fi

# Every CI lint and consistency check with the pinned tools: just lint | just lint hadolint renovate relock
lint *checks:
    scripts/ci/lint.sh "$@"

# Checks that need the internet: artifact checksums (both architectures) and image digests/platforms.
pins-remote *targets:
    scripts/ci/check-pins-remote.sh "$@"

# Regenerate .trivyignore.yaml from the accepted-risk table (after reviewing the table).
trivyignore:
    scripts/ci/gen-trivyignore.sh

# Regenerate tools/ci/uv.lock (the CI Python tools).
lock-ci:
    scripts/ci/lock-tools.sh

# Scan the built images with the pinned Trivy (needs `just build`); default: the bake default group.
scan *images:
    scripts/ci/scan.sh "$@"

# bootstrap-host.sh function tests in clean distro containers.
test-bootstrap *images:
    scripts/ci/test-bootstrap-host.sh "$@"
