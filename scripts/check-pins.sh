#!/usr/bin/env bash
# Guards the "single source of versions" and "secure by default" rules at run
# time (reusable by CI).
#
# Fails when:
#   (a) the .env FILE defines a key that versions.env declares, written as
#       KEY=, KEY =, KEY: or "export KEY" (a value there would beat the pin); or
#       the PROCESS ENVIRONMENT sets a versions.env key that the compose files
#       actually interpolate (shell variables win over the include env_file in
#       compose.yaml). Exported names that the compose files do not interpolate,
#       such as PYTHON_VERSION set by official images or CI, are harmless and
#       ignored; SPARK_VERSION and HIVE_VERSION ARE interpolated (image tags), so
#       an exported value of those is rejected;
#   (b) an image of the resolved configuration (all profiles) has no @sha256:
#       digest, or is not exactly one of the *_IMAGE values in versions.env.
#       The only exceptions are the images this repository builds, with the
#       exact tags flumendata.local/hive:<HIVE_VERSION> and
#       flumendata.local/spark:<SPARK_VERSION>, flumendata.local/tests:<SPARK_VERSION> and
#       flumendata.local/jupyter:<SPARK_VERSION> and
#       flumendata.local/superset:<SUPERSET_VERSION> and
#       flumendata.local/airflow:<AIRFLOW_VERSION> (values from versions.env);
#   (c) LOCAL_BIND_ADDRESS is not a loopback address (it publishes endpoints
#       that have no authentication), or RUSTFS_CORS_ORIGINS / PUBLIC_HOST
#       contains "*"; .env has a byte-order mark or a non-breaking space (forms
#       that hide a key from the text checks); versions.env defines a guarded
#       setting (it is loaded by every include);
#   (d) the RESOLVED configuration (`docker compose --profile '*' config`, what
#       Compose really uses, whatever the spelling in .env) publishes a port
#       wrongly: an empty, 0.0.0.0 or :: host_ip; a non-loopback host_ip for a
#       service that is not in the allow-list of natively authenticated services
#       (AUTH_SERVICES below: only those may use BIND_ADDRESS); any port of a
#       never-published service (postgres, hive-metastore, workers) or any
#       published/target port of the never-publish set (5432, 9083, 7077, 6066,
#       8081, 7078, 7079, 4040); or a resolved RUSTFS CORS origin containing "*".
#       Only keys and verdicts are printed, never resolved values (secrets).
#
# Usage: scripts/check-pins.sh        (needs .env for parts (b) and (c) of .env)
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f versions.env ] || { echo "check-pins: versions.env not found" >&2; exit 1; }

