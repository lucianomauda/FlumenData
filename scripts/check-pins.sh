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
#       flumendata.local/airflow:<AIRFLOW_VERSION> and
#       flumendata.local/unitycatalog:<UNITYCATALOG_VERSION> (values from versions.env);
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
#       has exactly the expected command (the two exact runner names) and its
#       one mount; bench-runner, bench-runner-2 and bench-load run the engine-lab
#       image (by name, so a change of image cannot switch the rules off), publish
#       nothing and are not privileged, not root, with no cap_add;
#       bench-datagen (the TPC-H data generator) publishes nothing, is not
#       privileged, not root, has no cap_add, cap_drop ALL, a read-only root,
#       only the default network, and neither the RustFS root account nor the
#       read-only benchmark key in its environment;
#       every service on the engine-lab image (the generator, bench-runner,
#       bench-runner-2, bench-load) runs as exactly 10004:10004 with
#       no-new-privileges, a read-only root, cap_drop ALL, only the default
#       network, sized tmpfs, and at most the one bind mount ./bench read-only
#       (its source exactly <project>/bench, also for the tests container);
#       and, except the generator, holds no secret but the read-only benchmark
#       key (the loader none), by name and by resolved value against every
#       value that scripts/gen-secrets.sh generates, searched in EVERY line of
#       the resolved service (embedded values, command, entrypoint, labels,
#       healthcheck; names printed, never values);
#   (e) .env defines a variable that only `just bench-scenario` sets (SCENARIO_ONLY
#       below: the budget of a benchmark scenario must never be permanent);
#   (f) the GATEWAY (task 5.1, ADR-008). The profile `gateway` in COMPOSE_PROFILES and the mode file
#       compose/gateway-mode.yaml in COMPOSE_FILE come together or not at all (`just gateway-on` writes both). In the
#       resolved configuration: `caddy` is the only service that publishes on GATEWAY_BIND_ADDRESS (and on nothing else),
#       and only on the ports 8443-8447; it is not root, has a read-only root filesystem, cap_drop ALL and no cap_add;
#       `superset` and `airflow` trust forwarded headers (SUPERSET_PROXY_TRUSTED_ADDR, AIRFLOW_PROXY_HEADERS,
#       FORWARDED_ALLOW_IPS) if and only if the mode is on, and then publish no port; the address they trust is the fixed
#       address of caddy on the `gateway` network, never `*`; the networks `gateway` and `edge` have only their members
#       (caddy, superset, airflow; caddy, gateway-probe) and `gateway-probe` joins `edge` only; both are `internal: true`;
#       caddy has a CPU limit; the address of caddy lies inside GATEWAY_SUBNET and outside GATEWAY_IP_RANGE (the pool
#       Docker hands out). With the mode on and a BIND_ADDRESS that is not loopback it WARNS (plain HTTP next to the gateway).
#       Only keys and verdicts are printed, never resolved values (secrets).
#   (g) task 5.2 hardening. Mount sources are judged by their REAL path (`realpath -m`, symlinks followed). DATA_DIR is
#       never `/`, a system directory (/etc, /usr, /var, /bin, /sbin, /lib*, /boot, /dev, /proc, /sys, /run, /root, /opt,
#       /srv, /tmp), the home directory, the project directory or a parent of it (a subdirectory of any of them, except
#       the pseudo and program directories, is fine). A natively authenticated service publishes only on loopback or
#       BIND_ADDRESS. EVERY service is not privileged, has no-new-privileges and cap_drop ALL, has no cap_add and no root
#       `user:`, except the two commented exceptions (ROOT_OK, CAPADD_OK below); HOST_UID=0 is therefore refused.
#       `unity-catalog` joins the cluster network and no other. The gateway's inputs are validated (PUBLIC_HOST a host
#       name or IP, GATEWAY_USER [A-Za-z0-9._-]+, and with the gateway on a token of 32+ letters and digits and a
#       password of 24+ characters; names only, never values).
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
guarded=(LOCAL_BIND_ADDRESS BIND_ADDRESS GATEWAY_BIND_ADDRESS RUSTFS_CORS_ORIGINS PUBLIC_HOST)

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

# env_defs (the lines of .env that define a key, in every form Compose accepts: "KEY=", "KEY:", "export KEY=" and
# leading whitespace, the same pattern as part (a) above) and setting (the effective value as Compose reads it: the
# process environment wins over .env, the LAST definition within .env wins) live in scripts/env-setting.sh, which the
# recipes that read DATA_DIR use as well.
# shellcheck source=scripts/env-setting.sh
. scripts/env-setting.sh

# A guarded setting must be defined at most once: with two definitions the one the
# guard reads and the one Compose uses could differ.
for g in "${guarded[@]}"; do
  n="$(env_defs "$g" | wc -l)"
  if [ "$n" -gt 1 ]; then
    echo "check-pins: $g is defined $n times in .env; define it once" >&2
    bad=1
  fi
done

# Variables that only `just bench-scenario` (and the bench recipes) set, in the environment of ONE command: in .env they
# would be permanent, `just up` could never restore the defaults, and a round would run on a stack nobody sized. The
# knobs a user may set (SPARK_WORKER_CORES, SPARK_WORKER_MEM_LIMIT, SPARK_EXECUTOR_MEMORY, RUSTFS_MEM_LIMIT, ...) are
# not in this list.
SCENARIO_ONLY=(
  BENCH_SCENARIO BENCH_RUSTFS_MEM_LIMIT BENCH_GIT_COMMIT BENCH_GIT_DIRTY BENCH_PACKAGE_SHA256 BENCH_IMAGE
  BENCH_IMAGE_REVISION SPARK_CONNECT_MEM_LIMIT SPARK_CONNECT_MEMSWAP_LIMIT SPARK_CONNECT_CPUS SPARK_DRIVER_MEMORY
  SPARK_WORKER_MEMSWAP_LIMIT SPARK_WORKER_CPUS TRINO_MEM_LIMIT TRINO_MEMSWAP_LIMIT TRINO_CPUS TRINO_JVM_CONFIG
  TRINO_CONFIG_PROPERTIES
)
for s in "${SCENARIO_ONLY[@]}"; do
  if [ -n "$(env_defs "$s")" ]; then
    echo "check-pins: .env defines $s, which only 'just bench-scenario' sets (in the environment of one command); remove it" >&2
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
# The gateway mode: the profile and the mode file (COMPOSE_FILE) must both be there or both be absent. The profile
# without the file would start Caddy with Superset and Airflow still on their own ports and without proxy trust; the file
# without the profile would leave Superset and Airflow with no way in.
gw_profile=0
IFS=, read -r -a gw_profiles <<<"$(setting COMPOSE_PROFILES)"
for gw_p in ${gw_profiles[@]+"${gw_profiles[@]}"}; do
  [ "$(sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' <<<"$gw_p")" != gateway ] || gw_profile=1
