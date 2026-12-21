#!/usr/bin/env bash
# Creates .env from .env.example (only if .env does not exist) and fills every
# empty secret with a random value. Idempotent: values that are already set are
# never touched, so running it again changes nothing.
#
# Refuses to run as root (the generated HOST_UID/HOST_GID would be 0 and RustFS
# would write root-owned files); set FLUMEN_ALLOW_ROOT=1 to override. The stack itself
# refuses HOST_UID=0 (scripts/check-pins.sh: RustFS, JupyterLab and the gateway must not
# run as root), so after the override set HOST_UID and HOST_GID in .env to a regular user and chown
# the DATA_DIR directories that `just init` created as root (rustfs, notebooks, gateway) to that user.
#
# Usage: scripts/gen-secrets.sh                (from anywhere)
#        scripts/gen-secrets.sh --set KEY      (the value is read from stdin)
set -euo pipefail

if [ "$(id -u)" -eq 0 ] && [ "${FLUMEN_ALLOW_ROOT:-}" != "1" ]; then
  echo "error: do not run this as root (HOST_UID would be 0). Run it as your own user, or set FLUMEN_ALLOW_ROOT=1." >&2
  exit 1
fi
if [ "$(id -u)" -eq 0 ]; then
  echo "warning: running as root: HOST_UID/HOST_GID will be 0, which scripts/check-pins.sh refuses. Better: run 'just init' as a regular user." >&2
  echo "         If it already ran as root: set HOST_UID and HOST_GID in .env to a regular user, then" >&2
  echo "         chown -R <uid>:<gid> the DATA_DIR directories 'just init' created (rustfs, notebooks, gateway)," >&2
  echo "         and .env too if 'just' will run as that user." >&2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
example="$root/.env.example"
env_file="$root/.env"

command -v openssl >/dev/null || { echo "error: openssl is required" >&2; exit 1; }
[ -f "$example" ] || { echo "error: $example not found" >&2; exit 1; }

umask 077

tmp=""
trap '[ -z "$tmp" ] || rm -f "$tmp"' EXIT

# THE writer of .env (every change goes through it, including `just jupyter-password`).
# Set KEY=VALUE: replace the first "KEY=" line and drop any later duplicates (Compose uses the
# last definition), or append if the key is absent. The temporary file is created in the
# directory of the REAL .env (readlink -f), gets mode 600 and is renamed over it: atomic, so an
# interruption never leaves a truncated .env, and a symlinked .env stays a symlink. Values are
# passed through the environment so no shell or sed escaping applies.
set_value() {
  local key="$1" value="$2" real
  real="$(readlink -f -- "$env_file")"
  tmp="$(mktemp "$(dirname -- "$real")/.env.XXXXXX")"
  K="$key" V="$value" awk '
    BEGIN { k = ENVIRON["K"]; v = ENVIRON["V"]; done = 0 }
    index($0, k "=") == 1 { if (!done) print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$real" > "$tmp"
  chmod 600 "$tmp"
  mv -- "$tmp" "$real"
  tmp=""
}

# --set KEY: read ONE line from stdin and store it as the value of KEY in the existing .env
# (never on a command line). Used by `just jupyter-password`. Refuses an empty value.
if [ "${1:-}" = "--set" ]; then
  key="${2:-}"
  [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "usage: $0 --set KEY   (the value is read from stdin)" >&2; exit 2; }
  [ -f "$env_file" ] || { echo "error: no .env yet: run 'just init' first" >&2; exit 1; }
  IFS= read -r value || true
  [ -n "$value" ] || { echo "error: an empty value is refused" >&2; exit 1; }
  set_value "$key" "$value"
  echo "$key updated in .env"
  exit 0
fi
# --clear KEY: remove the KEY= lines from the existing .env. Used by `just gateway-off` for COMPOSE_PROFILES and
# COMPOSE_FILE: --set refuses an empty value, and an empty COMPOSE_FILE is an error of Compose (it reads "" as a path),
# so the line has to go. Same atomic write as set_value.
if [ "${1:-}" = "--clear" ]; then
  key="${2:-}"
  [[ "$key" =~ ^(COMPOSE_PROFILES|COMPOSE_FILE)$ ]] || { echo "usage: $0 --clear COMPOSE_PROFILES|COMPOSE_FILE" >&2; exit 2; }
  [ -f "$env_file" ] || { echo "error: no .env yet: run 'just init' first" >&2; exit 1; }
  real="$(readlink -f -- "$env_file")"
  tmp="$(mktemp "$(dirname -- "$real")/.env.XXXXXX")"
  K="$key" awk 'BEGIN { k = ENVIRON["K"] } index($0, k "=") != 1 { print }' "$real" > "$tmp"
  chmod 600 "$tmp"
  mv -- "$tmp" "$real"
  tmp=""
  echo "$key removed from .env"
  exit 0
fi
[ "$#" -eq 0 ] || { echo "usage: $0 [--set KEY | --clear KEY]" >&2; exit 2; }

created=0
if [ ! -f "$env_file" ]; then
  cp "$example" "$env_file"
  created=1
fi
chmod 600 "$env_file"

# KEY:generator. key = 20-char access key id, hex = 48 hex chars (safe inside
# JDBC/SQLAlchemy URLs), b64 = 32 random bytes as base64 (44 chars),
# fernet = url-safe base64 of 32 bytes (44 chars).
secrets=(
  "POSTGRES_PASSWORD:hex"
  "METASTORE_DB_PASSWORD:hex"
  "SUPERSET_DB_PASSWORD:hex"
  "AIRFLOW_DB_PASSWORD:hex"
  "UC_DB_PASSWORD:hex"
  "UC_CREDENTIAL_ENCRYPTION_KEY:b64"
  "RUSTFS_ROOT_PASSWORD:hex"
  "S3_ACCESS_KEY:key"
  "S3_SECRET_KEY:hex"
  "BENCH_S3_ACCESS_KEY:key"
  "BENCH_S3_SECRET_KEY:hex"
  "JUPYTER_PASSWORD:hex"
  "SUPERSET_SECRET_KEY:b64"
  "SUPERSET_ADMIN_PASSWORD:hex"
  "AIRFLOW_ADMIN_PASSWORD:hex"
  "AIRFLOW_FERNET_KEY:fernet"
  "AIRFLOW_API_SECRET_KEY:b64"
  "AIRFLOW_JWT_SECRET:b64"
  "SPARK_AUTH_SECRET:hex"
  "TRINO_SHARED_SECRET:b64"
  "GATEWAY_PASSWORD:hex"
  "SPARK_CONNECT_GATEWAY_TOKEN:hex"
)

# Prints a new value on stdout. Fails (non-zero) if openssl fails or the value
# does not have the expected length.
generate() {
  local kind="$1" value="" want=0
  case "$kind" in
    hex)    want=48; value="$(openssl rand -hex 24)" || value="" ;;
    key)    want=20; value="fd$(openssl rand -hex 9)" || value="" ;;
    b64)    want=44; value="$(openssl rand -base64 32 | tr -d '\n')" || value="" ;;
    fernet) want=44; value="$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')" || value="" ;;
    *)      echo "error: unknown generator $kind" >&2; return 1 ;;
  esac
  if [ "${#value}" -ne "$want" ]; then
    echo "error: generator $kind produced ${#value} characters, expected $want" >&2
    return 1
  fi
  printf '%s' "$value"
}

