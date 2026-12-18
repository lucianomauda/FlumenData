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
#       flumendata.local/bench:<SPARK_VERSION> and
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
#       never-published service (postgres, hive-metastore, workers,
#       docker-socket-proxy) or any published/target port of the never-publish
#       set (5432, 9083, 7077, 6066, 8081, 7078, 7079, 4040, 2375, 2376); or a
#       resolved RUSTFS CORS origin containing "*"; or the host paths the stack
#       reads are not an allowlist: every bind `source`, `driver_opts` `device`
#       and `file` of configs and secrets must lie inside the project directory
#       or DATA_DIR, written plainly (no `..`, `//` or `/.` component), the one
#       exception being the Docker socket mounted by docker-socket-proxy; no other
#       text of the resolved configuration names docker.sock; `network_mode` is
#       only `none`; no `use_api_socket`, no `volumes_from`; exactly one network
#       is named flumendata_internal, it is `internal: true`, and only airflow
#       and docker-socket-proxy join it (the proxy joins nothing else); the proxy
#       has exactly the expected command and its one mount; bench-runner
#       publishes nothing and is not privileged, not root, with no cap_add;
#       bench-datagen (the TPC-H data generator) publishes nothing, is not
#       privileged, not root, has no cap_add, cap_drop ALL, a read-only root,
#       only the default network, and neither the RustFS root account nor the
#       read-only benchmark key in its environment.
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
# docker-socket-proxy (no authentication, a Docker API behind it) and its ports 2375/2376 are never published;
# bench-runner is started through that proxy and never published either.
NEVER_SERVICES='^(postgres|postgres-init|hive-metastore|storage-init|superset-init|airflow-init|tests|pipeline|docker-socket-proxy|bench-runner|bench-datagen|spark-worker-[0-9]+)$'
NEVER_PORTS="5432 9083 7077 6066 8081 7078 7079 4040 2375 2376"
# The command of docker-socket-proxy, one flag per line (compose/orchestration.yaml). The allowlist is the two
# patterns: an exact container name, an anchored path. Any other flag (a wider -allowPOST, -allowfrom=0.0.0.0/0,
# -allowbindmountfrom) is a change to this file too.
PROXY_COMMAND='-listenip=0.0.0.0
-proxyport=2375
-allowfrom=airflow
-allowhealthcheck
-watchdoginterval=10
-loglevel=INFO
-allowGET=^/containers/flumendata-bench-runner-1/(json|logs)$$
-allowPOST=^/containers/flumendata-bench-runner-1/(start|stop)$$'
# Where a bind mount, a device or a file may come from: the project directory (this script runs in it) and DATA_DIR.
# DATA_DIR is made absolute the way Compose reads it (relative to the project directory).
data_dir="$(setting DATA_DIR)"
case "${data_dir:-./data}" in /*) DATA_ROOT="${data_dir:-./data}" ;; *) DATA_ROOT="$PWD/${data_dir:-./data}" ;; esac
DATA_ROOT="$(sed -e 's|/\./|/|g' -e 's|/\.$||' -e 's|/*$||' <<<"$DATA_ROOT")"

# Verdicts on the resolved configuration; prints "service: problem" lines, never values.
resolved_verdicts() {
  PROXY_COMMAND="$PROXY_COMMAND" awk -v proj="$PWD" -v data="$DATA_ROOT" -v auth="$AUTH_SERVICES" -v never_svc="$NEVER_SERVICES" -v never_ports="$NEVER_PORTS" '
    # A host path is allowed when it is written plainly (absolute, no `..` or `.` component, no `//`) and lies
    # inside the project directory or DATA_DIR (never the directory itself).
    function path_ok(p) {
      if (p !~ /^\// || p ~ /\/\// || p ~ /\/\.\.?(\/|$)/) return 0
      return index(p, proj "/") == 1 || index(p, data "/") == 1
    }
    function unquote(v) { gsub(/["\047]/, "", v); return v }
    # One entry of `volumes:` of a service is complete.
    function fin_vol() {
      if (v_open) {
        n_vol[svc]++
        if (v_type == "bind") {
          if (svc == "docker-socket-proxy") {
            if (v_target != "/var/run/docker.sock" || !v_ro || v_src !~ /^\/[^ ]*\.sock$/ || v_src ~ /\/\.\.?(\/|$)|\/\//)
              print svc ": its one mount must be the Docker socket on /var/run/docker.sock, read-only"
          } else if (!path_ok(v_src)) print svc ": the bind mount on " v_target " does not come from inside the project directory or DATA_DIR (or is written with .., // or a . component)"
        }
      }
      v_open = 0; v_type = ""; v_src = ""; v_target = ""; v_ro = 0
    }
    function flush() {
      fin_vol()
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
    # not privileged, not root, only the default (client) network, no Docker socket and exactly one
    # bind mount, ./tests (the tests directory of the repository) on /tests, read-only (plus ./dags on /dags,
    # read-only, for the tests of the DAG helpers, and nothing else).
    # The Declarative Pipelines client (`pipeline`, a Spark Connect client run by
    # `just pipeline-run`) gets the same guard, with ./pipelines on /pipelines as its one mount.
    function guarded(s) { return s == "tests" || s == "pipeline" }
    function want_dir() { return svc == "tests" ? "tests" : "pipelines" }
    function fin_bind(   d) {
      d = want_dir()
      if (b_open && b_type == "bind") {
        t_binds++
        if (b_target == "/" d && b_ro && b_src ~ ("/" d "$")) { t_goodbinds++; t_main++ }
        # The unit tests of the DAG helpers (tests/test_12_retry_helper.py) import dags/fd_lib: read-only, nothing else.
        else if (svc == "tests" && b_target == "/dags" && b_ro && b_src ~ /\/dags$/) t_goodbinds++
      }
      b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0
    }
    function check_tests() {
      if (!guarded(svc)) return
      fin_bind()
      if (t_capadd) print svc ": cap_add is not allowed"
      if (t_priv) print svc ": must not be privileged"
      if (t_root) print svc ": must not run as root (user " t_user ")"
      if (t_net != "") print svc ": joins the network(s)" t_net " (only default, the client network, is allowed)"
      if (t_binds != t_goodbinds || t_main != 1) print svc ": must have ./" want_dir() " on /" want_dir() " read-only as its bind mount" (svc == "tests" ? ", and only ./dags on /dags read-only besides" : "") " (found " t_binds ", valid " t_goodbinds ", main " t_main ")"
      if (!t_ro) print svc ": the root filesystem must be read_only"
      if (!t_capall) print svc ": cap_drop must contain ALL"
      if (t_sock) print svc ": mounts the Docker socket"
    }
    /^services:/ { ins = 1; top = "services"; next }
    /^[A-Za-z]/ { flush(); check_tests(); svc = ""; ins = 0; top = $1; sub(/:.*/, "", top) }
    # The Docker socket is named nowhere in the resolved configuration but in the one mount of the proxy.
    /docker\.sock/ && !(svc == "docker-socket-proxy" && sect == "volumes") { print (svc == "" ? "(top level)" : svc) ": names docker.sock (only the one mount of docker-socket-proxy may)" }
    # Top level: host paths of volumes (driver_opts device) and of configs and secrets (file) follow the
    # allowlist of the bind mounts; the networks are collected for the verdicts at the end.
    # No volume of this stack has driver_opts: with them a named volume can be a host directory (o: bind, overlay).
    top == "volumes" && /^    driver_opts:/ { print "volumes: driver_opts is not allowed (a named volume must not be a directory of the host)" }
    # Compose prints a key in quotes when YAML could read it as something else ("on", "123"): the rules below would
    # not see it, so it is refused.
    (ins || top == "networks") && /^  ["\047]/ { print top ": the name " unquote($1) " needs quotes in YAML: use a plain name" }
    ins && sect == "networks" && /^      ["\047]/ { print svc ": joins a network whose name needs quotes in YAML: use a plain name" }
    (top == "configs" || top == "secrets") && /^    file:/ { if (!path_ok(unquote($2))) print top ": a file is not inside the project directory or DATA_DIR" }
    top == "networks" && /^  [A-Za-z0-9_.-]+:/ { nkey = $1; sub(/:$/, "", nkey) }
    top == "networks" && /^    name:/ { nname[nkey] = unquote($2) }
    top == "networks" && /^    internal:[ ]*true/ { ninternal[nkey] = 1 }
    ins && /^  [A-Za-z0-9_.-]+:[ ]*$/ { flush(); check_tests(); svc = $1; sub(/:$/, "", svc); seen[svc] = 1; sect = ""; n_svc++; t_ro = 0; t_capall = 0; t_sock = 0; t_binds = 0; t_goodbinds = 0; t_main = 0; t_capadd = 0; t_priv = 0; t_root = 0; t_user = ""; t_net = ""; b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0; next }
    ins && guarded(svc) &&/^    read_only:[ ]*true/ { t_ro = 1 }
    ins && guarded(svc) &&sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { t_capall = 1 }
    ins && guarded(svc) &&sect == "volumes" && /docker\.sock/ { t_sock = 1 }
    # Bind mounts (every service): the source must come from the allowlist of path_ok(). Airflow never has the
    # Docker socket: it reaches Docker through the proxy, which mounts it as its one mount.
    ins && sect == "volumes" && /^      - / { fin_vol(); v_open = 1 }
    ins && sect == "volumes" && /^      - type:/ { v_type = $3 }
    ins && sect == "volumes" && /^        type:/ { v_type = $2 }
    ins && sect == "volumes" && /^        target:/ { v_target = unquote($2) }
    ins && sect == "volumes" && /^        source:/ { v_src = unquote($2) }
    ins && sect == "volumes" && /^        read_only:[ ]*true/ { v_ro = 1 }
    # Networks are compared by their resolved name at the end: the network named flumendata_internal is joined
    # by airflow and docker-socket-proxy ONLY, and the proxy joins nothing else (no route from JupyterLab,
    # Superset or the databases to the Docker API).
    ins && sect == "networks" && /^      [A-Za-z0-9_.-]+:/ { net = $1; sub(/:$/, "", net); joins[svc " " net] = 1 }
    ins && svc == "docker-socket-proxy" && sect == "command" && /^      - / {
      c = $0; sub(/^      - /, "", c); sub(/^["\047]/, "", c); sub(/["\047]$/, "", c)
      cmd = (cmd == "" ? "" : cmd "\n") c
    }
    # The other conditions of H11: no environment (an SP_ALLOW_* variable widens the allowlist), no entrypoint, no
    # privilege; a read-only root and cap_drop ALL are required at the end. Compose prints `entrypoint: null` for none.
    ins && svc == "docker-socket-proxy" && /^    (environment|env_file|entrypoint|cap_add|devices|configs|secrets):/ {
      if ($2 != "null") { k = $1; sub(/:$/, "", k); print svc ": " k " is not allowed" }
    }
    ins && svc == "docker-socket-proxy" && /^    privileged:[ ]*true/ { print svc ": must not be privileged" }
    ins && svc == "docker-socket-proxy" && /^    read_only:[ ]*true/ { px_ro = 1 }
    ins && svc == "docker-socket-proxy" && sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { px_capall = 1 }
    # bench-runner: the container the proxy lets Airflow start. Its mounts follow the general rule above.
    ins && svc == "bench-runner" && /^    privileged:[ ]*true/ { print svc ": must not be privileged" }
    ins && svc == "bench-runner" && /^    user:/ { split(unquote($2), bu, ":"); if (bu[1] == "" || bu[1] == "0" || bu[1] == "root") print svc ": must not run as root" }
    ins && svc == "bench-runner" && sect == "cap_add" && /^      - / { print svc ": cap_add is not allowed" }
    # bench-datagen (the TPC-H data generator of `just bench-data`, task 4.1): a client of RustFS and Spark Connect with
    # the workload key. Not privileged, not root, no cap_add, cap_drop ALL, read-only root, the client network only,
    # and neither the RustFS root account nor the read-only benchmark key in its environment. Its volume is a named
    # volume (a bind mount follows the general rule above); the Docker socket is refused by the general rule.
    ins && svc == "bench-datagen" && /^    privileged:[ ]*true/ { print svc ": must not be privileged" }
    ins && svc == "bench-datagen" && /^    user:/ { split(unquote($2), du, ":"); if (du[1] == "" || du[1] == "0" || du[1] == "root") print svc ": must not run as root" }
    ins && svc == "bench-datagen" && sect == "cap_add" && /^      - / { print svc ": cap_add is not allowed" }
    ins && svc == "bench-datagen" && /^    read_only:[ ]*true/ { dg_ro = 1 }
    ins && svc == "bench-datagen" && sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { dg_capall = 1 }
    ins && svc == "bench-datagen" && sect == "networks" && /^      [A-Za-z0-9_.-]+:/ { dn = $1; sub(/:$/, "", dn); if (dn != "default") dg_net = dg_net " " dn }
    ins && svc == "bench-datagen" && sect == "environment" && /^      (RUSTFS_ROOT_[A-Z_]*|RUSTFS_ACCESS_KEY|RUSTFS_SECRET_KEY|ROOT_USER|ROOT_PASSWORD|BENCH_S3_[A-Z_]*):/ {
      dk = $1; sub(/:$/, "", dk); print svc ": must not receive " dk " (only the workload key)"
    }
    ins && /^    (use_api_socket|volumes_from):/ { k = $1; sub(/:$/, "", k); if (k == "volumes_from" || $2 == "true") print svc ": " k " is not allowed" }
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
    # network_mode: only none (host exposes every listener, service:/container: joins the network of another service).
    ins && /^    network_mode:/ { mode = unquote($2); if (mode != "none") print svc ": network_mode " mode " is not allowed (only none)" }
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
      # Networks by resolved name: exactly one is flumendata_internal, it is internal, airflow and the proxy only.
      for (n in nname) if (nname[n] == "flumendata_internal") { n_int++; ikey = n }
      if (n_int > 1) print "networks: more than one network is named flumendata_internal"
      if (n_int == 1 && !(ikey in ninternal)) print "networks: the network named flumendata_internal must have internal: true"
      for (j in joins) {
        split(j, jp, " ")
        if (nname[jp[2]] == "flumendata_internal") {
          if (jp[1] != "airflow" && jp[1] != "docker-socket-proxy") print jp[1] ": joins the internal network (only airflow and docker-socket-proxy may)"
        } else if (jp[1] == "docker-socket-proxy") print jp[1] ": joins a network that is not the internal one (only internal is allowed)"
      }
      if ("bench-datagen" in seen) {
        if (!dg_ro) print "bench-datagen: the root filesystem must be read_only"
        if (!dg_capall) print "bench-datagen: cap_drop must contain ALL"
        if (dg_net != "") print "bench-datagen: joins the network(s)" dg_net " (only default, the client network, is allowed)"
      }
      if ("docker-socket-proxy" in seen) {
        if (cmd != ENVIRON["PROXY_COMMAND"]) print "docker-socket-proxy: its command is not the expected one (the two allowlist patterns and the six flags of scripts/check-pins.sh)"
        if (n_vol["docker-socket-proxy"] != 1) print "docker-socket-proxy: it must have exactly one mount (the Docker socket)"
        if (!px_ro) print "docker-socket-proxy: the root filesystem must be read_only"
        if (!px_capall) print "docker-socket-proxy: cap_drop must contain ALL"
      }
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
      || [ "$img" = "flumendata.local/bench:$spark_v" ] \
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