done
gw_mode=0
if gateway_mode; then gw_mode=1; fi
if [ "$gw_profile" -ne "$gw_mode" ]; then
  if [ "$gw_profile" -eq 1 ]; then
    echo "check-pins: COMPOSE_PROFILES has the gateway profile but COMPOSE_FILE lacks compose/gateway-mode.yaml; run 'just gateway-on'" >&2
  else
    echo "check-pins: COMPOSE_FILE names compose/gateway-mode.yaml but COMPOSE_PROFILES lacks the gateway profile; run 'just gateway-off' (or 'just gateway-on')" >&2
  fi
  bad=1
fi
gba="$(setting GATEWAY_BIND_ADDRESS)"; gba="${gba:-127.0.0.1}"
ba="$(setting BIND_ADDRESS)"; ba="${ba:-127.0.0.1}"
# Not an error (the 1.x LAN setup is legitimate without the gateway), but with the gateway on it defeats its purpose:
# JupyterLab and the RustFS console and S3 API would be served in plain HTTP on the LAN next to the TLS gateway.
if [ "$gw_mode" -eq 1 ]; then
  case "$ba" in
    127.* | localhost | ::1 | "[::1]") ;;
    *) echo "check-pins: warning: the gateway mode is on but BIND_ADDRESS is $ba: JupyterLab and RustFS would be served in plain HTTP on that address; set BIND_ADDRESS=127.0.0.1 and put the LAN address in GATEWAY_BIND_ADDRESS" >&2 ;;
  esac
fi
cors="$(setting RUSTFS_CORS_ORIGINS)"
case "$cors" in
  *\**) echo "check-pins: RUSTFS_CORS_ORIGINS must not contain '*'" >&2; bad=1 ;;
esac
# PUBLIC_HOST feeds the default CORS origin (http://<PUBLIC_HOST>:<port>).
case "$(setting PUBLIC_HOST)" in
  *\**) echo "check-pins: PUBLIC_HOST must not contain '*' (it builds the default CORS origin)" >&2; bad=1 ;;
esac
# The gateway's inputs (task 5.2). The Caddyfile reads PUBLIC_HOST and GATEWAY_USER by text substitution BEFORE it is parsed
# (a space, a brace or a newline would change Caddy's configuration), and the Spark Connect token is the value of a header
# matcher, where `*` is a wildcard (a token that is, or ends in, `*` would accept any bearer token). conf/caddy/start.sh
# applies the same rules when the container starts. Only the NAME of the variable is printed, never its value.
re_ok() { LC_ALL=C grep -Eq -- "$2" <<<"$1"; }
# The project name is the `name:` of compose.yaml: COMPOSE_PROJECT_NAME (environment or .env) would rename the project, so
# `just clean --data` (which lists the volumes of THAT name) and `down -v` could mean different things, and the allowlist of
# docker-socket-proxy names its containers flumendata-bench-runner-1 and -2-1.
project_name="$(sed -n 's/^name:[[:space:]]*//p' compose.yaml | head -n 1)"
v="$(setting COMPOSE_PROJECT_NAME)"
if [ -n "$v" ] && [ "$v" != "${project_name:-flumendata}" ]; then
  echo "check-pins: COMPOSE_PROJECT_NAME must be unset or equal to the name of compose.yaml (${project_name:-flumendata}): the project name is fixed" >&2; bad=1
fi
v="$(setting PUBLIC_HOST)"
if [ -n "$v" ] && ! re_ok "$v" '^([A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?|\[[0-9A-Fa-f:.]{2,45}\])$'; then
  echo "check-pins: PUBLIC_HOST is not a host name or an IP address (letters, digits, '.', '-', '_'; an IPv6 address in [brackets])" >&2; bad=1
fi
v="$(setting GATEWAY_USER)"
if [ -n "$v" ] && ! re_ok "$v" '^[A-Za-z0-9._-]+$'; then
  echo "check-pins: GATEWAY_USER may contain only letters, digits, '.', '_' and '-'" >&2; bad=1
fi
if [ "$gw_profile" -eq 1 ] || [ "$gw_mode" -eq 1 ]; then
  # What scripts/gen-secrets.sh generates is 48 hexadecimal characters: a hand-written value may use any letter or digit.
  v="$(setting SPARK_CONNECT_GATEWAY_TOKEN)"
  if [ -n "$v" ] && ! re_ok "$v" '^[A-Za-z0-9]{32,}$'; then
    echo "check-pins: SPARK_CONNECT_GATEWAY_TOKEN must be at least 32 letters or digits (no '*' or any other character): run 'just init' on a new .env, or write a random value" >&2; bad=1
  fi
  v="$(setting GATEWAY_PASSWORD)"
  if [ -n "$v" ] && [ "${#v}" -lt 24 ]; then
    echo "check-pins: GATEWAY_PASSWORD must be at least 24 characters (it is the only thing between the LAN and Spark, Trino and the UIs)" >&2; bad=1
  fi
  unset v
fi

