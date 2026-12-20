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
owned_dirs := "rustfs notebooks gateway"

# Marker written by `init` into DATA_DIR; `clean --data` refuses to touch a
# directory without it.
marker := ".flumendata-data"

# List recipes.
default:
    @just --list

# Private guard: the containers read conf/ (mounted read-only) as uid 10001/10002 (and 1000,
# the trino user of the upstream Trino image), tests/ as uid 10003, notebooks/ as the host user
# (JupyterLab), pipelines/ as uid 10002 (the pipeline container) and dags/ as uid 50000 (Airflow), so
# every file there must be world-readable and every directory searchable (a umask 027 or 077 checkout
# would make the services fail at start with a permission error).
[private]
_conf_perms:
    #!/usr/bin/env bash
    set -euo pipefail
    bad="$(find conf tests notebooks pipelines dags bench \( -type f ! -perm -o=r \) -o \( -type d ! -perm -o=rx \))"
    if [ -n "$bad" ]; then
      echo "These files are not world-readable, so the containers cannot read them:" >&2
      echo "$bad" >&2
      echo "Fix with: chmod -R a+rX conf tests notebooks pipelines dags bench" >&2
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
    . scripts/env-setting.sh
    d="$(setting DATA_DIR)"; d="${d:-./data}"
    for sub in {{ owned_dirs }}; do mkdir -p "$d/$sub"; done
    chmod 700 "$d/rustfs" "$d/notebooks" "$d/gateway"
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
# and repro read it) and in "stack" if it is a core image; build-plan.sh refuses anything else.
# `just up` builds what Compose selects (the services' flumendata.local/<name> images), so
# the image of a profile needs no extra wiring.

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
    # The lock is exported with the build's constant SOURCE_DATE_EPOCH as its mtime, and BuildKit's local
    # source decides "unchanged" by path, size and mtime, not by content. A new lock of the same size (for
    # example `--upgrade-package` to a version with the same number of characters) would then be served from
    # the old copy by the next build. Touching the file gives it a new mtime.
    touch "images/$image/uv.lock"

