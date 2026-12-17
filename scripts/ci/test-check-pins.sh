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
cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$work/"
cp "$REPO_ROOT"/compose/*.yaml "$work/compose/"
# Stub for the text-layer cases: `config --images` prints no image, and `config --format yaml`
# prints a fixed, safe resolved configuration (so the resolved-config layer has input).
cat >"$work/fixture.yaml" <<'EOF'
services:
  postgres:
    image: x
  rustfs:
    environment:
      RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS: http://localhost:9001
      RUSTFS_CORS_ALLOWED_ORIGINS: http://localhost:9001
    ports:
      - mode: ingress
        host_ip: 127.0.0.1
        target: 9000
        published: "9000"
        protocol: tcp
  spark-connect:
    ports:
      - mode: ingress
        host_ip: 127.0.0.1
        target: 15002
        published: "15002"
        protocol: tcp
  spark-worker-1:
    image: x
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
else
  real="$(mktemp -d)"
  trap 'rm -rf "$work" "$real"' EXIT
  dockerdir="$(dirname "$(command -v docker)")"
  mkdir -p "$real/scripts"
  cp "${CHECK_PINS_SCRIPT:-$REPO_ROOT/scripts/check-pins.sh}" "$real/scripts/check-pins.sh"
  cp "$REPO_ROOT/versions.env" "$REPO_ROOT/compose.yaml" "$REPO_ROOT/.env.example" "$real/"

  reset_real() { # fresh compose files and a .env made of .env.example with empty secrets filled
    rm -rf "$real/compose" "$real/conf"
    cp -R "$REPO_ROOT/compose" "$REPO_ROOT/conf" "$real/"
    cp "$REPO_ROOT/versions.env" "$real/versions.env"
    sed 's/^\([A-Z0-9_]*\)=$/\1=x/' "$real/.env.example" >"$real/.env"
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
    if { [ "$want" = pass ] && [ "$rc" -eq 0 ]; } || { [ "$want" = fail ] && [ "$rc" -ne 0 ]; }; then
      printf '  ok    %s\n' "$name"
    else
      printf '  FAIL  %s (expected %s, exit %s)\n' "$name" "$want" "$rc"
      printf '%s\n' "$out" | sed 's/^/        /'
      failures=$((failures + 1))
    fi
  }
  # mutate_compose <file> <sed expression> <fixed text that must be present>: skip (return 1)
  # when the compose file no longer contains the line the case rewrites.
  mutate_compose() {
    if ! grep -qF -- "$3" "$real/compose/$1"; then
      echo "  note  compose/$1 no longer contains '$3': case skipped"; return 1
    fi
    sed -i "$2" "$real/compose/$1"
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
  # network_mode host: every listener is exposed with no ports entry (the networks key is
  # renamed away, because Compose refuses the two together).
  reset_real; mutate_compose catalog.yaml 's|^    networks:$|    network_mode: host\n    x-was-networks:|' '    networks:' \
    && real_case "network_mode host on a service" fail
fi

if [ "$failures" -gt 0 ]; then echo "test-check-pins: $failures case(s) FAILED" >&2; exit 1; fi
echo "test-check-pins: all cases passed"