# Natively authenticated services: the only ones that may publish on BIND_ADDRESS (LAN).
# Everything else is a no-authentication endpoint and may only publish on loopback.
# Extend this list when a service with its own login joins the stack (jupyterlab, superset,
# airflow, caddy). Superset (`superset`) and Airflow (`airflow`: one container with the
# api-server, scheduler, dag-processor and triggerer) may publish on BIND_ADDRESS; their one-shots
# `superset-init` and `airflow-init` publish nothing (NEVER_SERVICES below). `caddy` is the gateway service (its
# own address, GATEWAY_BIND_ADDRESS, is checked on its own); "gateway" is a profile and a network, not a service.
# A service of this list publishes on loopback or on BIND_ADDRESS and on no other address.
AUTH_SERVICES="rustfs,jupyterlab,superset,airflow,caddy"
# The global hardening rule (every service of the resolved configuration, all profiles): not privileged,
# `no-new-privileges:true`, `cap_drop: ALL`, no cap_add, no host/shared namespace (pid, ipc, uts, userns_mode, cgroup),
# no devices, no sysctls, no security_opt but no-new-privileges, and a `user:` whose uid and gid are not root (`0`, `00`,
# `+0` and `root` all are). The images this repository builds may set no `user:` (their USER is checked by their
# verify-build scripts); every service on an image of another publisher MUST set an explicit non-root `user:`.
# No exception is needed for namespaces, devices, sysctls and security_opt. The exceptions below are explicit and each one
# has its reason:
#   ROOT_OK    postgres: the official entrypoint starts as root, chowns PGDATA and drops to the postgres user with gosu;
#              docker-socket-proxy: runs as 0:0 because the Docker socket of the host is root-owned (it publishes nothing,
#              joins only the internal network, has a read-only root, cap_drop ALL and an allowlist of two container
#              names: the other rules of this file).
#   CAPADD_OK  postgres only, and only these five capabilities: the same entrypoint (chown/chmod of the data
#              directory, then setuid/setgid to drop privileges). Every other service has no cap_add at all.
# HOST_UID=0 (FLUMEN_ALLOW_ROOT=1 at `just init`) turns the `user:` of rustfs, jupyterlab and caddy into root: refused here.
ROOT_OK="postgres,docker-socket-proxy"
CAPADD_OK="postgres"
CAPADD_ALLOWED="CHOWN DAC_OVERRIDE FOWNER SETGID SETUID"
# Never published, whatever the host_ip: services (regex) and ports.
# docker-socket-proxy (no authentication, a Docker API behind it) and its ports 2375/2376 are never published;
# bench-runner is started through that proxy and never published either.
NEVER_SERVICES='^(postgres|postgres-init|hive-metastore|storage-init|superset-init|airflow-init|tests|gateway-probe|pipeline|docker-socket-proxy|bench-runner|bench-runner-2|bench-load|bench-datagen|unity-catalog|spark-worker-[0-9]+)$'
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
-allowGET=^/containers/(flumendata-bench-runner-1|flumendata-bench-runner-2-1)/(json|logs)$$
-allowPOST=^/containers/(flumendata-bench-runner-1|flumendata-bench-runner-2-1)/(start|stop)$$'
# Every secret that scripts/gen-secrets.sh generates, with its value from the process environment or .env (the way Compose
# reads it): the service of the engine lab that is not the data generator may hold the read-only benchmark key and nothing else.
# The values go to awk through its environment and are never printed (the verdicts name the variable and the secret).
SECRET_PAIRS=""
if [ -f scripts/gen-secrets.sh ]; then
  while IFS= read -r secret_name; do
    secret_value="$(setting "$secret_name")"
    if [ "${#secret_value}" -ge 8 ]; then SECRET_PAIRS+="${secret_name}=${secret_value}"$'\n'; fi
  done < <(sed -n 's/^  "\([A-Z][A-Z0-9_]*\):[a-z0-9]*"$/\1/p' scripts/gen-secrets.sh)