# Start the core plus the given profiles (and COMPOSE_PROFILES of .env): just up | just up bi | just up orchestration | just up scale.
# `bi` brings Trino. Builds the local images of the selected services when they are not at the revision of
# their inputs. Waits until services are healthy and one-shots exited 0.
up *profiles: _env
    #!/usr/bin/env bash
    set -euo pipefail
    . scripts/env-setting.sh
    # The profiles of the arguments and of COMPOSE_PROFILES (process environment or .env, the way Compose reads it).
    IFS=, read -r -a from_env <<<"$(setting COMPOSE_PROFILES)"
    selected=" "
    for p in "$@" ${from_env[@]+"${from_env[@]}"}; do
      [ "$p" != '*' ] || { echo "the profile '*' would start the bench and test profiles: name the profiles you want" >&2; exit 1; }
      [ "$p" != test ] || { echo "the test profile is run by 'just test' (not an argument, not COMPOSE_PROFILES)" >&2; exit 1; }
      [ "$p" != pipeline ] || { echo "the pipeline profile is run by 'just pipeline-run' (not an argument, not COMPOSE_PROFILES)" >&2; exit 1; }
      [ "$p" != bench ] || { echo "the bench profile is created by 'just bench-create' and started by the benchmark DAG (not an argument, not COMPOSE_PROFILES)" >&2; exit 1; }
      case "$selected" in *" $p "*) ;; *) selected="$selected$p " ;; esac
    done
    # The gateway profile and the gateway mode (compose/gateway-mode.yaml in COMPOSE_FILE) go together: `just gateway-on` sets both.
    if [[ "$selected" == *" gateway "* ]] && ! gateway_mode; then
      echo "the gateway profile needs the gateway mode: run 'just gateway-on' first" >&2; exit 1
    fi
    just _conf_perms
    scripts/check-pins.sh
    # `just bench-scenario` resizes services (Trino of the `sql` profile, spark-worker-2 of `scale` and the core ones) and
    # labels them. `up` never touches a service of a profile that is not selected, so such a service is removed here when
    # it carries a scenario label (the defaults cannot come back otherwise); one whose profile IS selected is recreated
    # by the `up` below with the defaults (its settings and label changed).
    for entry in "spark-worker-2:scale" "trino:sql bi"; do
      service="${entry%%:*}"; wanted=no
      for p in ${entry#*:}; do case "$selected" in *" $p "*) wanted=yes ;; esac; done
      [ "$wanted" = no ] || continue
      id="$(docker compose --profile '*' ps -aq "$service" 2>/dev/null | head -n 1)"
      [ -n "$id" ] || continue
      label="$(docker inspect -f '{{ "{{index .Config.Labels \"flumendata.scenario\"}}" }}' "$id" 2>/dev/null || true)"
      if [ -n "$label" ] && [ "$label" != none ]; then
        echo "$service was started for the benchmark scenario $label and its profile is not selected: removing it"
        docker compose --profile '*' rm -sf "$service" >/dev/null
      fi
    done
    # Compose uses COMPOSE_PROFILES only when NO --profile flag is given, so the profiles of .env are added to the ones named
    # here: `just up bi` in the gateway mode must still start the gateway (the mode removes the published ports of Superset
    # and Airflow, which would otherwise be unreachable).
    flags=()
    for p in $selected; do flags+=(--profile "$p"); done
    # Only the images this `up` runs: the locally built ones (flumendata.local/<target>) of the
    # services Compose selects with these profiles and COMPOSE_PROFILES of .env. The tests image
    # is built by `just test`. An image is built only when the local one is not at the revision
    # of its inputs (a clean commit): with the images present, this works offline and without a
    # build cache. It never runs an image whose revision label does not match its inputs.
    mapfile -t targets < <(docker compose ${flags[@]+"${flags[@]}"} config --images \
      | sed -n 's|^flumendata\.local/\([a-z0-9-]*\):.*|\1|p' | sort -u)
    [ "${#targets[@]}" -gt 0 ] || { echo "no locally built image to ensure (docker compose config --images)" >&2; exit 1; }
    scripts/ci/build-plan.sh ensure "${targets[@]}"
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

# Trino CLI inside the container (profiles sql and bi; run `just up sql` or `just up bi` first). Without arguments it
# opens a SQL shell; arguments go to the CLI: just trino --catalog delta --execute "SHOW SCHEMAS"
trino *args: _env
    docker compose --profile sql exec trino trino "$@"

# Prompts twice (hidden input), sets the password of the Superset user `admin` inside the running
# application through Superset's own security manager (the password travels on stdin only: never on a
# command line, never printed), then records it in .env as SUPERSET_ADMIN_PASSWORD with
# `scripts/gen-secrets.sh --set` (atomic, mode 600, a symlinked .env stays one), because the smoke
# tests log in with that value. The change is immediate and needs no restart; open sessions stay
# valid. Allowed: 12 or more printable characters, no spaces and none of $ # ' " \ and the backtick
# (they are special in .env files and Compose). The same can be done in the Superset UI (menu
# "Settings", top right, then "Info" under "User", "Reset my password"), but then .env keeps the
# old value: update it by hand.
# Choose or change the Superset admin password (hidden prompt; Superset must be running).
superset-password: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    docker compose --profile bi ps --status running --services | grep -qx superset \
      || { echo "Superset is not running: start it with 'just up bi' first." >&2; exit 1; }
    p1="$(just _ask-password "Superset admin")"
    printf '%s\n' "$p1" | docker compose --profile bi exec -T superset python /opt/flumendata/set-password.py
    # --set writes .env atomically and fails (non-zero) if it cannot: the smoke tests read it.
    printf '%s\n' "$p1" | scripts/gen-secrets.sh --set SUPERSET_ADMIN_PASSWORD
    unset p1
    host="$(sed -n 's/^PUBLIC_HOST=//p' .env | tail -n 1)"; host="${host:-localhost}"
    port="$(sed -n 's/^SUPERSET_PORT=//p' .env | tail -n 1)"; port="${port:-8088}"
    . scripts/env-setting.sh
    if gateway_mode; then url="$(gateway_url /superset/)"; else url="http://$host:$port/"; fi
    echo "Superset admin password changed: $url (user admin)"

# Prompts twice (hidden input), sets the password of the Airflow user `admin` in the metadata database with
# the FAB security manager (the password travels on stdin only: never on a command line, never printed;
# the database stores a salted scrypt hash), then records it in .env as AIRFLOW_ADMIN_PASSWORD with
# `scripts/gen-secrets.sh --set` (atomic, mode 600, a symlinked .env stays one), because the smoke tests
# log in with that value. It runs in a short-lived container of the airflow-init service, so it needs only
# PostgreSQL (the core), not the running `airflow` service. The new password works at once. Tokens and browser
# sessions issued before the change end within about 2 seconds, not at once (tested in task 3.1 with this recipe's
# script: the api-server caches a user for `[fab] cache_ttl` = 1 s and checks the token's generation against the
# cached user). Allowed: 12 or more printable characters, no spaces and none of $ # ' " \ and the backtick
# (they are special in .env files and Compose). The same can be done in the Airflow UI (user menu,
# "Reset my password"), but then .env keeps the old value: update it by hand.
# Choose or change the Airflow admin password (hidden prompt; PostgreSQL must be running).
airflow-password: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    docker compose ps --status running --services | grep -qx postgres \
      || { echo "PostgreSQL is not running: start the stack with 'just up orchestration' first." >&2; exit 1; }
    scripts/ci/build-plan.sh ensure airflow
    p1="$(just _ask-password "Airflow admin")"
    printf '%s\n' "$p1" | docker compose --profile orchestration run --rm --no-deps -T --entrypoint python \
      airflow-init /opt/flumendata/set-password.py
    # --set writes .env atomically and fails (non-zero) if it cannot: the smoke tests read it.
    printf '%s\n' "$p1" | scripts/gen-secrets.sh --set AIRFLOW_ADMIN_PASSWORD
    unset p1
    host="$(sed -n 's/^PUBLIC_HOST=//p' .env | tail -n 1)"; host="${host:-localhost}"
    port="$(sed -n 's/^AIRFLOW_PORT=//p' .env | tail -n 1)"; port="${port:-8085}"
    . scripts/env-setting.sh
    if gateway_mode; then url="$(gateway_url /airflow/)"; else url="http://$host:$port/"; fi
    echo "Airflow admin password changed: $url (user admin)"

# Start Spark worker 2 (profile "scale"); needs about 4.5 GB more memory.
scale-on: _env
    scripts/check-pins.sh
    docker compose --profile scale up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" spark-worker-2

# Stop and remove Spark worker 2.
scale-off: _env
    docker compose --profile scale rm -sf spark-worker-2

# Turns the gateway MODE on: writes `gateway` into COMPOSE_PROFILES and COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml
# into .env (atomic, mode 600), so that `just up` and a plain `docker compose up` start Caddy and run Superset and Airflow
# without a published port (they are reached through https://<PUBLIC_HOST>:<GATEWAY_PORT>/superset/ and /airflow/). It does
# not start anything: run `just up` next (which recreates what changed). The gateway needs `just init` (its secrets).
# Turn the gateway mode on (profile gateway + the mode file in .env).
gateway-on: _env
    scripts/gateway-mode.sh on "{{ marker }}"

# Turns the gateway mode off: removes `gateway` from COMPOSE_PROFILES and COMPOSE_FILE from .env, and removes the caddy
# container (nothing listens on GATEWAY_BIND_ADDRESS afterwards). Superset and Airflow get their published ports back
# (BIND_ADDRESS) at the next `just up`; the running containers are not touched until then. The Caddy data (the internal CA)
# is kept in DATA_DIR/gateway, so turning the mode on again keeps the same root certificate.
# Turn the gateway mode off (and remove the caddy container).
gateway-off: _env
    scripts/gateway-mode.sh off

# Exports the PUBLIC root certificate of the gateway's CA (the file clients must trust once) to DATA_DIR/gateway/flumendata-root.crt and prints
# its path, subject, expiry and SHA-256 fingerprint: compare the fingerprint on the client before you trust it. The private
# key stays in DATA_DIR/gateway/caddy/pki (mode 600) and is never printed. Needs the gateway to have started once.
# Export the gateway's root certificate and its fingerprint.
gateway-ca: _env
    scripts/gateway-mode.sh ca

# Prints the addresses of the stack for the current mode (the profiles you run decide which of them answer).
# Show the URLs of the stack.
urls: _env
    #!/usr/bin/env bash
    set -euo pipefail
    . scripts/env-setting.sh
    host="$(setting PUBLIC_HOST)"; host="${host:-localhost}"
    p() { local v; v="$(setting "$1")"; printf '%s' "${v:-$2}"; }
    if gateway_mode; then
      g="$(p GATEWAY_PORT 8443)"
      echo "Gateway mode (TLS; the root certificate: just gateway-ca). On $(p GATEWAY_BIND_ADDRESS 127.0.0.1):"
      echo "  https://$host:$g/                   the list of the UIs"
      echo "  https://$host:$g/spark/             Spark master UI       (gateway user $(p GATEWAY_USER flumen))"
      echo "  https://$host:$g/history/           Spark History Server  (gateway user)"
      echo "  https://$host:$(p GATEWAY_JUPYTER_PORT 8447)/                  JupyterLab (own port)  (JUPYTER_PASSWORD)"
      echo "  https://$host:$g/superset/          Superset (bi)         (admin)"
      echo "  https://$host:$g/airflow/           Airflow (orchestration) (admin)"
      echo "  https://$host:$(p GATEWAY_TRINO_PORT 8444)/                  Trino (sql, bi)       (gateway user)"
      echo "  https://$host:$(p GATEWAY_CONSOLE_PORT 8446)/rustfs/console/index.html   RustFS console"
      echo "  https://$host:$(p GATEWAY_S3_PORT 8445)/                  S3 API"
      echo "  sc://$host:$g/;use_ssl=true;token=<SPARK_CONNECT_GATEWAY_TOKEN>   Spark Connect"
      echo "Direct, on this computer (BIND_ADDRESS $(p BIND_ADDRESS 127.0.0.1), LOCAL_BIND_ADDRESS $(p LOCAL_BIND_ADDRESS 127.0.0.1)):"
      echo "  http://localhost:$(p JUPYTER_PORT 8888)/   http://localhost:$(p RUSTFS_CONSOLE_PORT 9001)/   sc://localhost:$(p SPARK_CONNECT_PORT 15002)"
    else
      echo "Plain HTTP (BIND_ADDRESS $(p BIND_ADDRESS 127.0.0.1), LOCAL_BIND_ADDRESS $(p LOCAL_BIND_ADDRESS 127.0.0.1)); for TLS and the LAN: just gateway-on"
      echo "  http://$host:$(p JUPYTER_PORT 8888)/             JupyterLab"
      echo "  http://$host:$(p RUSTFS_CONSOLE_PORT 9001)/             RustFS console   (S3 API :$(p RUSTFS_API_PORT 9000))"
      echo "  http://$host:$(p SUPERSET_PORT 8088)/             Superset (bi)"
      echo "  http://$host:$(p AIRFLOW_PORT 8085)/             Airflow (orchestration)"
      echo "  http://localhost:$(p SPARK_MASTER_UI_PORT 8080)/            Spark master UI"
      echo "  http://localhost:$(p SPARK_HISTORY_PORT 18080)/           Spark History Server"
      echo "  http://localhost:$(p TRINO_PORT 8082)/             Trino (sql, bi)"
      echo "  sc://localhost:$(p SPARK_CONNECT_PORT 15002)             Spark Connect"
    fi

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

# Runs one Airflow DAG to the end (needs `just up orchestration`): unpauses it if it is paused, triggers a run,
# waits, prints each task state and the result, and pauses it again. One process (images/airflow/dag_run.py,
# in a one-off container of the airflow-init service, which has the admin password of .env): the `airflow` CLI
# would cost about 146 MiB per call inside the 1.5 GiB of the service. Options go to the script: --timeout <seconds>
# (default 3600). Exit status: 0 the run succeeded (a task that the DAG itself skipped next to tasks that
# succeeded is not a failure: the benchmark DAG skips the runner of the scenario that has no container); 1 a task
# failed (the tail of its log is printed); 3 nothing failed but EVERY task was SKIPPED (the DAG did not do its work:
# for example example_benchmark_trigger before `just bench-create`); 2 the recipe could not do its job (unknown DAG, import error, login error, timeout).
#   just dag-run example_pyspark_job
dag-run dag_id *args: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    docker compose --profile orchestration ps --status running --services | grep -qx airflow \
      || { echo "Airflow is not running: start it with 'just up orchestration' first." >&2; exit 1; }
    scripts/ci/build-plan.sh ensure airflow
    docker compose --profile orchestration run --rm --no-deps -T --entrypoint python airflow-init -u /opt/flumendata/dag_run.py "$@"

# Creates the benchmark runner container of a scenario WITHOUT starting it: the benchmark DAG starts it, because
# Airflow does not create containers. Arguments: the round (a file of bench/rounds, default full-sf1) and the
# scenario (4x4: service bench-runner, 4 CPUs and 4 GiB; 4x8: service bench-runner-2, 4 CPUs and 8 GiB). The round
# is the container's command, so a different round or scenario replaces the container. Run it after `just up
# orchestration`, and again after every `just down` (which removes it). If the container exists and its image,
# round or configuration changed, it is replaced; one that is up to date is left alone; one that is running is
# never touched (stop it first). The runner of the OTHER scenario is removed, so the DAG runs exactly one. The
# DAG's round only works when the live Spark cluster and Trino are at the scenario's budget (`just bench-scenario`).
#   just bench-create smoke 4x4
bench-create round="full-sf1" scenario="4x4": _env
    #!/usr/bin/env bash
    set -euo pipefail
    round="$1"; scenario="${2:-4x4}"
    . scripts/bench-env.sh
    svc="$(bench_service "$scenario")"; other="$(bench_other_service "$scenario")"
    bench_round_exists "$round"
    bench_require_rustfs "$round"
    scripts/check-pins.sh
    scripts/ci/build-plan.sh ensure bench
    if [ -n "$(docker compose --profile bench ps -q --status running bench-runner bench-runner-2)" ]; then
      echo "A benchmark runner is running: wait for the round to end, or stop it, then run this again." >&2
      exit 1
    fi
    bench_build_info
    export BENCH_ROUND="$round"
    docker compose --profile bench rm -sf "$other" >/dev/null 2>&1 || true
    before="$(docker compose --profile bench ps -a -q "$svc")"
    docker compose --profile bench create "$svc"
    after="$(docker compose --profile bench ps -a -q "$svc")"
    if [ "$before" = "$after" ]; then echo "$svc: already up to date (round $round, scenario $scenario)"; else echo "$svc: created (round $round, scenario $scenario)"; fi

# Applies a benchmark scenario to the running stack: Spark driver + workers, Trino and RustFS get the budget of
# the scenario (4x4 or 4x8, a TOTAL given to every engine; scripts/bench-scenario.sh has the numbers). Needs the core
# and the sql profile (`just up sql`). The services are recreated with the scenario's settings through shell
# variables of this call only, never .env; `just up` puts every default back. 4x8 needs a host with 24 GB of memory.
bench-scenario scenario: _env
    scripts/bench-scenario.sh "$1"

# Runs a benchmark round WITHOUT Airflow: the same code and the same round file as the DAG (same rows apart from
# times), in a container with the scenario's limits (`docker compose run`), then loads the rows into the Delta table
# bench.results (the loader that the DAG runs as its third task). Arguments: the round (default full-sf1) and the
# scenario (default 4x4). Needs `just up sql`, the data (`just bench-data 1`) and, for a round with Spark or Trino
# in it, `just bench-scenario <scenario>`: the runner REFUSES a round whose servers do not match. Exit status:
#   0  the round ran and its rows are in the table
#   1  an answer was invalid or an engine had no good result (the rows ARE in the table)
#   2  refused (by the runner or by this recipe: a runner is running, Spark Connect is not healthy, RustFS is not at
#      2 GiB, the pin check or the image build failed)
#   3  the round file is wrong
#   4  the round ran, but its rows were not all loaded (see the 'load:' lines; run `just bench-load` again)
# Outside this contract (exit 1): a missing .env (the `_env` dependency) and just's own argument errors.
#   just bench smoke 4x4
bench round="full-sf1" scenario="4x4": _env
    #!/usr/bin/env bash
    set -euo pipefail
    round="$1"; scenario="${2:-4x4}"
    . scripts/bench-env.sh
    svc="$(bench_service "$scenario")"
    bench_round_exists "$round"
    bench_require_rustfs "$round"
    scripts/check-pins.sh || exit 2
    scripts/ci/build-plan.sh ensure bench || exit 2
    if [ -n "$(docker compose --profile bench ps -q --status running bench-runner bench-runner-2)" ]; then
      echo "A benchmark runner is running (a round of the DAG): wait for it to end." >&2
      exit 2
    fi
    [ "$(docker compose --profile '*' ps --status running --format '{{ "{{.Health}}" }}' spark-connect)" = healthy ] \
      || { echo "Spark Connect is not running and healthy: run 'just up' first." >&2; exit 2; }
    bench_build_info
    rc=0
    docker compose --profile bench run --rm --no-deps -T "$svc" round "$round" --scenario "$scenario" || rc=$?
    # Whatever the round wrote is loaded (a round that was refused wrote nothing; the loader is idempotent). The
    # loader's own exit codes (1 a round skipped, 2 it failed) would collide with the runner's: this recipe says 4.
    if [ "$rc" -le 1 ]; then
      docker compose --profile bench run --rm --no-deps -T bench-load \
        || { echo "bench: the round ended with exit $rc but its results were not all loaded (see the 'load:' lines above); run 'just bench-load' again" >&2; exit 4; }
    fi
    exit "$rc"

# Loads the result rows of the results volume into the Delta table bench.results (idempotent: running it again
# changes nothing). `just bench` does it after its round; the DAG does it as its third task. Exit status: 0 loaded,
# 1 a round was skipped (named in the log), 2 the loader, the pin check or the image build failed. Exit 1 outside
# this contract: a missing .env and just's own argument errors.
bench-load: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh || exit 2
    scripts/ci/build-plan.sh ensure bench || exit 2
    docker compose --profile bench run --rm --no-deps -T bench-load

# Writes the Delta table bench.results as CSV to $DATA_DIR/bench/results/results-<UTC time>.csv (under DATA_DIR,
# default ./data, which git ignores) and prints the path. The file is written by this recipe from the stdout of the
# loader container: no container has a writable host directory. DATA_DIR is read the way Compose reads it.
bench-export: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    scripts/ci/build-plan.sh ensure bench
    . scripts/env-setting.sh
    d="$(setting DATA_DIR)"; d="${d:-./data}"
    mkdir -p "$d/bench/results"
    out="$d/bench/results/results-$(date -u +%Y%m%dT%H%M%SZ).csv"
    docker compose --profile bench run --rm --no-deps -T bench-load export > "$out.tmp"
    mv "$out.tmp" "$out"
    echo "$out ($(($(wc -l < "$out") - 1)) rows)"

# Deletes every benchmark result: removes the bench-results volume (the round files the loader reads; the loader reads
# every round of the volume, so dropping only the table would bring the rows back) and drops the Delta table
# bench.results (through Spark Connect). The volume goes FIRST: if it cannot be removed, the table is still there and
# nothing is half-deleted. Every container that references the volume (the runners, the airflow service that mounts it
# read-only, stopped ones, one-off `compose run` containers) is listed before the question, and removed after it when it
# belongs to this compose project (`just up ...` brings the services back); one that does not belong to it stops the
# recipe. The data (bench-data, RustFS), the TPC-H tables and the CSV exports under $DATA_DIR/bench/results/ are kept.
# Asks you to type `bench-reset` to confirm. Flags: --yes skips the question (for scripts), --dry-run says what would
# happen and changes nothing.
bench-reset *flags: _env
    #!/usr/bin/env bash
    set -euo pipefail
    yes=0; dry=0
    for f in "$@"; do
      case "$f" in
        --yes) yes=1 ;;
        --dry-run) dry=1 ;;
        *) echo "unknown flag: $f (use --yes, --dry-run)" >&2; exit 2 ;;
      esac
    done
    project="$(sed -n 's/^name:[[:space:]]*//p' compose.yaml | head -n 1)"
    project="${project:-flumendata}"
    volumes="$(docker volume ls -q --filter "label=com.docker.compose.project=${project}" --filter label=com.docker.compose.volume=bench-results)"
    # id, name, project and service of every container (running or not) that references one of the volumes
    containers=""
    list=""
    foreign=0
    while IFS= read -r volume; do
      [ -n "$volume" ] || continue
      while IFS=$'\t' read -r id name owner service; do
        [ -n "$id" ] || continue
        case "$containers" in *"$id"*) continue ;; esac
        containers="${containers}${id} ${name}"$'\n'
        if [ "$owner" = "$project" ]; then
          list="${list}  container: ${name} (service ${service:-none}, project ${owner})"$'\n'
        else
          list="${list}  container: ${name} (NOT of project ${project}: ${owner:-no project})"$'\n'
          foreign=1
        fi
      done < <(docker ps -a --filter "volume=${volume}" --format '{{ "{{.ID}}\t{{.Names}}\t{{.Label \"com.docker.compose.project\"}}\t{{.Label \"com.docker.compose.service\"}}" }}')
    done <<<"$volumes"
    echo "This deletes ALL benchmark results:"
    echo "  the volume(s): ${volumes:-none}"
    echo "  the Delta table bench.results (through Spark Connect), dropped after the volume"
    echo "  the containers that reference the volume (removed first; \`just up ...\` brings the services back):"
    if [ -n "$list" ]; then printf '%s' "$list"; else echo "  none"; fi
    echo "  kept: the data, the TPC-H tables and the CSV exports under \$DATA_DIR/bench/results/"
    if [ "$foreign" -eq 1 ]; then
      echo "bench-reset: a container outside the ${project} project uses the volume; remove it yourself first." >&2
      exit 1
    fi
    if [ "$dry" -eq 1 ]; then echo "--dry-run: nothing was changed."; exit 0; fi
    if [ "$yes" -ne 1 ]; then
      read -r -p "Type bench-reset to confirm: " answer
      [ "$answer" = bench-reset ] || { echo "Aborted."; exit 1; }
    fi
    [ "$(docker compose --profile '*' ps --status running --format '{{ "{{.Health}}" }}' spark-connect)" = healthy ] \
      || { echo "Spark Connect is not running and healthy: run 'just up' first." >&2; exit 1; }
    scripts/check-pins.sh
    scripts/ci/build-plan.sh ensure bench
    while IFS=' ' read -r id name; do
      [ -z "$id" ] || docker rm -f "$id" >/dev/null
    done <<<"$containers"
    # The volume first: when it cannot be removed the table is still in place.
    while IFS= read -r volume; do
      [ -z "$volume" ] || docker volume rm "$volume" >/dev/null
    done <<<"$volumes"
    docker compose --profile bench run --rm --no-deps -T bench-load reset
    # `compose run` declared the (empty) volume again; the next round or load creates what it needs.
    while IFS= read -r volume; do
      [ -z "$volume" ] || docker volume rm "$volume" >/dev/null 2>&1 || true
    done <<<"$volumes"
    echo "bench-reset: done. The next round creates the table and the volume again."