mapfile -t keys < <(sed -n 's/^\([A-Z][A-Z0-9_]*\)=.*/\1/p' versions.env)
mapfile -t pinned < <(sed -n 's/^[A-Z][A-Z0-9_]*_IMAGE=//p' versions.env)
# Variables the compose files interpolate (${NAME...}).
# The single quotes are intended: the patterns match a literal "${".
# shellcheck disable=SC2016
mapfile -t used < <(cat compose.yaml compose/*.yaml | grep -o '\${[A-Z][A-Z0-9_]*' | sed 's/^\${//' | sort -u)
bad=0

for k in "${keys[@]}"; do
  if [ -f .env ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?${k}[[:space:]]*[=:]" .env; then
    echo "check-pins: .env defines $k, which versions.env owns; remove it from .env" >&2
    bad=1
  fi
  if [ -n "${!k+x}" ]; then
    for u in "${used[@]}"; do
      if [ "$u" = "$k" ]; then
        echo "check-pins: $k is set in the process environment and would override versions.env; unset it" >&2
        bad=1
        break
      fi
    done
  fi
done

# Settings guarded by this script.
guarded=(LOCAL_BIND_ADDRESS BIND_ADDRESS RUSTFS_CORS_ORIGINS PUBLIC_HOST)

# A byte-order mark or a non-breaking space hides a key from the text checks below; reject
# them instead of guessing how Compose treats them.
if [ -f .env ]; then
  if LC_ALL=C grep -q $'\xEF\xBB\xBF' .env; then
    echo "check-pins: .env starts with a byte-order mark (UTF-8 BOM); save it without one" >&2
    bad=1
  fi
  if LC_ALL=C grep -q $'\xC2\xA0' .env; then
    echo "check-pins: .env contains a non-breaking space; use plain spaces" >&2
    bad=1
  fi
fi

# versions.env is loaded by every include: it must not carry a guarded setting.
for g in "${guarded[@]}"; do
  if grep -Eq "^[[:space:]]*(export[[:space:]]+)?${g}[[:space:]]*[=:]" versions.env; then
    echo "check-pins: versions.env defines $g, a guarded setting that belongs to .env" >&2
    bad=1
  fi
done

# Lines of .env that define a key, in every form Compose accepts: "KEY=", "KEY:",
# "export KEY=" and leading whitespace (the same pattern as part (a) above).
env_defs() {
  [ -f .env ] || return 0
  grep -E "^[[:space:]]*(export[[:space:]]+)?${1}[[:space:]]*[=:]" .env || true
}

# Effective value of a setting, as Compose reads it: the process environment wins
# over .env, and within .env the LAST definition wins. The value is trimmed, a
# trailing " # comment" of an unquoted value is dropped and one pair of quotes removed.
setting() {
  if [ -n "${!1+x}" ]; then printf '%s' "${!1}"; return; fi
  local line v
  line="$(env_defs "$1" | tail -n 1)"
  [ -n "$line" ] || return 0
  v="${line#*[=:]}"
  v="$(sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' <<<"$v")"
  case "$v" in
    \"*\") v="${v#\"}"; v="${v%\"}" ;;
    \'*\') v="${v#\'}"; v="${v%\'}" ;;
    *) v="$(sed -e 's/[[:space:]]\{1,\}#.*$//' -e 's/[[:space:]]*$//' <<<"$v")" ;;
  esac
  printf '%s' "$v"
}

# A guarded setting must be defined at most once: with two definitions the one the
# guard reads and the one Compose uses could differ.
for g in "${guarded[@]}"; do
  n="$(env_defs "$g" | wc -l)"
  if [ "$n" -gt 1 ]; then
    echo "check-pins: $g is defined $n times in .env; define it once" >&2
    bad=1
  fi
done

lba="$(setting LOCAL_BIND_ADDRESS)"
case "$lba" in
  ""|::1|\[::1\]) ;;
  *) if ! grep -Eq '^127(\.[0-9]{1,3}){3}$' <<<"$lba"; then
       echo "check-pins: LOCAL_BIND_ADDRESS='$lba' is not a loopback address (127.0.0.0/8 or ::1); those endpoints have no authentication" >&2
       bad=1
     fi ;;
esac
cors="$(setting RUSTFS_CORS_ORIGINS)"
case "$cors" in
  *\**) echo "check-pins: RUSTFS_CORS_ORIGINS must not contain '*'" >&2; bad=1 ;;
esac
# PUBLIC_HOST feeds the default CORS origin (http://<PUBLIC_HOST>:<port>).
case "$(setting PUBLIC_HOST)" in
  *\**) echo "check-pins: PUBLIC_HOST must not contain '*' (it builds the default CORS origin)" >&2; bad=1 ;;
esac

# Natively authenticated services: the only ones that may publish on BIND_ADDRESS (LAN).
# Everything else is a no-authentication endpoint and may only publish on loopback.
# Extend this list when a service with its own login joins the stack (jupyterlab, superset,
# airflow, the Caddy gateway). Superset (`superset`) and Airflow (`airflow`: one container with the
# api-server, scheduler, dag-processor and triggerer) may publish on BIND_ADDRESS; their one-shots
# `superset-init` and `airflow-init` publish nothing (NEVER_SERVICES below).
AUTH_SERVICES="rustfs,jupyterlab,superset,airflow,caddy,gateway"
# Never published, whatever the host_ip: services (regex) and ports.
NEVER_SERVICES='^(postgres|postgres-init|hive-metastore|storage-init|superset-init|airflow-init|tests|pipeline|spark-worker-[0-9]+)$'
NEVER_PORTS="5432 9083 7077 6066 8081 7078 7079 4040"

# Verdicts on the resolved configuration; prints "service: problem" lines, never values.
resolved_verdicts() {
  awk -v auth="$AUTH_SERVICES" -v never_svc="$NEVER_SERVICES" -v never_ports="$NEVER_PORTS" '
    function flush() {
      if (inport) {
        n_ports++
        if (svc ~ never_svc) print svc ": must not publish any port"
        if ((" " never_ports " ") ~ (" " target " ") || (" " never_ports " ") ~ (" " published " "))
          print svc ": publishes a port of the never-publish set (target " target ", published " published ")"
        if (hostip == "" || hostip == "0.0.0.0" || hostip == "::" || hostip == "[::]")
          print svc ": publishes " target " on all interfaces (empty or wildcard host_ip)"
        else if (hostip !~ /^127(\.[0-9]+){3}$/ && hostip != "::1" && hostip != "[::1]" && index("," auth ",", "," svc ",") == 0)
          print svc ": has no native authentication, so port " target " may only be published on loopback"
      }
      inport = 0; hostip = ""; target = ""; published = ""
    }
    # The smoke-test container (H7 of docs/reference/compatibility.md) runs untrusted-by-default
    # test code with the workload key: read-only root, no capabilities (cap_drop ALL, no cap_add),
    # not privileged, not root, only the default (client) network, no Docker socket and exactly
    # one bind mount: ./tests (the tests directory of the repository) on /tests, read-only.
    # The Declarative Pipelines client (`pipeline`, a Spark Connect client run by
    # `just pipeline-run`) gets the same guard, with ./pipelines on /pipelines as its one mount.
    function guarded(s) { return s == "tests" || s == "pipeline" }
    function want_dir() { return svc == "tests" ? "tests" : "pipelines" }
    function fin_bind(   d) {
      d = want_dir()
      if (b_open && b_type == "bind") { t_binds++; if (b_target == "/" d && b_ro && b_src ~ ("/" d "$")) t_goodbinds++ }
      b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0
    }
    function check_tests() {
      if (!guarded(svc)) return
      fin_bind()
      if (t_capadd) print svc ": cap_add is not allowed"
      if (t_priv) print svc ": must not be privileged"
      if (t_root) print svc ": must not run as root (user " t_user ")"
      if (t_net != "") print svc ": joins the network(s)" t_net " (only default, the client network, is allowed)"
      if (t_binds != 1 || t_goodbinds != 1) print svc ": must have exactly one bind mount, ./" want_dir() " on /" want_dir() " read-only (found " t_binds ", valid " t_goodbinds ")"
      if (!t_ro) print svc ": the root filesystem must be read_only"
      if (!t_capall) print svc ": cap_drop must contain ALL"
      if (t_sock) print svc ": mounts the Docker socket"
    }
    /^services:/ { ins = 1; next }
    /^[A-Za-z]/ { flush(); check_tests(); svc = ""; ins = 0 }
    ins && /^  [A-Za-z0-9_.-]+:[ ]*$/ { flush(); check_tests(); svc = $1; sub(/:$/, "", svc); sect = ""; n_svc++; t_ro = 0; t_capall = 0; t_sock = 0; t_binds = 0; t_goodbinds = 0; t_capadd = 0; t_priv = 0; t_root = 0; t_user = ""; t_net = ""; b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0; next }
    ins && guarded(svc) &&/^    read_only:[ ]*true/ { t_ro = 1 }
    ins && guarded(svc) &&sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { t_capall = 1 }
    ins && guarded(svc) &&sect == "volumes" && /docker\.sock/ { t_sock = 1 }
    ins && guarded(svc) &&/^    privileged:[ ]*true/ { t_priv = 1 }
    ins && guarded(svc) &&/^    user:/ {
      t_user = $2; gsub(/["\047]/, "", t_user); split(t_user, u, ":")
      if (u[1] == "0" || u[1] == "root") t_root = 1
    }
    ins && guarded(svc) &&sect == "cap_add" && /^      - / { t_capadd = 1 }
    ins && guarded(svc) &&sect == "networks" && /^      [A-Za-z0-9_.-]+:/ {
      nn = $1; sub(/:$/, "", nn); if (nn != "default") t_net = t_net " " nn
    }
    ins && guarded(svc) &&sect == "volumes" && /^      - / { fin_bind(); b_open = 1 }
    ins && guarded(svc) &&sect == "volumes" && /^      - type:/ { b_type = $3 }
    ins && guarded(svc) &&sect == "volumes" && /^        type:/ { b_type = $2 }
    ins && guarded(svc) &&sect == "volumes" && /^        target:/ { b_target = $2 }
    ins && guarded(svc) &&sect == "volumes" && /^        source:/ { b_src = $2 }
    ins && guarded(svc) &&sect == "volumes" && /^        read_only:[ ]*true/ { b_ro = 1 }
    ins && /^    network_mode:/ {
      mode = $2; gsub(/["\047]/, "", mode)
      if (mode == "host") print svc ": network_mode host exposes every listener on all interfaces (no ports entry needed)"
    }
    ins && /^    [A-Za-z_]+:/ { flush(); sect = $1; sub(/:.*/, "", sect); next }
    ins && sect == "ports" {
      line = $0
      if (line ~ /^      - /) { flush(); inport = 1 }
      sub(/^[ ]*(- )?/, "", line)
      if (line ~ /^host_ip:/) { sub(/^host_ip:[ ]*/, "", line); gsub(/["\047]/, "", line); hostip = line }
      else if (line ~ /^target:/) { sub(/^target:[ ]*/, "", line); gsub(/["\047]/, "", line); target = line }
      else if (line ~ /^published:/) { sub(/^published:[ ]*/, "", line); gsub(/["\047]/, "", line); published = line }
      next
    }
    ins && sect == "environment" && /^      RUSTFS_(CONSOLE_)?CORS_ALLOWED_ORIGINS:/ {
      key = $1; sub(/:$/, "", key)
      if (index($0, "*") > 0) print svc ": " key " contains \"*\" (resolved CORS origin)"
      next
    }
    END {
      flush(); check_tests()
      if (n_svc == 0) print "the resolved configuration has no services"
    }' <<<"$1"
}

if [ -f .env ]; then
  hive_v="$(sed -n 's/^HIVE_VERSION=//p' versions.env | head -n 1)"
  spark_v="$(sed -n 's/^SPARK_VERSION=//p' versions.env | head -n 1)"
  superset_v="$(sed -n 's/^SUPERSET_VERSION=//p' versions.env | head -n 1)"
  airflow_v="$(sed -n 's/^AIRFLOW_VERSION=//p' versions.env | head -n 1)"
  images="$(docker compose --profile '*' config --images)" \
    || { echo "check-pins: docker compose config failed" >&2; exit 1; }
  while IFS= read -r img; do
    [ -n "$img" ] || continue
    if [ "$img" = "flumendata.local/hive:$hive_v" ] || [ "$img" = "flumendata.local/spark:$spark_v" ] \
      || [ "$img" = "flumendata.local/tests:$spark_v" ] || [ "$img" = "flumendata.local/jupyter:$spark_v" ] \
      || { [ -n "$superset_v" ] && [ "$img" = "flumendata.local/superset:$superset_v" ]; } \
      || { [ -n "$airflow_v" ] && [ "$img" = "flumendata.local/airflow:$airflow_v" ]; }; then
      continue
    fi
    case "$img" in
      *@sha256:*) ;;
      *) echo "check-pins: image '$img' has no @sha256: digest" >&2; bad=1; continue ;;
    esac
    found=0
    for p in "${pinned[@]}"; do [ "$img" = "$p" ] && { found=1; break; }; done
    if [ "$found" -eq 0 ]; then
      echo "check-pins: image '$img' is not a *_IMAGE value of versions.env" >&2
      bad=1
    fi
  done <<< "$images"

  # What Compose really resolves (all profiles), whatever the spelling in .env.
  resolved="$(docker compose --profile '*' config --format yaml)" \
    || { echo "check-pins: docker compose config failed" >&2; exit 1; }
  verdicts="$(resolved_verdicts "$resolved")"
  unset resolved
  if [ -n "$verdicts" ]; then
    while IFS= read -r v; do echo "check-pins: resolved config: $v" >&2; done <<<"$verdicts"
    bad=1
  fi
else
  echo "check-pins: .env not found, skipping the image check (run 'just init')" >&2
fi

[ "$bad" -eq 0 ] && echo "check-pins: ok"
exit "$bad"