fi
# Where a bind mount, a device or a file may come from: the project directory (this script runs in it) and DATA_DIR.
# DATA_DIR is made absolute the way Compose reads it (relative to the project directory).
data_dir="$(setting DATA_DIR)"
case "${data_dir:-./data}" in /*) DATA_ROOT="${data_dir:-./data}" ;; *) DATA_ROOT="$PWD/${data_dir:-./data}" ;; esac
DATA_ROOT="$(sed -e 's|/\./|/|g' -e 's|/\.$||' -e 's|/*$||' <<<"$DATA_ROOT")"
# DATA_DIR=/ strips to the empty string above, which every path would then "lie inside": it is a refusal of its own.
[ -n "$DATA_ROOT" ] || DATA_ROOT="/"
# The mounts are judged by their real path (symlinks followed; the path need not exist): the project directory and
# DATA_DIR are resolved the same way, so a DATA_DIR that is itself a symlink (a data disk, a worktree) keeps working.
PROJ_REAL="$(realpath -m -- "$PWD")"
DATA_REAL="$(realpath -m -- "$DATA_ROOT")"
# DATA_DIR is where RustFS and the notebooks write, and the root of what the stack may mount from the host: never the
# root of the filesystem, a system directory, the home directory itself (a subdirectory of it is fine), nor the
# project directory or one of its parents.
data_bad=""
case "$DATA_REAL" in
  /|/home|/etc|/usr|/var|/bin|/sbin|/lib|/lib32|/lib64|/libx32|/boot|/dev|/proc|/sys|/run|/root|/opt|/srv|/tmp) data_bad=1 ;;
  /etc/*|/usr/*|/bin/*|/sbin/*|/lib/*|/lib32/*|/lib64/*|/libx32/*|/boot/*|/dev/*|/proc/*|/sys/*) data_bad=1 ;;
esac
if [ -n "${HOME:-}" ] && [ "$DATA_REAL" = "$(realpath -m -- "$HOME")" ]; then data_bad=1; fi
if [ "$DATA_REAL" = "$PROJ_REAL" ] || [ "${PROJ_REAL#"${DATA_REAL%/}/"}" != "$PROJ_REAL" ]; then data_bad=1; fi
if [ -n "$data_bad" ]; then
  echo "check-pins: DATA_DIR resolves to $DATA_REAL, which is the filesystem root, a system directory, the home directory or the project directory (or a parent of it); use a dedicated directory (a subdirectory of your home is fine)" >&2
  bad=1
  # Nothing is allowed "inside" a refused DATA_DIR: the mounts under it are judged against the project directory only.
  DATA_ROOT=""; DATA_REAL=""
fi

# Verdicts on the resolved configuration; prints "service: problem" lines, never values.
resolved_verdicts() {
  PROXY_COMMAND="$PROXY_COMMAND" SECRET_PAIRS="$SECRET_PAIRS" awk -v proj="$PWD" -v data="$DATA_ROOT" -v rproj="$PROJ_REAL" -v rdata="$DATA_REAL" -v auth="$AUTH_SERVICES" -v never_svc="$NEVER_SERVICES" -v never_ports="$NEVER_PORTS" -v gba="$gba" -v ba="$ba" -v gwmode="$gw_mode" -v root_ok="$ROOT_OK" -v capadd_ok="$CAPADD_OK" -v capadd_allowed="$CAPADD_ALLOWED" '
    # The real path of a host path (symlinks followed, the path need not exist), cached. Callers have refused whitespace,
    # quotes and backslashes already (badpath); the quote test here only keeps the command below safe.
    function realp(p,   cmd, r) {
      if (p in rcache) return rcache[p]
      r = ""
      if (p !~ /\047/) {
        cmd = "realpath -m -- \047" p "\047"
        if ((cmd | getline r) <= 0) r = ""
        close(cmd)
      }
      rcache[p] = r
      return r
    }
    function inside(p, dir) { return dir != "" && index(p, dir "/") == 1 }
    # A host path is allowed when it is written plainly (absolute, no `..` or `.` component, no `//`), lies inside
    # the project directory or DATA_DIR (never the directory itself) AND still does once symlinks are resolved.
    function path_ok(p,   r) {
      if (p !~ /^\// || p ~ /\/\// || p ~ /\/\.\.?(\/|$)/ || badpath(p)) return 0
      if (!(inside(p, proj) || inside(p, data))) return 0
      r = realp(p)
      return r != "" && (inside(r, rproj) || inside(r, rdata))
    }
    function unquote(v) { gsub(/["\047]/, "", v); return v }
    # The WHOLE value of a `key: value` line (not awk field 2, which stops at the first blank), and whether a host path is
    # written in a way the rules below cannot judge: whitespace, a quote or a backslash in it (Compose prints such a name
    # unquoted, or folded over two lines; the engine mounts the whole of it). Such a path is refused before it is judged.
    function wholeval(line,   v) { v = line; sub(/^[ ]*[A-Za-z_]+:[ ]*/, "", v); sub(/[ \t]+$/, "", v); return v }
    function badpath(v) { return v ~ /[ \t"\047\\]/ }
    # Root as the runtime reads it: an empty name, `root`, or a number that is zero (`0`, `00`, `+0`: Atoi parses them all).
    function is_root(u) { return u == "" || u == "root" || u ~ /^[+-]?0+$/ }
    # An IPv4 address as a number, and whether one lies inside a CIDR block (-1 when either is not IPv4).
    function ip2n(a,   o) { if (split(a, o, ".") != 4) return -1; return ((o[1] * 256 + o[2]) * 256 + o[3]) * 256 + o[4] }
    function in_cidr(ip, cidr,   c, bits, size, base, n) {
      if (split(cidr, c, "/") != 2) return 0
      base = ip2n(c[1]); n = ip2n(ip); bits = c[2] + 0
      if (base < 0 || n < 0 || bits < 8 || bits > 32) return 0
      size = 2 ^ (32 - bits)
      return (int(n / size) == int(base / size))
    }
    # One entry of `volumes:` of a service is complete.
    function fin_vol() {
      if (v_open) {
        n_vol[svc]++
        if (v_type == "bind") {
          if (svc == "docker-socket-proxy") {
            if (v_target != "/var/run/docker.sock" || !v_ro || v_src !~ /^\/[^ ]*\.sock$/ || v_src ~ /\/\.\.?(\/|$)|\/\//)
              print svc ": its one mount must be the Docker socket on /var/run/docker.sock, read-only"
          } else if (!path_ok(v_src)) print svc ": the bind mount on " v_target " does not come from inside the project directory or DATA_DIR (or is written with .., // or a . component)"
          else if (svc == "caddy" && v_target == "/etc/caddy" && !v_ro) print svc ": its configuration (/etc/caddy) must be mounted read-only"
          # A service of the engine lab image (the data generator and the benchmark runners): named volumes only, the one
          # bind mount the harness code (./bench on /opt/bench/harness, read-only).
          else if (bi_img && !(v_target == "/opt/bench/harness" && v_ro && v_src == proj "/bench"))
            print svc ": a service of the engine-lab image may bind-mount only ./bench on /opt/bench/harness read-only (found " v_target ")"
        }
      }
      v_open = 0; v_type = ""; v_src = ""; v_target = ""; v_ro = 0
    }
    function flush() {
      fin_vol()
      if (inport) {
        n_ports++
        sp_ports[svc]++
        if (svc == "caddy") {
          # The gateway publishes on its own variable, GATEWAY_BIND_ADDRESS, and only its five TLS ports.
          if (hostip != gba) print svc ": must publish on GATEWAY_BIND_ADDRESS (" gba ") only, found host_ip " hostip
          if (target !~ /^844[3-7]$/) print svc ": publishes container port " target " (only 8443-8447 are the gateway ports)"
        } else if (hostip == gba && gba != ba && hostip !~ /^127(\.[0-9]+){3}$/ && hostip != "::1" && hostip != "[::1]")
          print svc ": publishes on GATEWAY_BIND_ADDRESS, which only caddy may use"
        if (svc ~ never_svc) print svc ": must not publish any port"
        if ((" " never_ports " ") ~ (" " target " ") || (" " never_ports " ") ~ (" " published " "))
          print svc ": publishes a port of the never-publish set (target " target ", published " published ")"
        if (hostip == "" || hostip == "0.0.0.0" || hostip == "::" || hostip == "[::]")
          print svc ": publishes " target " on all interfaces (empty or wildcard host_ip)"
        else if (hostip !~ /^127(\.[0-9]+){3}$/ && hostip != "::1" && hostip != "[::1]" && index("," auth ",", "," svc ",") == 0)
          print svc ": has no native authentication, so port " target " may only be published on loopback"
        else if (svc != "caddy" && hostip !~ /^127(\.[0-9]+){3}$/ && hostip != "::1" && hostip != "[::1]" && hostip != ba)
          print svc ": publishes port " target " on an address that is neither loopback nor BIND_ADDRESS (" ba ")"
      }
      inport = 0; hostip = ""; target = ""; published = ""
    }
    # The smoke-test container (H7 of docs/reference/compatibility.md) runs untrusted-by-default
    # test code with the workload key: read-only root, no capabilities (cap_drop ALL, no cap_add),
    # not privileged, not root, only the default (client) network, no Docker socket and exactly one
    # bind mount, ./tests (the tests directory of the repository) on /tests, read-only (plus ./dags on /dags,
    # read-only, for the tests of the DAG helpers, and ./bench on /bench, read-only, for the test of the results loader,
    # and nothing else).
    # The Declarative Pipelines client (`pipeline`, a Spark Connect client run by
    # `just pipeline-run`) gets the same guard, with ./pipelines on /pipelines as its one mount.
    # `gateway-probe` (the test client of the gateway, task 5.1) is the same image and the same guard as `tests`, with
    # `edge` instead of `default` as its one network (the LAN-like side: it has a route to Caddy and to nothing else).
    function guarded(s) { return s == "tests" || s == "pipeline" || s == "gateway-probe" }
    function want_dir() { return svc == "pipeline" ? "pipelines" : "tests" }
    function want_net() { return svc == "gateway-probe" ? "edge" : "default" }
    function fin_bind(   d) {
      d = want_dir()
      if (b_open && b_type == "bind") {
        t_binds++
        if (b_target == "/" d && b_ro && b_src ~ ("/" d "$")) { t_goodbinds++; t_main++ }
        # The unit tests of the DAG helpers (tests/test_12_retry_helper.py) import dags/fd_lib: read-only, nothing else.
        else if (svc == "tests" && b_target == "/dags" && b_ro && b_src ~ /\/dags$/) t_goodbinds++
        # The loader of the benchmark results (tests/test_14_bench_results.py imports bench/flumendata_bench/load.py): read-only.
        else if (svc == "tests" && b_target == "/bench" && b_ro && b_src == proj "/bench") t_goodbinds++
      }
      b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0
    }
    function check_tests() {
      if (!guarded(svc)) return
      fin_bind()
      if (t_capadd) print svc ": cap_add is not allowed"
      if (t_priv) print svc ": must not be privileged"
      if (t_root) print svc ": must not run as root (user " t_user ")"
      if (t_net != "") print svc ": joins the network(s)" t_net " (only " want_net() " is allowed)"
      if (svc == "gateway-probe" && !t_netok) print svc ": must join the edge network"
      if (t_binds != t_goodbinds || t_main != 1) print svc ": must have ./" want_dir() " on /" want_dir() " read-only as its bind mount" (svc == "tests" ? ", and only ./dags on /dags and ./bench on /bench read-only besides" : "") " (found " t_binds ", valid " t_goodbinds ", main " t_main ")"
      if (!t_ro) print svc ": the root filesystem must be read_only"
      if (!t_capall) print svc ": cap_drop must contain ALL"
      if (t_sock) print svc ": mounts the Docker socket"
    }
    # Every service on the engine-lab image (flumendata.local/bench: the data generator `bench-datagen`, the runners
    # `bench-runner` and `bench-runner-2`, the loader `bench-load`; conditions C1, C3 and C4 of the 4.1 review and H11):
    # exactly uid 10004:10004, no-new-privileges, read-only root, cap_drop ALL, no cap_add, not privileged, the client
    # network only, every tmpfs sized. Except the data generator (which writes with the workload key), a service of the
    # image holds the read-only benchmark key at most (the loader not even that) and no other secret: by NAME (the
    # S3_*, RUSTFS_*, AWS_* credentials, database passwords, shared secrets) and by VALUE (no variable may hold the value of
    # a secret of scripts/gen-secrets.sh under another name). Verdicts name the variable and the secret, never a value.
    function inlist(list, item) { return index("," list ",", "," item ",") > 0 }
    # The global hardening rule (see ROOT_OK / CAPADD_OK at the top of this file), for EVERY service of the resolved
    # configuration. The service-specific rules above and below stay as they are (they are stricter for their service).
    function check_hard(   u, first, n, caps, i) {
      if (svc == "") return
      if (bi_priv) print svc ": must not be privileged"
      if (!bi_nnp) print svc ": security_opt must contain no-new-privileges:true"
      if (!bi_capall) print svc ": cap_drop must contain ALL"
      if (bi_capadd) {
        if (!inlist(capadd_ok, svc)) print svc ": cap_add is not allowed"
        else {
          n = split(bi_capadd_list, caps, " ")
          for (i = 1; i <= n; i++) if (index(" " capadd_allowed " ", " " caps[i] " ") == 0) print svc ": cap_add " caps[i] " is not one of the capabilities its exception allows"
        }
      }
      n = split(bi_user, u, ":"); first = u[1]
      if (bi_user_set && (is_root(first) || (n > 1 && is_root(u[2]))) && !inlist(root_ok, svc))
        print svc ": must not run as root (user " bi_user "; HOST_UID or HOST_GID is root, in any spelling, and the services that run as the host user get it. Run just init as a regular user. If it already ran as root: set HOST_UID and HOST_GID in .env to a regular user, chown -R that uid:gid on the DATA_DIR directories rustfs, notebooks and gateway, and on .env if just will run as that user)"
      # An image of another publisher decides its own USER: the configuration must name a non-root one (root_ok aside).
      if (bi_upstream && !bi_user_set && !inlist(root_ok, svc)) print svc ": runs an upstream image and must set an explicit non-root user:"
      # Host namespaces, devices, system calls and security profiles: nothing in this stack needs any of them.
      if (bi_ns != "") print svc ": must not use a host or shared namespace (" bi_ns ")"
      if (bi_dev) print svc ": devices are not allowed"
      if (bi_gpu) print svc ": gpus and deploy device reservations are not allowed"
      if (bi_grp) print svc ": group_add must not add the root group (0 or root, in any spelling)"
      if (bi_sysctl) print svc ": sysctls are not allowed"
      if (bi_secopt != "") print svc ": security_opt entry" bi_secopt " is not allowed (only no-new-privileges:true)"
    }
    function check_bench(   i, kv, name, val, sn, own) {
      check_hard()
      # The services the proxy lets Airflow start (the runners), the loader and the generator are on the engine-lab
      # image, whatever else changes: the rules below (and the by-name rules at the end of this file) are about it.
      if (svc ~ /^bench-(runner(-2)?|load|datagen)$/ && !bi_img) print svc ": must run the engine-lab image flumendata.local/bench:<SPARK_VERSION> (the rules of its credentials and mounts are written for it)"
      if (!bi_img || svc == "") return
      if (bi_user != "10004:10004") print svc ": must run as exactly 10004:10004 (found \"" bi_user "\")"
      if (!bi_nnp) print svc ": security_opt must contain no-new-privileges:true"
      if (!bi_ro) print svc ": the root filesystem must be read_only"
      if (!bi_capall) print svc ": cap_drop must contain ALL"
      if (bi_capadd) print svc ": cap_add is not allowed"
      if (bi_priv) print svc ": must not be privileged"
      if (bi_net != "") print svc ": joins the network(s)" bi_net " (only default, the client network, is allowed)"
      if (bi_tmpfs_bad) print svc ": every tmpfs must have a size"
      if (svc == "bench-datagen") return
      for (i = 0; i < bi_nenv; i++) {
        split(bi_env[i], kv, "\t"); name = kv[1]; val = kv[2]
        own = (svc != "bench-load" && (name == "BENCH_S3_ACCESS_KEY" || name == "BENCH_S3_SECRET_KEY"))
        if (!own && name ~ /^(S3_|RUSTFS_|AWS_ACCESS|AWS_SECRET|AWS_SESSION|SPARK_AUTH|TRINO_SHARED|POSTGRES|METASTORE|SUPERSET|AIRFLOW|JUPYTER|BENCH_S3_ACCESS|BENCH_S3_SECRET)/)
          print svc ": must not receive " name " (a runner holds only the read-only benchmark key; the loader no key)"
      }
      # By VALUE, in every line of the resolved service (environment, command, entrypoint, labels, healthcheck: the
      # proxy returns all of them to a DAG): no secret of gen-secrets.sh may appear, embedded in a longer text too, but
      # the benchmark key on its own environment line of a runner.
      for (i = 0; i < blk_n; i++) for (sn in sval) {
        if (index(blk[i], sval[sn]) == 0) continue
        if (svc != "bench-load" && (sn == "BENCH_S3_ACCESS_KEY" || sn == "BENCH_S3_SECRET_KEY") && blk[i] ~ ("^      " sn ":")) continue
        print svc ": a line of its resolved configuration holds the value of the secret " sn " (only BENCH_S3_ACCESS_KEY and BENCH_S3_SECRET_KEY may carry the benchmark key, on a runner, as their own environment entries)"
      }
    }
    BEGIN {
      cont = -1
      n_sp = split(ENVIRON["SECRET_PAIRS"], sp_lines, "\n")
      for (i = 1; i <= n_sp; i++) if (index(sp_lines[i], "=") > 1) {
        k = substr(sp_lines[i], 1, index(sp_lines[i], "=") - 1); sval[k] = substr(sp_lines[i], index(sp_lines[i], "=") + 1)
      }
    }
    # A `source:` or `file:` value that Compose folded over a second line holds whitespace: the line after it is indented
    # deeper than the key (cont = the indentation of the key, set by the rules for those keys below).
    cont >= 0 { match($0, /^ */); if (RLENGTH > cont) print (svc == "" ? top : svc) ": a bind mount source or a file path continues on a second line (whitespace in it): refused"; cont = -1 }
    /^services:/ { ins = 1; top = "services"; next }
    /^[A-Za-z]/ { flush(); check_tests(); check_bench(); svc = ""; ins = 0; top = $1; sub(/:.*/, "", top) }
    # Every line of the resolved service, for the by-value secret check of check_bench() (the lines are never printed).
    ins && svc != "" { blk[blk_n++] = $0 }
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
    (top == "configs" || top == "secrets") && /^    file:/ {
      fv = wholeval($0); cont = 4
      if (badpath(fv)) print top ": a file path contains whitespace, a quote or a backslash"
      else if (!path_ok(fv)) print top ": a file is not inside the project directory or DATA_DIR"
    }
    top == "networks" && /^  [A-Za-z0-9_.-]+:/ { nkey = $1; sub(/:$/, "", nkey) }
    top == "networks" && /^    name:/ { nname[nkey] = unquote($2) }
    top == "networks" && /^    internal:[ ]*true/ { ninternal[nkey] = 1 }
    top == "networks" && /^        - subnet:/ { nsubnet[nkey] = unquote($3) }
    top == "networks" && /^          ip_range:/ { nrange[nkey] = unquote($2) }
    ins && /^  [A-Za-z0-9_.-]+:[ ]*$/ { flush(); check_tests(); check_bench(); bi_img = 0; bi_upstream = 0; bi_ns = ""; bi_dev = 0; bi_gpu = 0; bi_grp = 0; bi_sysctl = 0; bi_secopt = ""; bi_user = ""; bi_user_set = 0; bi_capadd_list = ""; bi_nnp = 0; bi_ro = 0; bi_capall = 0; bi_capadd = 0; bi_priv = 0; bi_net = ""; bi_tmpfs_bad = 0; bi_nenv = 0; blk_n = 0; svc = $1; sub(/:$/, "", svc); seen[svc] = 1; sect = ""; n_svc++; t_netok = 0; t_ro = 0; t_capall = 0; t_sock = 0; t_binds = 0; t_goodbinds = 0; t_main = 0; t_capadd = 0; t_priv = 0; t_root = 0; t_user = ""; t_net = ""; b_open = 0; b_type = ""; b_target = ""; b_src = ""; b_ro = 0; next }
    ins && guarded(svc) &&/^    read_only:[ ]*true/ { t_ro = 1 }
    ins && guarded(svc) &&sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { t_capall = 1 }
    ins && guarded(svc) &&sect == "volumes" && /docker\.sock/ { t_sock = 1 }
    # Bind mounts (every service): the source must come from the allowlist of path_ok(). Airflow never has the
    # Docker socket: it reaches Docker through the proxy, which mounts it as its one mount.
    ins && sect == "volumes" && /^      - / { fin_vol(); v_open = 1 }
    ins && sect == "volumes" && /^      - type:/ { v_type = $3 }
    ins && sect == "volumes" && /^        type:/ { v_type = $2 }
    ins && sect == "volumes" && /^        target:/ { v_target = unquote($2) }
    ins && sect == "volumes" && /^        source:/ {
      v_src = wholeval($0); cont = 8
      if (badpath(v_src)) { print svc ": a bind mount source contains whitespace, a quote or a backslash"; v_src = "" }
    }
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
    # bench-runner and bench-runner-2 (the containers the proxy lets Airflow start) and bench-load: by NAME, so that a
    # change of image cannot switch the rules of check_bench() off. Their mounts follow the general rule above.
    ins && svc ~ /^bench-(runner(-2)?|load)$/ && /^    privileged:[ ]*true/ { print svc ": must not be privileged" }
    ins && svc ~ /^bench-(runner(-2)?|load)$/ && /^    user:/ { split(unquote($2), bu, ":"); if (is_root(bu[1])) print svc ": must not run as root" }
    ins && svc ~ /^bench-(runner(-2)?|load)$/ && sect == "cap_add" && /^      - / { print svc ": cap_add is not allowed" }
    # bench-datagen (the TPC-H data generator of `just bench-data`, task 4.1): a client of RustFS and Spark Connect with
    # the workload key. Not privileged, not root, no cap_add, cap_drop ALL, read-only root, the client network only,
    # and neither the RustFS root account nor the read-only benchmark key in its environment. Its volume is a named
    # volume (a bind mount follows the general rule above); the Docker socket is refused by the general rule.
    # The gateway (task 5.1): not root, no capability, read-only root; the proxy-trust settings of Superset and Airflow
    # and the fixed address of caddy on the gateway network are compared at the end.
    ins && svc == "caddy" && /^    read_only:[ ]*true/ { cd_ro = 1 }
    ins && svc == "caddy" && sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { cd_capall = 1 }
    ins && svc == "caddy" && sect == "cap_add" && /^      - / { cd_capadd = 1 }
    ins && svc == "caddy" && /^    privileged:[ ]*true/ { cd_priv = 1 }
    ins && svc == "caddy" && /^    cpus:/ { cd_cpus = unquote($2) + 0 }
    ins && svc == "caddy" && /^    user:/ { split(unquote($2), cu, ":"); cd_user = cu[1] }
    ins && svc == "caddy" && sect == "networks" && net == "gateway" && /^        ipv4_address:/ { cd_ip = unquote($2) }
    ins && svc == "superset" && sect == "environment" && /^      SUPERSET_PROXY_TRUSTED_ADDR:/ { sup_trust = unquote($2) }
    ins && svc == "airflow" && sect == "environment" && /^      AIRFLOW_PROXY_HEADERS:/ { af_proxy = unquote($2) }
    ins && svc == "airflow" && sect == "environment" && /^      FORWARDED_ALLOW_IPS:/ { af_allow = unquote($2) }
    ins && svc == "bench-datagen" && /^    privileged:[ ]*true/ { print svc ": must not be privileged" }
    ins && svc == "bench-datagen" && /^    user:/ { split(unquote($2), du, ":"); if (is_root(du[1])) print svc ": must not run as root" }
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
      if (is_root(u[1])) t_root = 1
    }
    ins && guarded(svc) &&sect == "cap_add" && /^      - / { t_capadd = 1 }
    ins && guarded(svc) &&sect == "networks" && /^      [A-Za-z0-9_.-]+:/ {
      nn = $1; sub(/:$/, "", nn); if (nn != want_net()) t_net = t_net " " nn; else t_netok = 1
    }
    ins && guarded(svc) &&sect == "volumes" && /^      - / { fin_bind(); b_open = 1 }
    ins && guarded(svc) &&sect == "volumes" && /^      - type:/ { b_type = $3 }
    ins && guarded(svc) &&sect == "volumes" && /^        type:/ { b_type = $2 }
    ins && guarded(svc) &&sect == "volumes" && /^        target:/ { b_target = $2 }
    ins && guarded(svc) &&sect == "volumes" && /^        source:/ { b_src = wholeval($0); if (badpath(b_src)) b_src = "" }
    ins && guarded(svc) &&sect == "volumes" && /^        read_only:[ ]*true/ { b_ro = 1 }
    # The facts check_bench() judges at the end of each service (the keys come in alphabetical order, so `image:` is
    # known before `networks:`... but not before `environment:`: the verdicts are given when the service ends).
    ins && /^    image:/ { if (unquote($2) ~ /^flumendata\.local\/bench:/) bi_img = 1; if (unquote($2) !~ /^flumendata\.local\//) bi_upstream = 1 }
    ins && /^    (pid|ipc|uts|userns_mode|cgroup):/ { nsv = unquote($2); if (nsv == "host" || nsv ~ /^(service|container):/) { nsk = $1; sub(/:$/, "", nsk); bi_ns = bi_ns " " nsk "=" nsv } }
    ins && /^    (devices|device_cgroup_rules):/ { if ($2 != "null" && $2 != "[]") bi_dev = 1 }
    ins && /^    gpus:/ { if ($2 != "null" && $2 != "[]") bi_gpu = 1 }
    ins && sect == "deploy" && /^ +devices:/ { bi_gpu = 1 }
    ins && sect == "group_add" && /^      - / { gv = unquote($2); if (is_root(gv)) bi_grp = 1 }
    ins && /^    sysctls:/ { if ($2 != "null" && $2 != "{}" && $2 != "[]") bi_sysctl = 1 }
    ins && sect == "security_opt" && /^      - / { so = $0; sub(/^      - /, "", so); sub(/[ \t]+$/, "", so); so = unquote(so); if (so !~ /^no-new-privileges[:=]true$/) bi_secopt = bi_secopt " " so }
    ins && /^    user:/ { bi_user = unquote($2); bi_user_set = 1 }
    ins && /^    read_only:[ ]*true/ { bi_ro = 1 }
    ins && /^    privileged:[ ]*true/ { bi_priv = 1 }
    ins && sect == "cap_drop" && /^      - ["\047]?ALL["\047]?[ ]*$/ { bi_capall = 1 }
    ins && sect == "cap_add" && /^      - / { bi_capadd = 1; bi_capadd_list = bi_capadd_list " " unquote($2) }
    ins && sect == "security_opt" && /^      - ["\047]?no-new-privileges:true["\047]?[ ]*$/ { bi_nnp = 1 }
    ins && sect == "networks" && /^      [A-Za-z0-9_.-]+:/ { bn = $1; sub(/:$/, "", bn); if (bn != "default") bi_net = bi_net " " bn }
    ins && sect == "tmpfs" && /^      - / && !/size=/ { bi_tmpfs_bad = 1 }
    ins && sect == "environment" && /^      [A-Za-z0-9_]+:/ {
      bk = $1; sub(/:$/, "", bk); bv = $0; sub(/^      [A-Za-z0-9_]+:[ ]*/, "", bv)
      bi_env[bi_nenv++] = bk "\t" unquote(bv)
    }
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
      flush(); check_tests(); check_bench()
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
        # The gateway network is the one on which Superset and Airflow trust the forwarded client address, and the edge
        # network is the LAN-like side: each has its members and nobody else.
        if (nname[jp[2]] == "flumendata_gateway" && jp[1] !~ /^(caddy|superset|airflow)$/) print jp[1] ": joins the gateway network (only caddy, superset and airflow may)"
        if (nname[jp[2]] == "flumendata_edge" && jp[1] !~ /^(caddy|gateway-probe)$/) print jp[1] ": joins the edge network (only caddy and gateway-probe may)"
        # The Unity Catalog API has no authentication: its only protection is the engine network (task 5.3, H13). A client
        # on `default` (JupyterLab, a notebook, Superset, Airflow, the probes) must have no route to it.
        if (jp[1] == "unity-catalog") { if (nname[jp[2]] == "flumendata_cluster") uc_cluster = 1; else print jp[1] ": joins the network " nname[jp[2]] " (only the cluster network is allowed: its API has no authentication)" }
      }
      if ("unity-catalog" in seen && !uc_cluster) print "unity-catalog: must join the cluster network (flumendata_cluster)"
      if ("caddy" in seen) {
        if (!cd_ro) print "caddy: the root filesystem must be read_only"
        if (!cd_capall) print "caddy: cap_drop must contain ALL"
        if (cd_capadd) print "caddy: cap_add is not allowed"
        if (cd_priv) print "caddy: must not be privileged"
        if (is_root(cd_user)) print "caddy: must not run as root"
        if (cd_ip == "") print "caddy: must have a fixed address on the gateway network (ipv4_address)"
        for (n in nname) if (nname[n] == "flumendata_gateway" && cd_ip != "" && !in_cidr(cd_ip, nsubnet[n])) print "caddy: its fixed address " cd_ip " (GATEWAY_PROXY_IP) is not inside the subnet of the gateway network (GATEWAY_SUBNET)"
        # A wrong password costs one bcrypt check and nothing throttles it: the CPU quota bounds what a LAN client can take.
        if (cd_cpus <= 0) print "caddy: must have a CPU limit (cpus > 0, GATEWAY_CPUS): a flood of wrong passwords would take every core of the host"
      }
      # The gateway and edge networks: internal (no route out), and on the gateway network the address of caddy is reserved:
      # it lies outside the range Docker hands out to the other members (GATEWAY_IP_RANGE), which lies inside the subnet.
      for (n in nname) {
        if (nname[n] == "flumendata_gateway" || nname[n] == "flumendata_edge") if (!(n in ninternal)) print "networks: " nname[n] " must have internal: true"
        if (nname[n] == "flumendata_gateway") {
          split(nrange[n], rg, "/")
          if (nrange[n] == "") print "networks: flumendata_gateway has no ip_range (GATEWAY_IP_RANGE): the address of caddy would be in the pool Docker hands out"
          else if (!in_cidr(rg[1], nsubnet[n])) print "networks: the ip_range " nrange[n] " (GATEWAY_IP_RANGE) is not inside the subnet " nsubnet[n] " (GATEWAY_SUBNET)"
          else if (cd_ip != "" && in_cidr(cd_ip, nrange[n])) print "networks: the fixed address of caddy " cd_ip " (GATEWAY_PROXY_IP) is inside the ip_range " nrange[n] " (GATEWAY_IP_RANGE): another container could take it"
        }
      }
      # Proxy trust (the gateway mode): Superset and Airflow read X-Forwarded-For and -Proto from the gateway exactly when the
      # mode is on, and in the mode they publish no port (a published port would let any client forge the headers).
      gwm = (gwmode == "1")
      trust_s = (sup_trust != "")
      trust_a = (af_proxy != "" || af_allow != "")
      if ("superset" in seen) {
        if (trust_s && sp_ports["superset"] > 0) print "superset: trusts forwarded headers while it publishes a port"
        if (gwm && sp_ports["superset"] > 0) print "superset: publishes a port in the gateway mode"
        if (gwm != trust_s) print "superset: forwarded headers are trusted if and only if the gateway mode is on (SUPERSET_PROXY_TRUSTED_ADDR)"
        if (trust_s && sup_trust != cd_ip) print "superset: SUPERSET_PROXY_TRUSTED_ADDR is not the fixed address of caddy on the gateway network"
      }
      if ("airflow" in seen) {
        if (trust_a && sp_ports["airflow"] > 0) print "airflow: trusts forwarded headers while it publishes a port"
        if (gwm && sp_ports["airflow"] > 0) print "airflow: publishes a port in the gateway mode"
        if (gwm != trust_a) print "airflow: forwarded headers are trusted if and only if the gateway mode is on (AIRFLOW_PROXY_HEADERS, FORWARDED_ALLOW_IPS)"
        if (trust_a && (af_proxy != "1" || af_allow == "" || af_allow ~ /\*/ || af_allow != cd_ip)) print "airflow: the forwarded-allow list must be exactly the fixed address of caddy on the gateway network (never *)"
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
  uc_v="$(sed -n 's/^UNITYCATALOG_VERSION=//p' versions.env | head -n 1)"
  images="$(docker compose --profile '*' config --images)" \
    || { echo "check-pins: docker compose config failed" >&2; exit 1; }
  while IFS= read -r img; do
    [ -n "$img" ] || continue
    if [ "$img" = "flumendata.local/hive:$hive_v" ] || [ "$img" = "flumendata.local/spark:$spark_v" ] \
      || [ "$img" = "flumendata.local/tests:$spark_v" ] || [ "$img" = "flumendata.local/jupyter:$spark_v" ] \
      || [ "$img" = "flumendata.local/bench:$spark_v" ] \
      || { [ -n "$superset_v" ] && [ "$img" = "flumendata.local/superset:$superset_v" ]; } \
      || { [ -n "$airflow_v" ] && [ "$img" = "flumendata.local/airflow:$airflow_v" ]; } \
      || { [ -n "$uc_v" ] && [ "$img" = "flumendata.local/unitycatalog:$uc_v" ]; }; then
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