# Current value of KEY in .env (empty when absent or unset). The LAST definition counts, as in
# Compose, and as set_value (which drops later duplicates) assumes.
get() { sed -n "s/^$1=//p" "$env_file" | tail -n 1; }

filled=()
for entry in "${secrets[@]}"; do
  key="${entry%%:*}"
  if [ -z "$(get "$key")" ]; then
    value="$(generate "${entry##*:}")"
    set_value "$key" "$value"
    filled+=("$key")
  fi
done

# Not secrets, but host specific: the owner of the bind-mounted data.
if [ -z "$(get HOST_UID)" ]; then set_value HOST_UID "$(id -u)"; filled+=(HOST_UID); fi
if [ -z "$(get HOST_GID)" ]; then set_value HOST_GID "$(id -g)"; filled+=(HOST_GID); fi

if [ "$created" -eq 1 ]; then
  echo "Created $env_file from .env.example (mode 600)."
else
  echo "Using existing $env_file (existing values were not changed)."
fi
if [ "${#filled[@]}" -gt 0 ]; then
  echo "Generated: ${filled[*]}"
else
  echo "Nothing to generate: every secret is already set."
fi
cat <<EOF

Credentials are stored in:  $env_file   (never committed, mode 600)
  RustFS console / admin:   RUSTFS_ROOT_USER / RUSTFS_ROOT_PASSWORD  (admin only)
  Workload S3 key:          S3_ACCESS_KEY / S3_SECRET_KEY  (limited to S3_BUCKETS)
  Benchmark read-only key:  BENCH_S3_ACCESS_KEY / BENCH_S3_SECRET_KEY  (read only, bench/tpch/ only)
  PostgreSQL superuser:     POSTGRES_USER / POSTGRES_PASSWORD  (shell: just psql)
  Spark RPC shared secret:  SPARK_AUTH_SECRET  (spark.authenticate; never on a command line)
  JupyterLab password:      JUPYTER_PASSWORD  (random until you choose yours: just jupyter-password)
  Superset / Airflow admin: SUPERSET_ADMIN_PASSWORD / AIRFLOW_ADMIN_PASSWORD
  Gateway user (profile gateway): GATEWAY_USER / GATEWAY_PASSWORD  (Spark UIs and Trino through the gateway)
  Spark Connect token:      SPARK_CONNECT_GATEWAY_TOKEN  (sc://<host>:<port>/;use_ssl=true;token=...)
Service database passwords are applied to PostgreSQL by the postgres-init
one-shot on every \`just up\`.
EOF