# Generates the TPC-H data of the engine lab at scale factor 1 (the default) or 10 (about 10 GB of files
# in all: the staging volume and the copy in RustFS; minutes on an NVMe disk) and makes it the one input of every engine: the Parquet files in the volume
# `bench-data` (/data/tpch/sf<N>/<table>/ and manifest.sha256), the same files in s3://bench/tpch/sf<N>/, and
# the external tables bench_tpch_sf<N>.<table> in the metastore (Spark and Trino read them). Needs `just up`
# (RustFS and Spark Connect healthy). Deterministic and idempotent: running it again regenerates the files and
# says whether the manifest (the sha256 of every file) is the same as before; anything but 1 or 10 is refused.
# Never run it during a benchmark round (it shares the cores and the disk).
bench-data sf="1": _env
    #!/usr/bin/env bash
    set -euo pipefail
    sf="$1"
    case "$sf" in
      1|10) ;;
      *) echo "bench-data: the scale factor must be 1 or 10 (got '$sf')" >&2; exit 2 ;;
    esac
    just _conf_perms
    scripts/check-pins.sh
    [ "$(docker compose --profile '*' ps --status running --format '{{ "{{.Health}}" }}' spark-connect)" = healthy ] \
      || { echo "Spark Connect is not running and healthy: run 'just up' first." >&2; exit 1; }
    [ "$(docker compose --profile '*' ps --status running --format '{{ "{{.Health}}" }}' rustfs)" = healthy ] \
      || { echo "RustFS is not running and healthy: run 'just up' first." >&2; exit 1; }
    scripts/ci/build-plan.sh ensure bench
    docker compose --profile bench run --rm --no-deps bench-datagen "$sf"

