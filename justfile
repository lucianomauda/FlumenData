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
owned_dirs := "rustfs notebooks"

# Marker written by `init` into DATA_DIR; `clean --data` refuses to touch a
# directory without it.
marker := ".flumendata-data"

# List recipes.
default:
    @just --list

# Private guard: the containers read conf/ (mounted read-only) as uid 10001/10002 (and 1000,
# the trino user of the upstream Trino image), tests/ as uid 10003, notebooks/ as the host user
# (JupyterLab) and pipelines/ as uid 10002 (the pipeline container), so every file there must be
# world-readable and every directory searchable (a umask 027 or 077 checkout would make the
# services fail at start with a permission error).
[private]
_conf_perms:
    #!/usr/bin/env bash
    set -euo pipefail
    bad="$(find conf tests notebooks pipelines \( -type f ! -perm -o=r \) -o \( -type d ! -perm -o=rx \))"
    if [ -n "$bad" ]; then
      echo "These files are not world-readable, so the containers cannot read them:" >&2
      echo "$bad" >&2
      echo "Fix with: chmod -R a+rX conf tests notebooks pipelines" >&2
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
    chmod 700 "$d/rustfs" "$d/notebooks"
    touch "$d/{{ marker }}"
    echo "Data directory: $(cd "$d" && pwd -P)"
    scripts/check-pins.sh

# versions.env is passed to bake as variables (the file is parsed, never sourced). Each image
# gets its own SOURCE_DATE_EPOCH and revision label, derived from the last commit that
# changed what THAT image consumes (images/<t>, conf/<t>, docker-bake.hcl and the
# versions.env keys it uses), so a change to one image or a comment leaves the others, and
# their cache, untouched (details: scripts/ci/build-plan.sh). Works without .env and
# without git (fixed epoch, revision "unknown"). To add an image: its directory images/<name>/
# with a Dockerfile and a Dockerfile.dockerignore (first pattern "*", re-including only
# images/<name>/ and conf/<name>/), a bake target <name> with context "." and
# dockerfile images/<name>/Dockerfile, and the target in the "default" group (CI scan, record
# and repro read it) and in "stack" if `just up` runs it; build-plan.sh refuses anything else.

# Build the project images (always builds): just build | just build stack | just build hive --no-cache
build *targets:
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/ci/build-plan.sh bake "$@"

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
    env "${pins[@]}" SOURCE_DATE_EPOCH="$(scripts/ci/build-plan.sh fallback-epoch)" GIT_REVISION="lock" \
      IMAGE_DIR="$image" UV_LOCK_ARGS="$uv_args" \
      docker buildx bake -f docker-bake.hcl lock

# Start the core plus the given profiles: just up | just up sql bi | just up scale.
# Waits until services are healthy and one-shots exited 0.
up *profiles: _env
    #!/usr/bin/env bash
    set -euo pipefail
    for p in "$@"; do
      [ "$p" != test ] || { echo "the test profile is run by 'just test'" >&2; exit 1; }
      [ "$p" != pipeline ] || { echo "the pipeline profile is run by 'just pipeline-run'" >&2; exit 1; }
    done
    just _conf_perms
    scripts/check-pins.sh
    # Only the images the stack runs; the tests image is built by `just test`. An image is
    # built only when the local one is not at the revision of its inputs (a clean commit): with
    # the images present, this works offline and without a build cache. It never runs an image
    # whose revision label does not match its inputs.
    scripts/ci/build-plan.sh ensure stack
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

# Trino CLI inside the container (profile sql; run `just up sql` first). Without arguments it
# opens a SQL shell; arguments go to the CLI: just trino --catalog delta --execute "SHOW SCHEMAS"
trino *args: _env
    docker compose --profile sql exec trino trino "$@"

# Start Spark worker 2 (profile "scale"); needs about 4.5 GB more memory.
scale-on: _env
    scripts/check-pins.sh
    docker compose --profile scale up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" spark-worker-2

# Stop and remove Spark worker 2.
scale-off: _env
    docker compose --profile scale rm -sf spark-worker-2

