#!/usr/bin/env bash
# Tests of scripts/check-pins.sh (security guards on .env and the process environment).
# Runs in a temporary copy of the repository with a stub `docker`, so it needs neither
# Docker nor a stack. Every way of writing a setting that Compose accepts is tried as a
# bypass: an appended second definition (Compose uses the LAST one), "export KEY=",
# leading whitespace and "KEY: value".
#
# The resolved-config cases use the real `docker compose config` and are skipped, with a
# notice, where Docker Compose is not available.
#
# Usage: scripts/ci/test-check-pins.sh   (exit 1 on any failed case)
#
# The cases write literal ${...} text (compose and .env syntax) in single quotes on purpose.
# shellcheck disable=SC2016
set -uo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
set +e # lib.sh enables errexit; the cases below expect failing commands

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/scripts" "$work/compose" "$work/bin"
# CHECK_PINS_SCRIPT lets the suite run against another version of the script (for
# example `git show HEAD:scripts/check-pins.sh`) to prove it catches the old bypasses.
cp "${CHECK_PINS_SCRIPT:-$REPO_ROOT/scripts/check-pins.sh}" "$work/scripts/check-pins.sh"
cp "$REPO_ROOT/scripts/env-setting.sh" "$work/scripts/env-setting.sh"
cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$work/"
cp "$REPO_ROOT"/compose/*.yaml "$work/compose/"
# Stub for the text-layer cases: `config --images` prints no image, and `config --format yaml`
# prints a fixed, safe resolved configuration (so the resolved-config layer has input).
cat >"$work/fixture.yaml" <<'EOF'
services:
  postgres:
    cap_drop:
      - ALL
    image: x
    security_opt:
      - no-new-privileges:true
  rustfs:
    cap_drop:
      - ALL
    environment:
      RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS: http://localhost:9001
      RUSTFS_CORS_ALLOWED_ORIGINS: http://localhost:9001
    ports:
      - mode: ingress
        host_ip: 127.0.0.1
        target: 9000
        published: "9000"
        protocol: tcp
    security_opt:
      - no-new-privileges:true
  spark-connect:
    cap_drop:
      - ALL
    ports:
      - mode: ingress
        host_ip: 127.0.0.1
        target: 15002
        published: "15002"
        protocol: tcp
    security_opt:
      - no-new-privileges:true
  spark-worker-1:
    cap_drop:
      - ALL
    image: flumendata.local/spark:x
    security_opt:
      - no-new-privileges:true
networks:
  default:
    name: x
EOF
cat >"$work/bin/docker" <<EOF
#!/bin/sh
case "\$*" in
  *--images*) exit 0 ;;
  *"--format yaml"*) cat "$work/fixture.yaml" ;;
esac
exit 0
EOF
chmod +x "$work/bin/docker" "$work/scripts/check-pins.sh"

failures=0
cases_run=0
skipped=0
# case_ <name> <expected: pass|fail> <.env content, printf format> [VAR=value for the process]
case_() {
  local name="$1" want="$2" content="$3"; shift 3
  # shellcheck disable=SC2059  # the case list passes printf escapes (\n, \t) on purpose
  printf "$content" >"$work/.env"
  local out rc
  out="$(cd "$work" && env -i PATH="$work/bin:/usr/bin:/bin" "$@" bash scripts/check-pins.sh 2>&1)"; rc=$?
  if { [ "$want" = pass ] && [ "$rc" -eq 0 ]; } || { [ "$want" = fail ] && [ "$rc" -ne 0 ]; }; then
    printf '  ok    %s\n' "$name"
  else
    printf '  FAIL  %s (expected %s, exit %s)\n' "$name" "$want" "$rc"
    printf '%s\n' "$out" | sed 's/^/        /'
    failures=$((failures + 1))
  fi
}

echo "== positive cases"
case_ "loopback addresses and explicit CORS" pass 'LOCAL_BIND_ADDRESS=127.0.0.1\nBIND_ADDRESS=127.0.0.1\nRUSTFS_CORS_ORIGINS=http://localhost:9001\n'
case_ "IPv6 loopback" pass 'LOCAL_BIND_ADDRESS=::1\n'
case_ "other 127/8 address" pass 'LOCAL_BIND_ADDRESS=127.0.0.2\n'
case_ "quoted loopback" pass 'LOCAL_BIND_ADDRESS="127.0.0.1"\n'
case_ "export prefix with a loopback value" pass 'export LOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "leading space with a loopback value" pass ' LOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "trailing comment on an unquoted value" pass 'LOCAL_BIND_ADDRESS=127.0.0.1 # local only\n'
case_ "LAN BIND_ADDRESS is allowed (services with authentication)" pass 'BIND_ADDRESS=192.168.1.10\nLOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "unset settings (defaults are loopback)" pass 'SOMETHING_ELSE=1\n'

echo "== negative cases: the guard must not be bypassable"
case_ "LOCAL_BIND_ADDRESS=0.0.0.0" fail 'LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "LOCAL_BIND_ADDRESS on a LAN address" fail 'LOCAL_BIND_ADDRESS=192.168.1.10\n'
case_ "appended second definition (Compose uses the last)" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nLOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "second definition also loopback (defined twice)" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nLOCAL_BIND_ADDRESS=127.0.0.1\n'
case_ "export KEY= form" fail 'export LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "leading space form" fail ' LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "leading tab form" fail '\tLOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "KEY: value form" fail 'LOCAL_BIND_ADDRESS: 0.0.0.0\n'
case_ "quoted wildcard" fail 'LOCAL_BIND_ADDRESS="0.0.0.0"\n'
case_ "loopback first, export wildcard last" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\nexport LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "process environment wildcard beats a loopback .env" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\n' LOCAL_BIND_ADDRESS=0.0.0.0
case_ "RUSTFS_CORS_ORIGINS=*" fail 'RUSTFS_CORS_ORIGINS=*\n'
case_ "CORS wildcard in a list" fail 'RUSTFS_CORS_ORIGINS=http://localhost:9001,*\n'
case_ "CORS appended second definition" fail 'RUSTFS_CORS_ORIGINS=http://localhost:9001\nRUSTFS_CORS_ORIGINS=*\n'
case_ "CORS export form" fail 'export RUSTFS_CORS_ORIGINS=*\n'
case_ "CORS leading space form" fail ' RUSTFS_CORS_ORIGINS=*\n'
case_ "BIND_ADDRESS defined twice" fail 'BIND_ADDRESS=127.0.0.1\nBIND_ADDRESS=0.0.0.0\n'
case_ "BIND_ADDRESS export duplicate" fail 'BIND_ADDRESS=127.0.0.1\nexport BIND_ADDRESS=0.0.0.0\n'
case_ "a versions.env key in .env" fail 'HIVE_VERSION=9.9.9\n'
case_ "a versions.env key in .env, export form" fail 'export SPARK_VERSION=9.9.9\n'

# A versions.env key that the compose files interpolate, set in the process environment.
# The single quotes are intended: the pattern matches a literal "${".
# shellcheck disable=SC2016
used_key="$(cat "$work"/compose.yaml "$work"/compose/*.yaml | grep -o '\${[A-Z][A-Z0-9_]*' | sed 's/^\${//' | sort -u \
  | grep -Fx -f <(sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p' "$work/versions.env") | head -n 1 || true)"
if [ -n "$used_key" ]; then
  case_ "process environment overrides $used_key" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\n' "$used_key=x"
else
  echo "  note  no compose file interpolates a versions.env key yet; the process-environment case is skipped"
fi

echo "== residual bypass forms (text layer)"
case_ "UTF-8 BOM before LOCAL_BIND_ADDRESS=0.0.0.0 on line 1" fail '\xEF\xBB\xBFLOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "non-breaking space before the key" fail '\xC2\xA0LOCAL_BIND_ADDRESS=0.0.0.0\n'
case_ "PUBLIC_HOST=* with CORS unset" fail 'PUBLIC_HOST=*\n'
case_ "PUBLIC_HOST defined twice" fail 'PUBLIC_HOST=localhost\nPUBLIC_HOST=example.lan\n'
cp "$work/versions.env" "$work/versions.env.orig"
printf 'LOCAL_BIND_ADDRESS=0.0.0.0\n' >>"$work/versions.env"
case_ "a guarded key written into versions.env" fail 'LOCAL_BIND_ADDRESS=127.0.0.1\n'
cp "$work/versions.env.orig" "$work/versions.env"

# ---- resolved-config layer, with the REAL `docker compose config` ----------------------------
echo "== resolved configuration (real docker compose config)"
if ! docker compose version >/dev/null 2>&1; then
  echo "  note  docker compose is not available here: the resolved-config cases are SKIPPED"
  echo "  bench section: NOT RUN (the cases need the real docker compose)"
  if [ -n "${CI:-}" ]; then
    echo "  FAIL  docker compose is missing in CI: the resolved-config and bench cases did not run"
    failures=$((failures + 1))
  fi
else
  real="$(mktemp -d)"
  trap 'rm -rf "$work" "$real"' EXIT
  dockerdir="$(dirname "$(command -v docker)")"
  mkdir -p "$real/scripts"
  cp "${CHECK_PINS_SCRIPT:-$REPO_ROOT/scripts/check-pins.sh}" "$real/scripts/check-pins.sh"
  cp "$REPO_ROOT/scripts/env-setting.sh" "$real/scripts/env-setting.sh"
  cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$REPO_ROOT/.env.example" "$real/"
  # The list of generated secrets (the checks of the benchmark runners compare resolved values against them).
  cp "$REPO_ROOT/scripts/gen-secrets.sh" "$real/scripts/gen-secrets.sh"

  reset_real() { # fresh compose files and a .env made of .env.example with empty secrets filled (each with its own value)
    rm -rf "$real/compose" "$real/conf"
    cp -R "$REPO_ROOT/compose" "$REPO_ROOT/conf" "$real/"
    cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$real/"
    sed 's/^\([A-Z0-9_]*\)=$/\1=x-\1/' "$real/.env.example" >"$real/.env"
    # The two secrets of the gateway have a shape that check-pins validates (token: 32+ letters and digits; password: 24+
    # characters), unlike the placeholder x-<NAME> of the others.
    printf '%s\n' 'GATEWAY_PASSWORD=0123456789abcdef0123456789abcdef' 'SPARK_CONNECT_GATEWAY_TOKEN=fedcba9876543210fedcba9876543210fedcba98' \
      | cat <(grep -v -e '^GATEWAY_PASSWORD=' -e '^SPARK_CONNECT_GATEWAY_TOKEN=' "$real/.env") - >"$real/.env.tmp"
    mv "$real/.env.tmp" "$real/.env"
  }
  set_env() { # set_env KEY=VALUE...: replace or append, in the .env of the temp copy
    local kv k
    for kv in "$@"; do
      k="${kv%%=*}"
      grep -v "^${k}=" "$real/.env" >"$real/.env.tmp"; mv "$real/.env.tmp" "$real/.env"
      printf '%s\n' "$kv" >>"$real/.env"
    done
  }
  real_case() { # real_case <name> <pass|fail> [VAR=value for the process]
    local name="$1" want="$2" out rc; shift 2
    out="$(cd "$real" && env -i PATH="$dockerdir:/usr/bin:/bin" HOME="$HOME" "$@" bash scripts/check-pins.sh 2>&1)"; rc=$?
    cases_run=$((cases_run + 1))
    if { [ "$want" = pass ] && [ "$rc" -eq 0 ]; } || { [ "$want" = fail ] && [ "$rc" -ne 0 ]; }; then
      printf '  ok    %s\n' "$name"
    else
      printf '  FAIL  %s (expected %s, exit %s)\n' "$name" "$want" "$rc"
      printf '%s\n' "$out" | sed 's/^/        /'
      failures=$((failures + 1))
    fi
  }
  # real_refusal <name> <regex> [VAR=value for the process]: check-pins must FAIL and its output must match the regex, so a case
  # cannot pass because something else broke (the output holds names and verdicts only, never values).
  real_refusal() {
    local name="$1" pat="$2" out rc; shift 2
    out="$(cd "$real" && env -i PATH="$dockerdir:/usr/bin:/bin" HOME="$HOME" "$@" bash scripts/check-pins.sh 2>&1)"; rc=$?
    cases_run=$((cases_run + 1))
    if [ "$rc" -ne 0 ] && grep -Eq -- "$pat" <<<"$out"; then
      printf '  ok    %s\n' "$name"
    else
      printf '  FAIL  %s (expected a refusal matching /%s/, exit %s)\n' "$name" "$pat" "$rc"
      printf '%s\n' "$out" | sed 's/^/        /'
      failures=$((failures + 1))
    fi
  }
  # mutate_compose <file> <sed expression> <fixed text that must be present>: skip (return 1)
  # when the compose file no longer contains the line the case rewrites.
  mutate_compose() {
    local file="$real/compose/$1"
    [ "$1" != compose.yaml ] || file="$real/compose.yaml"  # the root file, not a fragment
    if ! grep -qF -- "$3" "$file"; then
      # A case that cannot find its line proves nothing: it FAILS the suite (the compose file drifted from the case).
      printf "  FAIL  %s no longer contains '%s': the case cannot run\n" "$1" "$3"
      failures=$((failures + 1)); skipped=$((skipped + 1)); return 1
    fi
    sed -i "$2" "$file"
  }

  reset_real;                                          real_case "current compose files and .env.example" pass
  reset_real; set_env BIND_ADDRESS=192.168.1.10;       real_case "LAN BIND_ADDRESS for the authenticated RustFS only" pass
  reset_real; set_env STAR='*' RUSTFS_CORS_ORIGINS='${STAR}'
  real_case "CORS origin built from STAR=* in .env (indirection)" fail
  reset_real; set_env RUSTFS_CORS_ORIGINS='${STAR}'
  real_case "CORS origin built from STAR=* in the process environment" fail STAR='*'
  reset_real; set_env PUBLIC_HOST='*'
  real_case "PUBLIC_HOST=* with CORS unset (resolved origin http://*:9001)" fail
  reset_real; set_env LOCAL_BIND_ADDRESS=0.0.0.0
  real_case "LOCAL_BIND_ADDRESS=0.0.0.0 resolved on the Spark endpoints" fail
  reset_real; printf '\xEF\xBB\xBF%s\n' "LOCAL_BIND_ADDRESS=0.0.0.0" | cat - "$real/.env" >"$real/.env.new"; mv "$real/.env.new" "$real/.env"
  real_case "BOM before LOCAL_BIND_ADDRESS=0.0.0.0 on line 1" fail
  reset_real; printf 'LOCAL_BIND_ADDRESS=0.0.0.0\n' >>"$real/versions.env"
  real_case "a guarded key written into versions.env" fail

  connect_line='\${LOCAL_BIND_ADDRESS:-127.0.0.1}:\${SPARK_CONNECT_PORT:-15002}:15002'
  # shellcheck disable=SC2016  # literal ${...} text of the compose file
  connect_text='${LOCAL_BIND_ADDRESS:-127.0.0.1}:${SPARK_CONNECT_PORT:-15002}:15002'
  reset_real; mutate_compose spark.yaml "s|$connect_line|127.0.0.1:15003:15002|" "$connect_text" \
    && real_case "Spark Connect on another loopback port (sanity)" pass
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose spark.yaml "s|$connect_line|\${BIND_ADDRESS}:15002:15002|" "$connect_text" \
    && real_case "no-auth Spark Connect published on BIND_ADDRESS (LAN)" fail
  reset_real; mutate_compose spark.yaml "s|$connect_line|15002:15002|" "$connect_text" \
    && real_case "port published without host_ip (all interfaces)" fail
  reset_real; mutate_compose spark.yaml "s|$connect_line|0.0.0.0:15002:15002|" "$connect_text" \
    && real_case "port published on 0.0.0.0" fail
  reset_real; mutate_compose spark.yaml "s|$connect_line|127.0.0.1:4040:15002|" "$connect_text" \
    && real_case "never-publish port 4040 (application UI)" fail
  reset_real; mutate_compose spark.yaml "s|$connect_line|127.0.0.1:5432:15002|" "$connect_text" \
    && real_case "never-publish port 5432 (PostgreSQL)" fail
  # The locally built smoke-test image is allowed only with the exact tag of SPARK_VERSION.
  reset_real; mutate_compose tests.yaml 's|^    image: flumendata.local/tests:.*|    image: flumendata.local/tests:latest|' '    image: flumendata.local/tests:' \
    && real_case "tests image with an unpinned tag" fail
  reset_real; mutate_compose tests.yaml 's|^    image: flumendata.local/tests:.*|    image: docker.io/library/python:3.13|' '    image: flumendata.local/tests:' \
    && real_case "tests service running a registry image without a digest" fail
  # The JupyterLab image follows the same rule.
  reset_real; mutate_compose notebooks.yaml 's|^    image: flumendata.local/jupyter:.*|    image: flumendata.local/jupyter:latest|' '    image: flumendata.local/jupyter:' \
    && real_case "jupyter image with an unpinned tag" fail
  reset_real; mutate_compose notebooks.yaml 's|^    image: flumendata.local/jupyter:.*|    image: docker.io/library/python:3.13|' '    image: flumendata.local/jupyter:' \
    && real_case "jupyterlab service running a registry image without a digest" fail
  # H7: the smoke-test container publishes no port and keeps its hardening.
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18080:8080"]|' '    restart: "no"' \
    && real_case "tests container publishing a port" fail
  reset_real; mutate_compose tests.yaml 's|^    read_only: true|    read_only: false|' '    read_only: true' \
    && real_case "tests container with a writable root filesystem" fail
  reset_real; mutate_compose tests.yaml 's|service: hardened|service: base|' 'service: hardened' \
    && real_case "tests container without cap_drop ALL" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./tests:/tests:ro|      - ./tests:/tests:ro\n      - /var/run/docker.sock:/var/run/docker.sock|' '      - ./tests:/tests:ro' \
    && real_case "tests container mounting the Docker socket" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./tests:/tests:ro|      - ./tests:/tests:ro\n      - ./conf:/conf:ro|' '      - ./tests:/tests:ro' \
    && real_case "tests container with a second bind mount" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./tests:/tests:ro|      - ./tests:/tests|' '      - ./tests:/tests:ro' \
    && real_case "tests container with ./tests mounted writable" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./tests:/tests:ro|      - ./conf:/tests:ro|' '      - ./tests:/tests:ro' \
    && real_case "tests container with another directory on /tests" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./tests:/tests:ro|      - ./tests:/hostrun:ro|' '      - ./tests:/tests:ro' \
    && real_case "tests container with ./tests on another target" fail
  # The one extra mount the tests container may have: ./dags on /dags, read-only (the DAG helpers' unit tests).
  reset_real; mutate_compose tests.yaml 's|^      - ./dags:/dags:ro|      - ./dags:/dags|' '      - ./dags:/dags:ro' \
    && real_case "tests container with ./dags mounted writable" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./dags:/dags:ro|      - ./conf:/dags:ro|' '      - ./dags:/dags:ro' \
    && real_case "tests container with another directory on /dags" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./dags:/dags:ro|      - ./dags:/hostdags:ro|' '      - ./dags:/dags:ro' \
    && real_case "tests container with ./dags on another target" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./dags:/dags:ro|      - ./dags:/dags:ro\n      - ./conf:/conf:ro|' '      - ./dags:/dags:ro' \
    && real_case "tests container with ./dags and a third bind mount" fail
  reset_real; mutate_compose tests.yaml '/^      - .\/dags:\/dags:ro$/d' '      - ./dags:/dags:ro' \
    && real_case "tests container without the ./dags mount (sanity: still valid)" pass
  # The third mount: ./bench on /bench, read-only (the loader of the benchmark results).
  reset_real; mutate_compose tests.yaml 's|^      - ./bench:/bench:ro|      - ./bench:/bench|' '      - ./bench:/bench:ro' \
    && real_case "tests container with ./bench mounted writable" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./bench:/bench:ro|      - ./conf:/bench:ro|' '      - ./bench:/bench:ro' \
    && real_case "tests container with another directory on /bench" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./bench:/bench:ro|      - ./bench:/hostbench:ro|' '      - ./bench:/bench:ro' \
    && real_case "tests container with ./bench on another target" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./bench:/bench:ro|      - ./bench:/bench:ro\n      - ./conf:/conf:ro|' '      - ./bench:/bench:ro' \
    && real_case "tests container with ./bench and a fourth bind mount" fail
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    cap_add: [NET_RAW]|' '    restart: "no"' \
    && real_case "tests container with cap_add" fail
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    privileged: true|' '    restart: "no"' \
    && real_case "tests container privileged" fail
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    user: "0:0"|' '    restart: "no"' \
    && real_case "tests container as user 0:0" fail
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    user: root|' '    restart: "no"' \
    && real_case "tests container as user root" fail
  reset_real; mutate_compose tests.yaml 's|^    restart: "no"|    restart: "no"\n    user: "10003:10003"|' '    restart: "no"' \
    && real_case "tests container as its own non-root uid (sanity)" pass
  reset_real; mutate_compose tests.yaml 's|^      - default$|      - default\n      - cluster|' '      - default' \
    && real_case "tests container also on the cluster network" fail
  # The Declarative Pipelines client (`pipeline`) gets the same guard, with ./pipelines on /pipelines.
  reset_real; mutate_compose pipelines.yaml 's|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18080:8080"]|' '    restart: "no"' \
    && real_case "pipeline container publishing a port" fail
  reset_real; mutate_compose pipelines.yaml 's|^    read_only: true|    read_only: false|' '    read_only: true' \
    && real_case "pipeline container with a writable root filesystem" fail
  reset_real; mutate_compose pipelines.yaml 's|service: hardened|service: base|' 'service: hardened' \
    && real_case "pipeline container without cap_drop ALL" fail
  reset_real; mutate_compose pipelines.yaml 's|^      - ./pipelines:/pipelines:ro|      - ./pipelines:/pipelines:ro\n      - /var/run/docker.sock:/var/run/docker.sock|' '      - ./pipelines:/pipelines:ro' \
    && real_case "pipeline container mounting the Docker socket" fail
  reset_real; mutate_compose pipelines.yaml 's|^      - ./pipelines:/pipelines:ro|      - ./pipelines:/pipelines:ro\n      - ./conf:/conf:ro|' '      - ./pipelines:/pipelines:ro' \
    && real_case "pipeline container with a second bind mount" fail
  reset_real; mutate_compose pipelines.yaml 's|^      - ./pipelines:/pipelines:ro|      - ./pipelines:/pipelines|' '      - ./pipelines:/pipelines:ro' \
    && real_case "pipeline container with ./pipelines mounted writable" fail
  reset_real; mutate_compose pipelines.yaml 's|^      - ./pipelines:/pipelines:ro|      - ./conf:/pipelines:ro|' '      - ./pipelines:/pipelines:ro' \
    && real_case "pipeline container with another directory on /pipelines" fail
  reset_real; mutate_compose pipelines.yaml 's|^    restart: "no"|    restart: "no"\n    user: root|' '    restart: "no"' \
    && real_case "pipeline container as user root" fail
  reset_real; mutate_compose pipelines.yaml 's|^      - default$|      - default\n      - cluster|' '      - default' \
    && real_case "pipeline container also on the cluster network" fail
  # Superset (profile bi): its own login lets `superset` publish on the LAN address; the image is the
  # locally built one with the exact SUPERSET_VERSION tag; the one-shot `superset-init` publishes nothing.
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose bi.yaml 's|^    mem_limit: 1g|    mem_limit: 1g|' '    mem_limit: 1g' \
    && real_case "Superset on the LAN BIND_ADDRESS (it has native authentication)" pass
  reset_real; mutate_compose bi.yaml 's|^    image: flumendata.local/superset:.*|    image: flumendata.local/superset:latest|' '    image: flumendata.local/superset:' \
    && real_case "superset image with an unpinned tag" fail
  reset_real; mutate_compose bi.yaml 's|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18088:8088"]|' '    restart: "no"' \
    && real_case "superset-init publishing a port" fail
  # Airflow (profile orchestration): its own login lets `airflow` publish on the LAN address; the image is
  # the locally built one with the exact AIRFLOW_VERSION tag; the one-shot `airflow-init` publishes nothing.
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose orchestration.yaml 's|^    mem_limit: 1536m|    mem_limit: 1536m|' '    mem_limit: 1536m' \
    && real_case "Airflow on the LAN BIND_ADDRESS (it has native authentication)" pass
  reset_real; mutate_compose orchestration.yaml 's|^    image: flumendata.local/airflow:.*|    image: flumendata.local/airflow:latest|' '    image: flumendata.local/airflow:' \
    && real_case "airflow image with an unpinned tag" fail
  reset_real; mutate_compose orchestration.yaml 's|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18085:8080"]|' '    restart: "no"' \
    && real_case "airflow-init publishing a port" fail
  # Unity Catalog (profile uc, task 5.3): the locally built image with the exact UNITYCATALOG_VERSION tag, and no
  # published port for the server (the API has no authentication and is not routed by the gateway).
  reset_real; mutate_compose uc.yaml 's|^    mem_limit: 1g|    mem_limit: 1g|' '    mem_limit: 1g' \
    && real_case "Unity Catalog services as they are (sanity)" pass
  reset_real; mutate_compose uc.yaml 's|^    image: flumendata.local/unitycatalog:.*|    image: flumendata.local/unitycatalog:latest|' '    image: flumendata.local/unitycatalog:' \
    && real_case "unitycatalog image with an unpinned tag" fail
  reset_real; mutate_compose uc.yaml 's|^    hostname: unity-catalog|    hostname: unity-catalog\n    ports: ["127.0.0.1:18081:8080"]|' '    hostname: unity-catalog' \
    && real_case "Unity Catalog server publishing a port" fail
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose uc.yaml 's|^    hostname: unity-catalog|    hostname: unity-catalog\n    ports: ["${BIND_ADDRESS}:18081:8080"]|' '    hostname: unity-catalog' \
    && real_case "Unity Catalog server published on the LAN address" fail
  # docker-socket-proxy (profile orchestration): the only service that mounts docker.sock, on the `internal` network
  # only (shared with airflow), and never publishing a port. The proxy's own `user: "0:0"` line anchors the cases.
  reset_real; mutate_compose orchestration.yaml 's|^    user: "0:0"|    user: "0:0"\n    ports: ["127.0.0.1:12375:2375"]|' '    user: "0:0"' \
    && real_case "docker-socket-proxy publishing a port (2375)" fail
  reset_real; mutate_compose orchestration.yaml 's|^    user: "0:0"|    user: "0:0"\n    ports: ["127.0.0.1:18999:8999"]|' '    user: "0:0"' \
    && real_case "docker-socket-proxy publishing any port" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - ./dags:/opt/airflow/dags:ro|      - ./dags:/opt/airflow/dags:ro\n      - /var/run/docker.sock:/var/run/docker.sock|' '      - ./dags:/opt/airflow/dags:ro' \
    && real_case "airflow mounting the Docker socket" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - ./dags:/opt/airflow/dags:ro|      - ./dags:/opt/airflow/dags:ro\n      - /var/run:/hostrun:ro|' '      - ./dags:/opt/airflow/dags:ro' \
    && real_case "airflow mounting /var/run (it holds the socket)" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - ./dags:/opt/airflow/dags:ro|      - ./dags:/opt/airflow/dags:ro\n      - /run:/hostrun:ro|' '      - ./dags:/opt/airflow/dags:ro' \
    && real_case "airflow mounting /run (it holds the socket)" fail
  reset_real; mutate_compose notebooks.yaml 's|^      - default$|      - default\n      - internal|' '      - default' \
    && real_case "jupyterlab on the internal network" fail
  reset_real; mutate_compose orchestration.yaml '/^  docker-socket-proxy:/,/^    healthcheck:/ s|^      - internal$|      - default|' '    user: "0:0"' \
    && real_case "docker-socket-proxy on the default network instead of internal" fail
  reset_real; mutate_compose orchestration.yaml '/^  docker-socket-proxy:/,/^    healthcheck:/ s|^      - internal$|      - internal\n      - default|' '    user: "0:0"' \
    && real_case "docker-socket-proxy on default as well as internal" fail
  reset_real; real_case "docker-socket-proxy mounting the socket (sanity: valid)" pass
  # network_mode: only none (the networks key is renamed away, because Compose refuses the two together). `host`
  # exposes every listener with no ports entry; `service:` and `container:` join the network of another service,
  # for example the proxy's `internal` one.
  reset_real; mutate_compose catalog.yaml 's|^    networks:$|    network_mode: host\n    x-was-networks:|' '    networks:' \
    && real_case "network_mode host on a service" fail
  reset_real; mutate_compose catalog.yaml 's|^    networks:$|    network_mode: service:airflow\n    x-was-networks:|' '    networks:' \
    && real_case "network_mode service:airflow on a service" fail
  reset_real; mutate_compose catalog.yaml 's|^    networks:$|    network_mode: service:docker-socket-proxy\n    x-was-networks:|' '    networks:' \
    && real_case "network_mode service:docker-socket-proxy on a service (joins the proxy's network)" fail
  reset_real; mutate_compose catalog.yaml 's|^    networks:$|    network_mode: container:flumendata-airflow-1\n    x-was-networks:|' '    networks:' \
    && real_case "network_mode container:<name> on a service" fail
  # The host paths of the resolved configuration are an allowlist: inside the project directory or DATA_DIR,
  # written plainly. Every other spelling of a path to the Docker socket (or to anything else of the host) is refused.
  airflow_dags='      - ./dags:/opt/airflow/dags:ro'
  for src in //run /var//run /run/. /var/../run /proc/1/root/run /etc /tmp ../; do
    reset_real; mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - $src:/hostrun:ro|" "$airflow_dags" \
      && real_case "airflow bind-mounting $src" fail
  done
  reset_real; mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./dags/../conf:/c:ro|" "$airflow_dags" \
    && real_case "airflow bind-mounting ./dags/../conf (resolves inside the project: accepted)" pass
  reset_real; mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./conf/airflow:/c:ro|" "$airflow_dags" \
    && real_case "airflow bind-mounting another directory of the project (sanity: valid)" pass
  reset_real; set_env DATA_DIR=/mnt/lake
  real_case "DATA_DIR outside the project (RustFS and notebooks mount under it: sanity, valid)" pass
  reset_real; set_env DATA_DIR=/mnt/lake DOCKER_SOCKET=/run/user/1000/docker.sock
  real_case "a rootless Docker socket path for the proxy (sanity: valid)" pass
  reset_real; set_env DOCKER_SOCKET=/run
  real_case "DOCKER_SOCKET naming a directory" fail
  reset_real; set_env DOCKER_SOCKET=/var/run/../run/docker.sock
  real_case "DOCKER_SOCKET written with .." fail
  # A named volume that is really a bind mount of a host directory (driver_opts device).
  reset_real; mutate_compose orchestration.yaml 's|^  airflow-logs:$|  airflow-logs:\n    driver: local\n    driver_opts:\n      type: none\n      o: bind\n      device: /var/run|' '  airflow-logs:' \
    && real_case "a volume with driver_opts device /var/run" fail
  reset_real; mutate_compose orchestration.yaml 's|^  airflow-logs:$|  airflow-logs:\n    driver: local\n    driver_opts:\n      type: none\n      o: bind\n      device: /home|' '  airflow-logs:' \
    && real_case "a volume with driver_opts device outside the project" fail
  reset_real; mutate_compose orchestration.yaml 's|^  airflow-logs:$|  airflow-logs:\n    driver: local\n    driver_opts:\n      type: overlay\n      o: lowerdir=/var/run\n      device: overlay|' '  airflow-logs:' \
    && real_case "a volume with driver_opts of type overlay" fail
  # configs and secrets that are files of the host (a service must use them, or Compose drops them).
  for kind in configs secrets; do
    reset_real
    printf '%s:\n  hostsock:\n    file: /var/run/docker.sock\n' "$kind" >>"$real/compose/notebooks.yaml"
    mutate_compose notebooks.yaml "s|^      - default\$|      - default\n    $kind:\n      - hostsock|" '      - default' \
      && real_case "$kind with file /var/run/docker.sock used by a service" fail
    reset_real
    printf '%s:\n  plain:\n    file: ./conf/jupyter/jupyter_server_config.py\n' "$kind" >>"$real/compose/notebooks.yaml"
    mutate_compose notebooks.yaml "s|^      - default\$|      - default\n    $kind:\n      - plain|" '      - default' \
      && real_case "$kind with a file of the project (sanity: valid)" pass
  done
  reset_real; mutate_compose orchestration.yaml 's|^    entrypoint: \["/opt/flumendata/serve.sh"\]|&\n    use_api_socket: true|' '    entrypoint: ["/opt/flumendata/serve.sh"]' \
    && real_case "airflow with use_api_socket" fail
  reset_real; mutate_compose orchestration.yaml 's|^    entrypoint: \["/opt/flumendata/serve.sh"\]|&\n    volumes_from: [docker-socket-proxy]|' '    entrypoint: ["/opt/flumendata/serve.sh"]' \
    && real_case "airflow with volumes_from the proxy" fail
  # The internal network: exactly one network is named flumendata_internal, it is internal: true.
  reset_real; mutate_compose compose.yaml 's|^    internal: true|    internal: false|' '    internal: true' \
    && real_case "the internal network without internal: true" fail
  reset_real; printf '  internal2:\n    name: flumendata_internal\n' >>"$real/compose.yaml"
  mutate_compose notebooks.yaml 's|^      - default$|      - default\n      - internal2|' '      - default' \
    && real_case "a second network key named flumendata_internal" fail
  reset_real; mutate_compose compose.yaml 's|^    name: flumendata_net$|    name: flumendata_internal|' '    name: flumendata_net' \
    && real_case "the default network renamed flumendata_internal (every client joins it)" fail
  # The proxy: exactly the expected command and one mount.
  reset_real; mutate_compose orchestration.yaml 's|^      - -allowPOST=.*|      - -allowPOST=.*|' '      - -allowPOST=' \
    && real_case "docker-socket-proxy with -allowPOST=.*" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - -allowGET=.*|      - -allowGET=^/containers/.*$$|' '      - -allowGET=' \
    && real_case "docker-socket-proxy allowing GET of every container" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - -allowfrom=airflow|      - -allowfrom=0.0.0.0/0|' '      - -allowfrom=airflow' \
    && real_case "docker-socket-proxy with -allowfrom=0.0.0.0/0" fail
  reset_real; mutate_compose orchestration.yaml 's|^      - -loglevel=INFO|      - -loglevel=INFO\n      - -allowbindmountfrom=/|' '      - -loglevel=INFO' \
    && real_case "docker-socket-proxy with an extra flag" fail
  reset_real; mutate_compose orchestration.yaml 's|^      # The host side is DOCKER_SOCKET.*|&\n      - ./conf:/hostconf:ro|' '      # The host side is DOCKER_SOCKET' \
    && real_case "docker-socket-proxy with a second mount" fail
  # The proxy: nothing that widens its allowlist beside the command, nothing that breaks the conditions of H11.
  proxy_user='    user: "0:0"'
  for extra in 'environment: {SP_ALLOW_DELETE: ".*"}' 'entrypoint: ["/socket-proxy", "-allowDELETE=.*"]' 'privileged: true' 'cap_add: [SYS_ADMIN]'; do
    reset_real; mutate_compose orchestration.yaml "s|^$proxy_user|$proxy_user\n    $extra|" "$proxy_user" \
      && real_case "docker-socket-proxy with $extra" fail
  done
  reset_real; mutate_compose orchestration.yaml '/^  docker-socket-proxy:/,/^    healthcheck:/ s|^    read_only: true|    read_only: false|' "$proxy_user" \
    && real_case "docker-socket-proxy with a writable root" fail
  # Names that YAML needs in quotes would not be read by the rules.
  reset_real; printf '  "on":\n    name: flumendata_other\n' >>"$real/compose.yaml"
  mutate_compose notebooks.yaml 's|^      - default$|      - default\n      - "on"|' '      - default' \
    && real_case "a network whose name needs quotes" fail
  # The benchmark runners (bench-runner = 4x4, bench-runner-2 = 4x8: the containers the proxy lets Airflow start) and the
  # loader (bench-load): the shipped configuration passes; the rules of every service on the engine-lab image (exactly
  # uid 10004:10004, no-new-privileges, read-only root, cap_drop ALL, the client network, sized tmpfs, one read-only bind
  # mount) and of its credentials (C1: only the read-only benchmark key, on a runner; by name and by resolved value).
  # x-bench-runner is the template of both runners (2-space keys at the top of bench.yaml).
  anchor='/^x-bench-runner:/,/^services:/'
  bench_cases_from=$cases_run; bench_skipped_from=$skipped
  reset_real; mutate_compose bench.yaml "$anchor s|^  restart: \"no\"|  restart: \"no\"\n  privileged: true|" '  restart: "no"' \
    && real_case "a benchmark runner privileged" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^  user: \"10004:10004\"|  user: root|" '  user: "10004:10004"' \
    && real_case "a benchmark runner as root" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^  user: \"10004:10004\"|  user: \"10005:10005\"|" '  user: "10004:10004"' \
    && real_case "a benchmark runner as another uid than 10004" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^  user: \"10004:10004\"|  user: \"10004\"|" '  user: "10004:10004"' \
    && real_case "a benchmark runner as uid 10004 without the group" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^  restart: \"no\"|  restart: \"no\"\n  cap_add: [SYS_ADMIN]|" '  restart: "no"' \
    && real_case "a benchmark runner with cap_add" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^  read_only: true|  read_only: false|" '  read_only: true' \
    && real_case "a benchmark runner with a writable root" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^    - default\$|    - default\n    - cluster|" '    - default' \
    && real_case "a benchmark runner on the cluster network" fail
  reset_real; mutate_compose bench.yaml "$anchor s|^    - /tmp:size=256m,mode=1777|    - /tmp:mode=1777|" '    - /tmp:size=256m,mode=1777' \
    && real_case "a benchmark runner with a tmpfs without a size" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^    mem_limit: 8g|    mem_limit: 8g\n    privileged: true|' '    mem_limit: 8g' \
    && real_case "bench-runner-2 privileged" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^    mem_limit: 8g|    mem_limit: 8g\n    ports: ["127.0.0.1:18090:8090"]|' '    mem_limit: 8g' \
    && real_case "bench-runner-2 publishing a port" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner:/,/^  bench-runner-2:/ s|^    cpus: 4|    cpus: 4\n    ports: ["127.0.0.1:18090:8090"]|' '    cpus: 4' \
    && real_case "bench-runner publishing a port" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./bench:/opt/bench/harness:ro\n      - /:/host|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 mounting the host root" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./conf:/opt/bench/harness:ro|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 with another directory of the project on the harness mount" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./bench:/opt/bench/harness|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 with the harness mounted writable" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./conf:/conf:ro\n      - ./bench:/opt/bench/harness:ro|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 with a second bind mount" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - /var/run/docker.sock:/var/run/docker.sock\n      - ./bench:/opt/bench/harness:ro|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 mounting the Docker socket" fail
  # C1: the credentials. The read-only key under its own names is the one thing a runner holds.
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  S3_SECRET_KEY: ${S3_SECRET_KEY}|' '  AWS_REGION: us-east-1' \
    && real_case "a benchmark runner with the workload S3 key" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  RUSTFS_ROOT_PASSWORD: ${RUSTFS_ROOT_PASSWORD}|' '  AWS_REGION: us-east-1' \
    && real_case "a benchmark runner with the RustFS root password" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  SPARK_AUTH_SECRET: ${SPARK_AUTH_SECRET}|' '  AWS_REGION: us-east-1' \
    && real_case "a benchmark runner with the Spark RPC secret" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  TRINO_SHARED_SECRET: ${TRINO_SHARED_SECRET}|' '  AWS_REGION: us-east-1' \
    && real_case "a benchmark runner with the Trino shared secret" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  HARMLESS_NAME: ${S3_SECRET_KEY}|' '  AWS_REGION: us-east-1' \
    && real_case "the workload S3 secret under a harmless name (by value)" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  HARMLESS_NAME: ${POSTGRES_PASSWORD}|' '  AWS_REGION: us-east-1' \
    && real_case "the PostgreSQL password under a harmless name (by value)" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  HARMLESS_NAME: ${BENCH_S3_SECRET_KEY}|' '  AWS_REGION: us-east-1' \
    && real_case "the benchmark key copied under a harmless name (by value)" fail
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  BENCH_S3_SECRET_KEY: ${S3_SECRET_KEY}|' '  AWS_REGION: us-east-1' \
    && real_case "the benchmark key name holding the workload secret (by value)" fail
  reset_real; mutate_compose bench.yaml '/^  bench-load:/,/^volumes:/ s|^      FD_BENCH_RESULTS: /results|      FD_BENCH_RESULTS: /results\n      BENCH_S3_SECRET_KEY: ${BENCH_S3_SECRET_KEY}|' '      FD_BENCH_RESULTS: /results' \
    && real_case "the loader with the benchmark key" fail
  reset_real; mutate_compose bench.yaml '/^  bench-load:/,/^volumes:/ s|^      FD_BENCH_RESULTS: /results|      FD_BENCH_RESULTS: /results\n      AWS_SECRET_ACCESS_KEY: ${S3_SECRET_KEY}|' '      FD_BENCH_RESULTS: /results' \
    && real_case "the loader with the workload S3 key" fail
  # The harness mount is exactly ./bench (not any directory called bench, such as the one `just bench-export` writes).
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./data/bench:/opt/bench/harness:ro|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "bench-runner-2 with ./data/bench on the harness mount" fail
  reset_real; mutate_compose bench.yaml '/^  bench-load:/,/^volumes:/ s|^      - ./bench:/opt/bench/harness:ro|      - ./data/bench:/opt/bench/harness:ro|' '      - ./bench:/opt/bench/harness:ro' \
    && real_case "the loader with ./data/bench on the harness mount" fail
  reset_real; mutate_compose tests.yaml 's|^      - ./bench:/bench:ro|      - ./data/bench:/bench:ro|' '      - ./bench:/bench:ro' \
    && real_case "tests container with ./data/bench on /bench" fail
  # By name: a runner or the loader on another image does not leave the rules (privileged, root, cap_add, secrets).
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^    mem_limit: 8g|    mem_limit: 8g\n    image: flumendata.local/spark:${SPARK_VERSION}|' '    mem_limit: 8g' \
    && real_case "bench-runner-2 on another image" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner:/,/^  bench-runner-2:/ s|^    cpus: 4|    cpus: 4\n    image: flumendata.local/spark:${SPARK_VERSION}|' '    cpus: 4' \
    && real_case "bench-runner on another image" fail
  reset_real; mutate_compose bench.yaml '/^  bench-load:/,/^volumes:/ s|^    cpus: 1|    cpus: 1\n    image: flumendata.local/spark:${SPARK_VERSION}|' '    cpus: 1' \
    && real_case "the loader on another image" fail
  # By value, in every line of the resolved service: embedded in a longer value, or in the command.
  reset_real; mutate_compose bench.yaml 's|^  AWS_REGION: us-east-1|  AWS_REGION: us-east-1\n  HARMLESS_NAME: x${S3_SECRET_KEY}y|' '  AWS_REGION: us-east-1' \
    && real_case "the workload S3 secret embedded in a longer value" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|"--scenario", "4x8"\]|"--scenario", "4x8", "x${SPARK_AUTH_SECRET}"]|' '"--scenario", "4x8"]' \
    && real_case "the Spark RPC secret embedded in the command of bench-runner-2" fail
  reset_real; mutate_compose bench.yaml '/^  bench-runner-2:/,/^  bench-load:/ s|^    mem_limit: 8g|    mem_limit: 8g\n    labels:\n      note: ${TRINO_SHARED_SECRET}|' '    mem_limit: 8g' \
    && real_case "the Trino shared secret in a label of bench-runner-2" fail
  # The variables that only `just bench-scenario` sets must not be in .env (the defaults could never come back).
  reset_real; set_env SPARK_WORKER_CORES=4 SPARK_EXECUTOR_MEMORY=3g RUSTFS_MEM_LIMIT=1g
  real_case ".env with the knobs a user may set (SPARK_WORKER_CORES, SPARK_EXECUTOR_MEMORY, RUSTFS_MEM_LIMIT)" pass
  reset_real; set_env TRINO_CPUS=4
  real_case ".env defining TRINO_CPUS (scenario only)" fail
  reset_real; set_env SPARK_CONNECT_CPUS=2
  real_case ".env defining SPARK_CONNECT_CPUS (scenario only)" fail
  reset_real; set_env SPARK_WORKER_MEMSWAP_LIMIT=3g
  real_case ".env defining SPARK_WORKER_MEMSWAP_LIMIT (scenario only)" fail
  reset_real; set_env BENCH_SCENARIO=4x4
  real_case ".env defining BENCH_SCENARIO (scenario only)" fail
  # Without no-new-privileges (the template `base` of compose/_common.yaml is where it comes from).
  reset_real; mutate_compose _common.yaml '/^      - no-new-privileges:true/d' '      - no-new-privileges:true' \
    && real_case "no no-new-privileges for the engine-lab image" fail
  # The proxy's two exact names (C3): a third one, or a pattern instead of a name.
  reset_real; mutate_compose orchestration.yaml 's#flumendata-bench-runner-2-1)/(start|stop)#flumendata-bench-runner-2-1|flumendata-bench-datagen-1)/(start|stop)#' 'flumendata-bench-runner-2-1)/(start|stop)' \
    && real_case "docker-socket-proxy allowing start of a third container" fail
  reset_real; mutate_compose orchestration.yaml 's#flumendata-bench-runner-2-1)/(json|logs)#flumendata-bench-runner-[0-9]-1)/(json|logs)#' 'flumendata-bench-runner-2-1)/(json|logs)' \
    && real_case "docker-socket-proxy with a pattern instead of the exact name" fail
  reset_real; mutate_compose orchestration.yaml 's#flumendata-bench-runner-2-1)/(start|stop)#flumendata-bench-runner-2-1)/(start|stop|kill)#' 'flumendata-bench-runner-2-1)/(start|stop)' \
    && real_case "docker-socket-proxy allowing kill" fail
  # bench-datagen (the TPC-H data generator): the real configuration passes; privileged, root, cap_add, a writable
  # root, a second network, a published port and the read-only benchmark key or the root account in its environment fail.
  # (the case above that adds a network to compose.yaml leaves it changed: restore the root file first)
  cp "$REPO_ROOT/compose.yaml" "$real/compose.yaml"
  echo "  bench section: $((cases_run - bench_cases_from)) cases run, $((skipped - bench_skipped_from)) skipped (a skipped case is a FAILURE)"
  reset_real; real_case "bench-datagen as shipped" pass
  reset_real; mutate_compose bench.yaml 's|^    restart: "no"|    restart: "no"\n    privileged: true|' '    restart: "no"' \
    && real_case "bench-datagen privileged" fail
  reset_real; mutate_compose bench.yaml 's|^    user: "10004:10004"|    user: root|' '    user: "10004:10004"' \
    && real_case "bench-datagen as root" fail
  reset_real; mutate_compose bench.yaml 's|^    restart: "no"|    restart: "no"\n    cap_add: [SYS_ADMIN]|' '    restart: "no"' \
    && real_case "bench-datagen with cap_add" fail
  reset_real; mutate_compose bench.yaml 's|^    read_only: true|    read_only: false|' '    read_only: true' \
    && real_case "bench-datagen with a writable root" fail
  reset_real; mutate_compose bench.yaml 's|^      - default$|      - default\n      - cluster|' '      - default' \
    && real_case "bench-datagen on the cluster network" fail
  reset_real; mutate_compose bench.yaml 's|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18091:8091"]|' '    restart: "no"' \
    && real_case "bench-datagen publishing a port" fail
  reset_real; mutate_compose bench.yaml 's|^      AWS_REGION: us-east-1|      AWS_REGION: us-east-1\n      BENCH_S3_SECRET_KEY: ${BENCH_S3_SECRET_KEY}|' '      AWS_REGION: us-east-1' \
    && real_case "bench-datagen with the read-only benchmark key" fail
  reset_real; mutate_compose bench.yaml 's|^      AWS_REGION: us-east-1|      AWS_REGION: us-east-1\n      RUSTFS_ROOT_PASSWORD: ${RUSTFS_ROOT_PASSWORD}|' '      AWS_REGION: us-east-1' \
    && real_case "bench-datagen with the RustFS root password" fail
  reset_real; mutate_compose bench.yaml 's|^      - bench-data:/data|      - /:/data|' '      - bench-data:/data' \
    && real_case "bench-datagen mounting the host root" fail

  # ---- the gateway (task 5.1, ADR-008) ----------------------------------------------------------------------------
  # The mode is a profile in COMPOSE_PROFILES plus the mode file in COMPOSE_FILE (`just gateway-on` writes both): the
  # one without the other is refused; in the mode Superset and Airflow publish nothing and trust the forwarded
  # headers from the one fixed address of the gateway; Caddy is the only service on GATEWAY_BIND_ADDRESS.
  gw_mode_env=(COMPOSE_PROFILES=gateway COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml)
  gw_ports_line='\${GATEWAY_BIND_ADDRESS:-127.0.0.1}:\${GATEWAY_PORT:-8443}:8443'
  # shellcheck disable=SC2016  # literal ${...} text of the compose file
  gw_ports_text='${GATEWAY_BIND_ADDRESS:-127.0.0.1}:${GATEWAY_PORT:-8443}:8443'
  reset_real; set_env "${gw_mode_env[@]}";                 real_case "gateway mode on (profile and mode file), as shipped" pass
  reset_real; set_env COMPOSE_PROFILES=bi,gateway COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml
  real_case "gateway mode on with another profile" pass
  reset_real; set_env COMPOSE_PROFILES=gateway;            real_case "the gateway profile without the mode file" fail
  reset_real; set_env COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml
  real_case "the mode file without the gateway profile" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_BIND_ADDRESS=192.168.1.10 BIND_ADDRESS=127.0.0.1
  real_case "gateway on a LAN address, everything else on loopback (the recommended setup)" pass
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_BIND_ADDRESS=192.168.1.10 BIND_ADDRESS=192.168.1.10
  real_case "gateway and BIND_ADDRESS on the same LAN address (valid)" pass
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_BIND_ADDRESS=0.0.0.0
  real_case "GATEWAY_BIND_ADDRESS=0.0.0.0" fail
  # The subnet of the gateway network and the fixed address of caddy in it are variables; the address must be inside it.
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_SUBNET=10.99.0.0/24 GATEWAY_IP_RANGE=10.99.0.128/25 GATEWAY_PROXY_IP=10.99.0.2
  real_case "gateway subnet, range and proxy address changed together" pass
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_SUBNET=10.99.0.0/24
  real_case "gateway subnet changed, GATEWAY_PROXY_IP and the range left outside it" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_PROXY_IP=172.30.253.2
  real_case "GATEWAY_PROXY_IP outside the default subnet" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_SUBNET=10.99.0.0/16 GATEWAY_IP_RANGE=10.99.128.0/17 GATEWAY_PROXY_IP=10.99.1.2
  real_case "gateway subnet /16 with the address inside it and outside the range" pass
  # The address of caddy is reserved: outside the pool Docker hands out to the other members of the network.
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_PROXY_IP=172.30.254.200
  real_case "GATEWAY_PROXY_IP inside GATEWAY_IP_RANGE (another container could take it)" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_IP_RANGE=10.1.0.0/24
  real_case "GATEWAY_IP_RANGE outside GATEWAY_SUBNET" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose compose.yaml '/^          ip_range: /d' '          ip_range: ' \
    && real_case "the gateway network without an ip_range" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose compose.yaml '/^  gateway:/,/^  edge:/ s|^    internal: true|    internal: false|' '    internal: true' \
    && real_case "the gateway network not internal" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose compose.yaml '/^  edge:/,$ s|^    internal: true|    internal: false|' '    internal: true' \
    && real_case "the edge network not internal" fail
  # The CPU quota of caddy (a flood of wrong passwords costs one bcrypt check each).
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway.yaml '/^    cpus: /d' '    cpus: ' \
    && real_case "caddy without a CPU limit" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_CPUS=0
  real_case "GATEWAY_CPUS=0 (no limit)" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_CPUS=2
  real_case "GATEWAY_CPUS=2" pass
  # Plain HTTP next to the gateway: allowed, but check-pins says so.
  reset_real; set_env "${gw_mode_env[@]}" BIND_ADDRESS=192.168.1.10
  warn_out="$(cd "$real" && env -i PATH="$dockerdir:/usr/bin:/bin" HOME="$HOME" bash scripts/check-pins.sh 2>&1)"
  if grep -q 'warning: the gateway mode is on but BIND_ADDRESS' <<<"$warn_out"; then
    cases_run=$((cases_run + 1)); echo "  ok    gateway mode with a LAN BIND_ADDRESS warns about plain HTTP"
  else
    cases_run=$((cases_run + 1)); failures=$((failures + 1)); echo "  FAIL  gateway mode with a LAN BIND_ADDRESS did not warn"
  fi
  reset_real; set_env "${gw_mode_env[@]}"
  warn_out="$(cd "$real" && env -i PATH="$dockerdir:/usr/bin:/bin" HOME="$HOME" bash scripts/check-pins.sh 2>&1)"
  if grep -q 'warning' <<<"$warn_out"; then
    cases_run=$((cases_run + 1)); failures=$((failures + 1)); echo "  FAIL  gateway mode with loopback BIND_ADDRESS warned"
  else
    cases_run=$((cases_run + 1)); echo "  ok    gateway mode with loopback BIND_ADDRESS does not warn"
  fi
  reset_real; set_env GATEWAY_BIND_ADDRESS=127.0.0.1; printf 'GATEWAY_BIND_ADDRESS=127.0.0.1\n' >>"$real/.env"
  real_case "GATEWAY_BIND_ADDRESS defined twice" fail
  reset_real; set_env "${gw_mode_env[@]}" BIND_ADDRESS=192.168.1.10
  mutate_compose gateway.yaml "s|$gw_ports_line|\${BIND_ADDRESS:-127.0.0.1}:\${GATEWAY_PORT:-8443}:8443|" "$gw_ports_text" \
    && real_case "caddy published on BIND_ADDRESS instead of its own variable" fail
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_BIND_ADDRESS=192.168.1.10
  mutate_compose gateway.yaml "s|$gw_ports_line|127.0.0.1:\${GATEWAY_PORT:-8443}:8443|" "$gw_ports_text" \
    && real_case "caddy published on loopback while GATEWAY_BIND_ADDRESS is a LAN address" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway.yaml "s|$gw_ports_line|$gw_ports_line\n      - \"127.0.0.1:19999:9999\"|" "$gw_ports_text" \
    && real_case "caddy publishing a port that is not one of the gateway's" fail
  reset_real; set_env GATEWAY_BIND_ADDRESS=192.168.1.10
  mutate_compose bi.yaml 's|^      - "${BIND_ADDRESS:-127.0.0.1}:${SUPERSET_PORT:-8088}:8088"|      - "${GATEWAY_BIND_ADDRESS:-127.0.0.1}:${SUPERSET_PORT:-8088}:8088"|' '${BIND_ADDRESS:-127.0.0.1}:${SUPERSET_PORT:-8088}:8088' \
    && real_case "another service published on GATEWAY_BIND_ADDRESS" fail
  # Superset and Airflow in the mode: no port, trust from the gateway's fixed address only.
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml '/^  superset:/,/^  airflow:/ s|^    ports: !reset \[\]|    ports: ["127.0.0.1:8088:8088"]|' '    ports: !reset []' \
    && real_case "superset publishing a port in the gateway mode" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml '/^  airflow:/,/^  airflow-init:/ s|^    ports: !reset \[\]|    ports: ["127.0.0.1:8085:8080"]|' '    ports: !reset []' \
    && real_case "airflow publishing a port in the gateway mode" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml '/SUPERSET_PROXY_TRUSTED_ADDR/d' 'SUPERSET_PROXY_TRUSTED_ADDR' \
    && real_case "superset without proxy trust in the gateway mode" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml '/AIRFLOW_PROXY_HEADERS/d' 'AIRFLOW_PROXY_HEADERS' \
    && real_case "airflow without proxy headers in the gateway mode" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml 's|^      FORWARDED_ALLOW_IPS: .*|      FORWARDED_ALLOW_IPS: "*"|' '      FORWARDED_ALLOW_IPS:' \
    && real_case "airflow trusting forwarded headers from every address (*)" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml 's|^      FORWARDED_ALLOW_IPS: .*|      FORWARDED_ALLOW_IPS: 172.30.254.99|' '      FORWARDED_ALLOW_IPS:' \
    && real_case "airflow trusting an address that is not the gateway's" fail
  reset_real; set_env "${gw_mode_env[@]}"
  mutate_compose gateway-mode.yaml 's|^      SUPERSET_PROXY_TRUSTED_ADDR: .*|      SUPERSET_PROXY_TRUSTED_ADDR: 172.30.254.99|' '      SUPERSET_PROXY_TRUSTED_ADDR:' \
    && real_case "superset trusting an address that is not the gateway's" fail
  reset_real; mutate_compose bi.yaml 's|^      PUBLIC_HOST: ${PUBLIC_HOST:-}|&\n      SUPERSET_PROXY_TRUSTED_ADDR: 172.30.254.2|' '      PUBLIC_HOST: ${PUBLIC_HOST:-}' \
    && real_case "superset trusting forwarded headers outside the gateway mode (its port is published)" fail
  reset_real; mutate_compose orchestration.yaml 's|^      SPARK_REMOTE: sc://spark-connect:15002|&\n      AIRFLOW_PROXY_HEADERS: "1"\n      FORWARDED_ALLOW_IPS: 172.30.254.2|' '      SPARK_REMOTE: sc://spark-connect:15002' \
    && real_case "airflow trusting forwarded headers outside the gateway mode (its port is published)" fail
  # Caddy itself and the two networks it shares.
  reset_real; mutate_compose gateway.yaml 's|^    user: .*|    user: "0:0"|' '    user: ' \
    && real_case "caddy as root" fail
  reset_real; mutate_compose gateway.yaml 's|^    read_only: true|    read_only: false|' '    read_only: true' \
    && real_case "caddy with a writable root filesystem" fail
  reset_real; mutate_compose gateway.yaml 's|^    mem_limit: 128m|    mem_limit: 128m\n    cap_add: [NET_BIND_SERVICE]|' '    mem_limit: 128m' \
    && real_case "caddy with cap_add" fail
  reset_real; mutate_compose gateway.yaml 's|service: hardened|service: base|' 'service: hardened' \
    && real_case "caddy without cap_drop ALL" fail
  reset_real; mutate_compose gateway.yaml 's|^      - ./conf/caddy:/etc/caddy:ro|      - ./conf/caddy:/etc/caddy|' '      - ./conf/caddy:/etc/caddy:ro' \
    && real_case "caddy with its configuration mounted writable" fail
  reset_real; mutate_compose gateway.yaml 's|^      cluster: {}|      cluster: {}\n      internal: {}|' '      cluster: {}' \
    && real_case "caddy on the internal network" fail
  reset_real; mutate_compose gateway.yaml '/^        ipv4_address: /d' '        ipv4_address: ' \
    && real_case "caddy without a fixed address (the applications trust one)" fail
  reset_real; mutate_compose notebooks.yaml 's|^      - default$|      - default\n      - gateway|' '      - default' \
    && real_case "jupyterlab on the gateway network (only caddy, superset and airflow may)" fail
  reset_real; mutate_compose notebooks.yaml 's|^      - default$|      - default\n      - edge|' '      - default' \
    && real_case "jupyterlab on the edge network (only caddy and gateway-probe may)" fail
  reset_real; mutate_compose tests.yaml 's|^      - edge$|      - edge\n      - default|' '      - edge' \
    && real_case "gateway-probe also on the default network" fail
  reset_real; mutate_compose tests.yaml 's|^      - edge$|      - default|' '      - edge' \
    && real_case "gateway-probe on default instead of edge" fail
  reset_real; mutate_compose tests.yaml '/^  gateway-probe:/,$ s|^    restart: "no"|    restart: "no"\n    ports: ["127.0.0.1:18443:8443"]|' '    restart: "no"' \
    && real_case "gateway-probe publishing a port" fail
  reset_real; mutate_compose tests.yaml '/^  gateway-probe:/,$ s|^      - ./tests:/tests:ro|      - ./tests:/tests:ro\n      - ./conf:/conf:ro|' '      - ./tests:/tests:ro' \
    && real_case "gateway-probe with a second bind mount" fail
  reset_real; mutate_compose tests.yaml '/^  gateway-probe:/,$ s|^    read_only: true|    read_only: false|' '    read_only: true' \
    && real_case "gateway-probe with a writable root filesystem" fail
  reset_real; mutate_compose tests.yaml '/^  gateway-probe:/,$ s|^    restart: "no"|    restart: "no"\n    user: root|' '    restart: "no"' \
    && real_case "gateway-probe as root" fail

  # ---- task 5.2: hardening of the guard itself ----------------------------------------------------------------------
  # Mount sources are judged by their real path: a symlink inside the project that points outside it is refused.
  reset_real; ln -s /etc "$real/hostetc"
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./hostetc:/c:ro|" "$airflow_dags" \
    && real_refusal "airflow bind-mounting a symlink of the project that points to /etc" 'airflow: the bind mount on /c does not come from inside'
  reset_real; ln -s conf "$real/conflink"
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./conflink:/c:ro|" "$airflow_dags" \
    && real_case "airflow bind-mounting a symlink of the project that stays inside it (sanity: valid)" pass
  rm -f "$real/hostetc" "$real/conflink"
  # DATA_DIR: never the root, the home directory, a system directory or the project; a subdirectory of the home is fine.
  for dd in / /home /etc /etc/flumen /usr /var /bin /lib /boot /dev /proc /sys /run /root /opt /srv /tmp . "$HOME"; do
    reset_real; set_env "DATA_DIR=$dd"
    real_refusal "DATA_DIR=$dd" 'DATA_DIR resolves to'
  done
  # DATA_DIR=/ must not turn the allowlist into "every absolute path": a mount of /etc is still refused.
  reset_real; set_env DATA_DIR=/
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - /etc:/c:ro|" "$airflow_dags" \
    && real_refusal "DATA_DIR=/ and a bind mount of /etc" 'airflow: the bind mount on /c does not come from inside'
  reset_real; set_env "DATA_DIR=$HOME/fd-lake";            real_case "DATA_DIR as a subdirectory of the home directory (valid)" pass
  reset_real; set_env DATA_DIR=/srv/flumendata;            real_case "DATA_DIR under /srv (valid)" pass
  reset_real; set_env DATA_DIR=/var/lib/flumendata;        real_case "DATA_DIR under /var/lib (valid)" pass
  reset_real; mkdir -p "$real/realdata"; ln -s "$real/realdata" "$real/datalink"; set_env "DATA_DIR=$real/datalink"
  real_case "DATA_DIR that is a symlink to a directory (a data disk: valid)" pass
  rm -rf "$real/datalink" "$real/realdata"
  # A natively authenticated service publishes on loopback or BIND_ADDRESS, not on any other address.
  rustfs_line='\${BIND_ADDRESS:-127.0.0.1}:\${RUSTFS_API_PORT:-9000}:9000'
  # shellcheck disable=SC2016  # literal ${...} text of the compose file
  rustfs_text='${BIND_ADDRESS:-127.0.0.1}:${RUSTFS_API_PORT:-9000}:9000'
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose storage.yaml "s|$rustfs_line|192.168.1.77:9000:9000|" "$rustfs_text" \
    && real_refusal "RustFS published on a LAN address that is not BIND_ADDRESS" 'rustfs: publishes port 9000 on an address that is neither loopback nor BIND_ADDRESS'
  reset_real; set_env BIND_ADDRESS=192.168.1.10
  mutate_compose storage.yaml "s|$rustfs_line|192.168.1.10:9000:9000|" "$rustfs_text" \
    && real_case "RustFS published on the address that BIND_ADDRESS holds (valid)" pass
  reset_real; mutate_compose storage.yaml "s|$rustfs_line|192.168.1.77:9000:9000|" "$rustfs_text" \
    && real_refusal "RustFS published on a LAN address while BIND_ADDRESS is loopback" 'rustfs: publishes port 9000 on an address that is neither'
  # The global hardening rule: every service not privileged, no-new-privileges, cap_drop ALL, no cap_add, not root.
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    privileged: true|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) privileged" 'hive-metastore: must not be privileged'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|      service: base|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) without cap_drop ALL" 'hive-metastore: cap_drop must contain ALL'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    security_opt: !reset []|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) without no-new-privileges" 'hive-metastore: security_opt must contain no-new-privileges'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    cap_add: [NET_ADMIN]|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) with cap_add" 'hive-metastore: cap_add is not allowed'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    user: "0:0"|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) as user 0:0" 'hive-metastore: must not run as root'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    user: root|' '      service: jvm' \
    && real_refusal "a service (hive-metastore) as user root" 'hive-metastore: must not run as root'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    user: "10001:10001"|' '      service: jvm' \
    && real_case "a service (hive-metastore) as its own non-root uid (valid)" pass
  reset_real; set_env HOST_UID=0 HOST_GID=0
  real_refusal "HOST_UID=0 (FLUMEN_ALLOW_ROOT): rustfs, jupyterlab and caddy would run as root" 'rustfs: must not run as root'
  reset_real; set_env HOST_UID=1000 HOST_GID=1000;         real_case "HOST_UID=1000 (valid)" pass
  # The two exceptions: postgres keeps its five capabilities and no more; docker-socket-proxy runs as root (the socket).
  reset_real; mutate_compose database.yaml 's|^      - SETUID|&\n      - SYS_ADMIN|' '      - SETUID' \
    && real_refusal "postgres with a sixth capability" 'postgres: cap_add SYS_ADMIN is not one of the capabilities'
  reset_real; mutate_compose database.yaml 's|^    cap_add:|    privileged: true\n    cap_add:|' '    cap_add:' \
    && real_refusal "postgres privileged (the exception covers capabilities, not privileged)" 'postgres: must not be privileged'
  reset_real; mutate_compose orchestration.yaml 's|^    user: "0:0"|    user: "0:0"\n    cap_add: [DAC_OVERRIDE]|' '    user: "0:0"' \
    && real_refusal "docker-socket-proxy with a capability (its exception is the root user only)" 'docker-socket-proxy: cap_add is not allowed'
  # Unity Catalog joins the engine network and no other (its API has no authentication).
  reset_real; mutate_compose uc.yaml 's|^      - cluster$|      - cluster\n      - default|' '      - cluster' \
    && real_refusal "Unity Catalog also on the client (default) network" 'unity-catalog: joins the network flumendata_net'
  reset_real; mutate_compose uc.yaml 's|^      - cluster$|      - default|' '      - cluster' \
    && real_refusal "Unity Catalog on the client network instead of the engine network" 'unity-catalog: joins the network flumendata_net'
  reset_real; mutate_compose uc.yaml 's|^      - cluster$|      - cluster\n      - gateway|' '      - cluster' \
    && real_refusal "Unity Catalog also on the gateway network" 'unity-catalog: joins the network flumendata_gateway'
  # ---- round 2 of the security review ---------------------------------------------------------------------------
  # A source or file path is judged as a WHOLE: whitespace, a quote or a backslash in it (or a second line) is refused
  # before the real-path check, whatever the symlink behind it points to.
  reset_real; ln -s /etc "$real/link with space"
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./link with space:/c:ro|" "$airflow_dags" \
    && real_refusal "a symlink with a space in its name that points to /etc (short syntax, folded by Compose)" 'airflow: a bind mount source (contains whitespace|or a file path continues)'
  rm -f "$real/link with space"
  reset_real; mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - {type: bind, source: \"$real/a b/../../../../etc\", target: /c, read_only: true}|" "$airflow_dags" \
    && real_refusal "a long-syntax absolute source with a space and .. components that reaches /etc" 'airflow: a bind mount source (contains whitespace|or a file path continues)'
  reset_real; ln -s /etc "$real/q'uote"
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - \"./q'uote:/c:ro\"|" "$airflow_dags" \
    && real_refusal "a symlink with a quote in its name that points to /etc" 'airflow: a bind mount source contains whitespace, a quote'
  rm -f "$real/q'uote"
  reset_real; mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./conf/a\\\\\\\\b:/c:ro|" "$airflow_dags" \
    && real_refusal "a source with a backslash" 'airflow: a bind mount source'
  reset_real; ln -s conf "$real/conf link"
  mutate_compose orchestration.yaml "s|^$airflow_dags|$airflow_dags\n      - ./conf link:/c:ro|" "$airflow_dags" \
    && real_refusal "a symlink with a space that stays inside the project is refused too (the name cannot be judged)" 'airflow: a bind mount source'
  rm -f "$real/conf link"
  for kind in configs secrets; do
    for fname in './link with space' "./q'uote"; do
      reset_real
      printf '%s:\n  odd:\n    file: "%s"\n' "$kind" "$fname" >>"$real/compose/notebooks.yaml"
      mutate_compose notebooks.yaml "s|^      - default\$|      - default\n    $kind:\n      - odd|" '      - default' \
        && real_refusal "$kind with file $fname" "$kind: a (file path|bind mount source or a file path)"
    done
  done
  # Root in every spelling the runtime reads as uid 0 or gid 0.
  for u in '"00"' '"+0"' '"000:0"' '"1000:00"' '"1000:+0"'; do
    reset_real; mutate_compose catalog.yaml "s|^      service: jvm|&\n    user: $u|" '      service: jvm' \
      && real_refusal "a service (hive-metastore) as user $u" 'hive-metastore: must not run as root'
  done
  for hu in 00 +0 000; do
    reset_real; set_env "HOST_UID=$hu" HOST_GID=1000
    real_refusal "HOST_UID=$hu" 'rustfs: must not run as root'
  done
  reset_real; set_env HOST_UID=1000 HOST_GID=00
  real_refusal "HOST_GID=00" 'rustfs: must not run as root'
  reset_real; mutate_compose bench.yaml 's|^    user: "10004:10004"|    user: "00"|' '    user: "10004:10004"' \
    && real_refusal "bench-datagen as user 00" 'bench-datagen: must not run as root'
  reset_real; mutate_compose gateway.yaml 's|^    user: .*|    user: "00:00"|' '    user: ' \
    && real_refusal "caddy as user 00:00" 'caddy: must not run as root'
  # Every service on an image of another publisher sets an explicit non-root user (postgres and the proxy are the exceptions).
  reset_real; real_case "trino with its explicit user 1000:1000, as shipped" pass
  reset_real; mutate_compose sql.yaml '/^    user: "1000:1000"/d' '    user: "1000:1000"' \
    && real_refusal "trino without an explicit user (an upstream image decides its own USER)" 'trino: runs an upstream image and must set an explicit non-root user'
  reset_real; mutate_compose sql.yaml 's|^    user: "1000:1000"|    user: root|' '    user: "1000:1000"' \
    && real_refusal "trino as root" 'trino: must not run as root'
  reset_real; mutate_compose storage.yaml '/^    user: "\${HOST_UID/d' '    user: "${HOST_UID' \
    && real_refusal "rustfs without an explicit user" 'rustfs: runs an upstream image and must set an explicit non-root user'
  # Host namespaces, devices, sysctls and security profiles: refused on every service.
  for kv in 'pid: host' 'ipc: host' 'uts: host' 'userns_mode: host' 'cgroup: host' 'pid: "service:postgres"'; do
    reset_real; mutate_compose catalog.yaml "s|^      service: jvm|&\n    $kv|" '      service: jvm' \
      && real_refusal "hive-metastore with $kv" 'hive-metastore: must not use a host or shared namespace'
  done
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    devices: ["/dev/null:/dev/fdnull"]|' '      service: jvm' \
    && real_refusal "hive-metastore with a device" 'hive-metastore: devices are not allowed'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    sysctls:\n      net.ipv4.ip_forward: "1"|' '      service: jvm' \
    && real_refusal "hive-metastore with a sysctl" 'hive-metastore: sysctls are not allowed'
  for so in seccomp=unconfined apparmor=unconfined label=disable systempaths=unconfined; do
    reset_real; mutate_compose catalog.yaml "s|^      service: jvm|&\n    security_opt: [\"$so\"]|" '      service: jvm' \
      && real_refusal "hive-metastore with security_opt $so" "hive-metastore: security_opt entry $so is not allowed"
  done
  # Round 3: a minus sign is read as zero too; the root group and GPUs.
  for u in '"-0"' '"10001:-0"' '"-00:5"'; do
    reset_real; mutate_compose catalog.yaml "s|^      service: jvm|&\n    user: $u|" '      service: jvm' \
      && real_refusal "a service (hive-metastore) as user $u" 'hive-metastore: must not run as root'
  done
  reset_real; set_env HOST_UID=-0 HOST_GID=-0
  real_refusal "HOST_UID=-0 HOST_GID=-0" 'rustfs: must not run as root'
  for g in '"0"' '"root"' '"-0"' '"00"'; do
    reset_real; mutate_compose catalog.yaml "s|^      service: jvm|&\n    group_add: [$g]|" '      service: jvm' \
      && real_refusal "hive-metastore with group_add $g" 'hive-metastore: group_add must not add the root group'
  done
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    group_add: ["1234"]|' '      service: jvm' \
    && real_case "hive-metastore with a non-root group_add (valid)" pass
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    gpus: all|' '      service: jvm' \
    && real_refusal "hive-metastore with gpus" 'hive-metastore: gpus and deploy device reservations are not allowed'
  reset_real; mutate_compose catalog.yaml 's|^      service: jvm|&\n    deploy:\n      resources:\n        reservations:\n          devices:\n            - driver: nvidia\n              count: 1\n              capabilities: [gpu]|' '      service: jvm' \
    && real_refusal "hive-metastore with deploy.resources.reservations.devices" 'hive-metastore: gpus and deploy device reservations are not allowed'
  # The project name is fixed.
  reset_real; set_env COMPOSE_PROJECT_NAME=other
  real_refusal "COMPOSE_PROJECT_NAME=other in .env" 'COMPOSE_PROJECT_NAME must be unset or equal'
  reset_real; real_refusal "COMPOSE_PROJECT_NAME=other in the process environment" 'COMPOSE_PROJECT_NAME must be unset or equal' COMPOSE_PROJECT_NAME=other
  reset_real; set_env COMPOSE_PROJECT_NAME=flumendata;     real_case "COMPOSE_PROJECT_NAME equal to the name of compose.yaml (valid)" pass
  # The inputs of the gateway: a host name or IP in PUBLIC_HOST, a plain GATEWAY_USER, a token of letters and digits (no `*`)
  # of 32 or more characters and a password of 24 or more, the last two when the gateway is on.
  for ph in 'a b' 'a}b' 'a:8443' 'x.lan,y' '-bad' 'bad-'; do
    reset_real; set_env "PUBLIC_HOST=$ph"
    real_refusal "PUBLIC_HOST=$ph" 'PUBLIC_HOST is not a host name'
  done
  for ph in server.lan 192.168.1.10 my_host '[::1]' localhost; do
    reset_real; set_env "PUBLIC_HOST=$ph";                 real_case "PUBLIC_HOST=$ph (valid)" pass
  done
  for gu in 'a b' 'ad{min' 'ad*min' 'a:b'; do
    reset_real; set_env "GATEWAY_USER=$gu"
    real_refusal "GATEWAY_USER=$gu" 'GATEWAY_USER may contain only'
  done
  reset_real; set_env GATEWAY_USER=flumen.admin_1-b;       real_case "GATEWAY_USER with dots, underscores and dashes (valid)" pass
  for tk in '*' 'abcdef0123456789abcdef0123456789abcdef*' '*abcdef0123456789abcdef0123456789abcdef' 'abcdef0123456789abcdef0123456789abcdef-x' 'abcdef012345' 'abc def0123456789abcdef0123456789abcdef'; do
    reset_real; set_env "${gw_mode_env[@]}" "SPARK_CONNECT_GATEWAY_TOKEN=$tk"
    real_refusal "gateway token '$tk'" 'SPARK_CONNECT_GATEWAY_TOKEN must be at least 32 letters or digits'
  done
  reset_real; set_env "${gw_mode_env[@]}" SPARK_CONNECT_GATEWAY_TOKEN=AbCdEf0123456789aBcDeF0123456789ZZ
  real_case "gateway token of 34 mixed-case letters and digits (valid)" pass
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_PASSWORD=0123456789abcdef0123456
  real_refusal "gateway password of 23 characters" 'GATEWAY_PASSWORD must be at least 24 characters'
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_PASSWORD=0123456789abcdef01234567
  real_case "gateway password of 24 characters (valid)" pass
  reset_real; set_env SPARK_CONNECT_GATEWAY_TOKEN='*' GATEWAY_PASSWORD=short
  real_case "a weak token and password are not judged while the gateway is off" pass
  # The refusals name the variable and never print its value.
  reset_real; set_env "${gw_mode_env[@]}" GATEWAY_PASSWORD=sEcr3tvalueXYZ
  leak="$(cd "$real" && env -i PATH="$dockerdir:/usr/bin:/bin" HOME="$HOME" bash scripts/check-pins.sh 2>&1)"; cases_run=$((cases_run + 1))
  if grep -q 'sEcr3tvalueXYZ' <<<"$leak"; then failures=$((failures + 1)); echo "  FAIL  a refusal printed the value of GATEWAY_PASSWORD"
  else echo "  ok    a refusal does not print the value of GATEWAY_PASSWORD"; fi
fi

if [ "$failures" -gt 0 ]; then echo "test-check-pins: $failures case(s) FAILED" >&2; exit 1; fi
echo "test-check-pins: all cases passed"