# Private helper of the password recipes: prompts twice (hidden input; the prompts go to stderr) for
# "New $1 password", applies the rules (12 or more printable characters, no spaces, none of
# $ # ' " \ and the backtick: they are special in .env files and Compose) and prints the password
# on stdout, for the caller to capture. Nothing is echoed; exits non-zero when refused.
[private]
_ask-password label min='12':
    #!/usr/bin/env bash
    set -euo pipefail
    min="${2:-12}"
    IFS= read -r -s -p "New $1 password ($min or more characters): " p1; echo >&2
    IFS= read -r -s -p "Repeat the password: " p2; echo >&2
    [ -n "$p1" ] || { echo "An empty password is refused." >&2; exit 1; }
    [ "$p1" = "$p2" ] || { echo "The two entries differ; nothing changed." >&2; exit 1; }
    if [ "${#p1}" -lt "$min" ] || [[ ! "$p1" =~ ^[[:graph:]]+$ ]] || [[ "$p1" == *['$#'\''"\`']* ]]; then
      echo "Refused: use $min or more printable characters, no spaces and none of  \$ # ' \" \\ \`" >&2
      exit 1
    fi
    printf '%s\n' "$p1"

# Prompts twice (hidden input) and writes JUPYTER_PASSWORD to .env with `scripts/gen-secrets.sh --set`
# (atomic, mode 600, a symlinked .env stays one). If jupyterlab is running it is recreated (and only
# it): the old password stops working at once and open sessions end. The password is never echoed
# or put on a command line. Allowed: 16 or more printable characters, no spaces and none of
# $ # ' " \ and the backtick (they are special in .env files and Compose).
# Choose or change the JupyterLab password (hidden prompt; recreates only jupyterlab).
jupyter-password: _env
    #!/usr/bin/env bash
    set -euo pipefail
    scripts/check-pins.sh
    p1="$(just _ask-password JupyterLab 16)"
    printf '%s\n' "$p1" | scripts/gen-secrets.sh --set JUPYTER_PASSWORD
    unset p1
    host="$(sed -n 's/^PUBLIC_HOST=//p' .env | tail -n 1)"; host="${host:-localhost}"
    port="$(sed -n 's/^JUPYTER_PORT=//p' .env | tail -n 1)"; port="${port:-8888}"
    . scripts/env-setting.sh
    if gateway_mode; then url="$(gateway_url / GATEWAY_JUPYTER_PORT 8447)"; else url="http://$host:$port/"; fi
    if docker compose ps --status running --services | grep -qx jupyterlab; then
      docker compose up -d --force-recreate --no-deps --wait --wait-timeout "${WAIT_TIMEOUT:-300}" jupyterlab
      echo "JupyterLab restarted with the new password: $url"
    else
      echo "JupyterLab is not running: the new password applies at the next 'just up' ($url)."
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
    # A service that is restarting (a crash loop) is expected too: left out, its module would skip as "profile
    # off" and the run would pass over a broken service. `running` above stays the Spark worker list.
    present="$(docker compose --profile '*' ps --status running --status restarting --services)"
    [ -n "$present" ] || { echo "No service is running or restarting: run 'just up' first." >&2; exit 1; }
    services="$(printf '%s\n' "$present" | sort | paste -sd, -)" || true
    [ -n "$workers" ] || { echo "No Spark worker is running: run 'just up' (or 'just up scale') first." >&2; exit 1; }
    # Built only when the local image is not current; the tests image is built locally
    # (pull_policy: never).
    scripts/ci/build-plan.sh ensure tests
    echo "Running workers: $workers"
    rc=0
    # Mirrored by hand in docs/getting-started/installation.md (offline option 2, Compose-only
    # fallback), which hard condition H7 cites as the Compose equivalent: keep them in step.
    TEST_EXPECTED_WORKERS="$workers" TEST_RUNNING_SERVICES="$services" docker compose --profile test run --rm --no-deps tests pytest "$@" || rc=$?
    # The gateway (profile gateway): its tests run from a probe on the `edge` network only, which has a route to Caddy and to
    # nothing else (the way a computer on the LAN has none), with the PUBLIC root certificate of the gateway's CA; then
    # the live check of the host's port bindings. A selection that leaves none of its tests is not a failure.
    if printf '%s\n' "$present" | grep -qx caddy; then scripts/gateway-probe.sh "$services" "$@" || rc=$?; fi
    # The metastore log is checked even when a test failed: it explains some failures.
    scripts/ci/check-hms-log.sh || rc=$?
    # Airflow (profile orchestration): its container log must hold no credential (nothing in a test reads
    # that log, so the check is here, like the Hive Metastore one).
    if printf '%s\n' "$present" | grep -qx airflow; then scripts/ci/check-airflow-log.sh || rc=$?; fi
    exit "$rc"

# Remove containers and networks; data is kept. Asks first (skip with --yes).
#   just clean --data   ALSO deletes EVERY named volume of the project (PostgreSQL,
#                       benchmark results and data, Airflow logs, ...: the prompt
#                       lists them) and the FlumenData directories under DATA_DIR
#                       (RustFS objects AND your own JupyterLab notebooks in
#                       DATA_DIR/notebooks). Needs the marker written by
#                       `just init`, and you must type the full path of DATA_DIR
#                       to confirm. Not skippable.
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
      . scripts/env-setting.sh
      # The prompt lists the volumes of the project named in compose.yaml, and `down -v` acts on the project Compose uses:
      # a COMPOSE_PROJECT_NAME that renames it would make them differ (the same rule as scripts/check-pins.sh).
      project="$(sed -n 's/^name:[[:space:]]*//p' compose.yaml | head -n 1)"; project="${project:-flumendata}"
      cpn="$(setting COMPOSE_PROJECT_NAME)"
      if [ -n "$cpn" ] && [ "$cpn" != "$project" ]; then
        echo "Refusing: COMPOSE_PROJECT_NAME must be unset or equal to the name of compose.yaml ($project): the project name is fixed." >&2
        exit 1
      fi
      raw="$(setting DATA_DIR)"; raw="${raw:-./data}"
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
      # `down -v` deletes EVERY named volume of the project, not only PostgreSQL's: the prompt lists the ones that exist
      # (benchmark results and data, Airflow logs, Spark work directories, ...), because some cannot be rebuilt.
      project="$(sed -n 's/^name:[[:space:]]*//p' compose.yaml | head -n 1)"; project="${project:-flumendata}"
      volumes="$(docker volume ls -q --filter "label=com.docker.compose.project=${project}" | sort)"
      echo "This removes ALL FlumenData containers and networks, and deletes for good:"
      if [ -n "$volumes" ]; then
        echo "  the named Docker volumes of the project (the PostgreSQL databases, among them):"
        while IFS= read -r volume; do echo "    volume $volume"; done <<<"$volumes"
      else
        echo "  (no named Docker volume of the project exists)"
      fi
      echo "  the directories under DATA_DIR (RustFS objects and your JupyterLab notebooks):"
      for sub in {{ owned_dirs }}; do echo "    $d/$sub"; done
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
      echo "Deleted the named volumes of the project and the FlumenData directories under $d"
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

# Scan the built images with the pinned Trivy (needs `just build`); default: the bake default group and the Caddy image.
scan *images:
    scripts/ci/scan.sh "$@"

# Report (never fail) the HIGH and CRITICAL findings of PostgreSQL, RustFS, Trino and the socket proxy; pulls them by digest.
scan-upstream:
    scripts/ci/scan-upstream.sh

# bootstrap-host.sh function tests in clean distro containers.
test-bootstrap *images:
    scripts/ci/test-bootstrap-host.sh "$@"