# Private helper of the two pipeline recipes: $1 = run | dry-run, $2 = pipeline name, the rest
# goes to the CLI. Like `just test`, it needs a stack that is already up (Spark Connect healthy)
# and runs the one-shot with --no-deps, so it never starts the core by itself.
[private]
_pipeline *args: _env
    #!/usr/bin/env bash
    set -euo pipefail
    mode="$1"; name="$2"; shift 2
    [[ "$name" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "invalid pipeline name: $name" >&2; exit 1; }
    just _conf_perms
    scripts/check-pins.sh
    [ -f "pipelines/$name/spark-pipeline.yml" ] || { echo "pipelines/$name/spark-pipeline.yml not found" >&2; exit 1; }
    [ "$(docker compose --profile '*' ps --status running --format '{{ "{{.Health}}" }}' spark-connect)" = healthy ] \
      || { echo "Spark Connect is not running and healthy: run 'just up' first." >&2; exit 1; }
    docker compose --profile pipeline run --rm --no-deps pipeline "$mode" --spec "/pipelines/$name/spark-pipeline.yml" "$@"

# Run a Spark Declarative Pipeline (pipelines/<name>/, default medallion) through Spark
# Connect; needs `just up`. Running it again gives the same tables. Extra arguments go to
# `spark-pipelines run`: just pipeline-run medallion --full-refresh-all
pipeline-run name="medallion" *args:
    just _pipeline run "$@"

# Validate a pipeline without writing any table (graph analysis on the server only). It still
# runs the pipeline's setup.sql, so it creates the (empty) databases.
pipeline-dry-run name="medallion":
    just _pipeline dry-run "$@"

# Prompts twice (hidden input) and writes JUPYTER_PASSWORD to .env with `scripts/gen-secrets.sh --set`
# (atomic, mode 600, a symlinked .env stays one). If jupyterlab is running it is recreated (and only
# it): the old password stops working at once and open sessions end. The password is never echoed
# or put on a command line. Allowed: 12 or more printable characters, no spaces and none of
# $ # ' " \ and the backtick (they are special in .env files and Compose).
# Choose or change the JupyterLab password (hidden prompt; recreates only jupyterlab).
jupyter-password: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    IFS= read -r -s -p "New JupyterLab password (12 or more characters): " p1; echo
    IFS= read -r -s -p "Repeat the password: " p2; echo
    [ -n "$p1" ] || { echo "An empty password is refused." >&2; exit 1; }
    [ "$p1" = "$p2" ] || { echo "The two entries differ; nothing changed." >&2; exit 1; }
    if [ "${#p1}" -lt 12 ] || [[ ! "$p1" =~ ^[[:graph:]]+$ ]] || [[ "$p1" == *['$#'\''"\`']* ]]; then
      echo "Refused: use 12 or more printable characters, no spaces and none of  \$ # ' \" \\ \`" >&2
      exit 1
    fi
    printf '%s\n' "$p1" | scripts/gen-secrets.sh --set JUPYTER_PASSWORD
    unset p1 p2
    host="$(sed -n 's/^PUBLIC_HOST=//p' .env | head -n 1)"; host="${host:-localhost}"
    port="$(sed -n 's/^JUPYTER_PORT=//p' .env | head -n 1)"; port="${port:-8888}"
    if docker compose ps --status running --services | grep -qx jupyterlab; then
      docker compose up -d --force-recreate --no-deps --wait --wait-timeout "${WAIT_TIMEOUT:-300}" jupyterlab
      echo "JupyterLab restarted with the new password: http://$host:$port/"
    else
      echo "JupyterLab is not running: the new password applies at the next 'just up' (http://$host:$port/)."
    fi

# Runs the notebooks top to bottom in the jupyterlab container as nbconvert would in CI; the executed
# copies go to /tmp there and are discarded. Needs `just up` (and `just scale-on` to see two workers
# in 02_parallelism). Arguments: notebook file names to run only those. 04_stress_test is a benchmark
# at full size by default; here it runs as a smoke test: STRESS_SCALE (default 0.02) sets its size,
# in its own database (fd_stress_check) with the results kept in /tmp, so the tables and saved results of
# a real run are untouched. Do not run it during a real run (both share the cores) and keep the scale
# small: each cell may take at most 900 s. Use JupyterLab for a real measurement.
# Run the example notebooks (notebooks/examples) headless in the jupyterlab container.
test-notebooks *names: _env
    #!/usr/bin/env bash
    set -euo pipefail
    names=("$@")
    [ "${#names[@]}" -gt 0 ] || mapfile -t names < <(cd notebooks/examples && ls ./*.ipynb | sed 's|^\./||' | sort)
    for nb in "${names[@]}"; do
      echo "== $nb"
      docker compose exec -T -e "STRESS_SCALE=${STRESS_SCALE:-0.02}" -e STRESS_DATABASE=fd_stress_check \
        -e STRESS_RESULTS_DIR=/tmp/stress-results jupyterlab jupyter nbconvert --to notebook --execute \
        --ExecutePreprocessor.timeout=900 --output-dir /tmp/nbout "/home/jupyter/examples/$nb"
    done
    echo "test-notebooks: ${#names[@]} notebook(s) ran from top to bottom"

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
    running="$(docker compose --profile '*' ps --status running --services)" || true
    workers="$(printf '%s\n' "$running" | grep -E '^spark-worker-[0-9]+$' | sort | paste -sd, -)" || true
    # Every running service, so a module of an optional profile (test_09 for trino) knows
    # it is expected to be up and fails, instead of skipping, when it is not reachable.
    services="$(printf '%s\n' "$running" | sort | paste -sd, -)" || true
    [ -n "$workers" ] || { echo "No Spark worker is running: run 'just up' (or 'just up scale') first." >&2; exit 1; }
    # Built only when the local image is not current; the tests image is built locally
    # (pull_policy: never).
    scripts/ci/build-plan.sh ensure tests
    echo "Running workers: $workers"
    rc=0
    # Mirrored by hand in docs/getting-started/installation.md (offline option 2, Compose-only
    # fallback), which hard condition H7 cites as the Compose equivalent: keep them in step.
    TEST_EXPECTED_WORKERS="$workers" TEST_RUNNING_SERVICES="$services" docker compose --profile test run --rm --no-deps tests pytest "$@" || rc=$?
    # The metastore log is checked even when a test failed: it explains some failures.
    scripts/ci/check-hms-log.sh || rc=$?
    exit "$rc"

# Remove containers and networks; data is kept. Asks first (skip with --yes).
#   just clean --data   ALSO deletes the PostgreSQL volume and the FlumenData
#                       directories under DATA_DIR (RustFS objects AND your own
#                       JupyterLab notebooks in DATA_DIR/notebooks). Needs the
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
