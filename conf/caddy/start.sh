#!/bin/sh
# Entrypoint of the gateway (compose/gateway.yaml): prepares the two values that cannot be static, then runs Caddy.
#   1. The bcrypt hash of the gateway password. Caddy's basic_auth accepts only a hash; `caddy hash-password` is in the
#      pinned image, so nothing is downloaded and no hash is kept anywhere: it is recomputed at every start (and a changed
#      password in .env recreates the container, because the environment changed). The plain password is read from
#      the standard input of caddy (never an argument) and removed from the environment before Caddy starts.
#   2. The certificate source: Caddy's internal CA (default), or the owner's own files when GATEWAY_OWN_CERT=1
#      (DATA_DIR/gateway/own-tls/cert.pem and key.pem, mounted at /data/own-tls).
set -eu

: "${GATEWAY_PASSWORD:?GATEWAY_PASSWORD is empty: run 'just init'}"
: "${GATEWAY_USER:?GATEWAY_USER is empty}"
: "${SPARK_CONNECT_GATEWAY_TOKEN:?SPARK_CONNECT_GATEWAY_TOKEN is empty: run 'just init'}"

# The Caddyfile reads PUBLIC_HOST and GATEWAY_USER by text substitution before it is parsed, and the token is the value of a
# header matcher (where `*` is a wildcard): refuse values that would change the configuration. The same rules as
# scripts/check-pins.sh, which runs on the host before `up`; only the NAME of the variable is printed, never its value.
invalid() { echo "gateway: $1 is not valid: $2" >&2; exit 1; }
case "${PUBLIC_HOST:-localhost}" in
  \[*\]) inner="${PUBLIC_HOST#\[}"; inner="${inner%\]}"
         case "$inner" in ''|*[!0-9A-Fa-f:.]*) invalid PUBLIC_HOST "not a host name or an IP address" ;; esac ;;
  *[!A-Za-z0-9._-]*|[!A-Za-z0-9]*|*[!A-Za-z0-9]) invalid PUBLIC_HOST "not a host name or an IP address" ;;
esac
case "$GATEWAY_USER" in *[!A-Za-z0-9._-]*) invalid GATEWAY_USER "only letters, digits, '.', '_' and '-' are allowed" ;; esac
case "$SPARK_CONNECT_GATEWAY_TOKEN" in *[!A-Za-z0-9]*) invalid SPARK_CONNECT_GATEWAY_TOKEN "only letters and digits are allowed" ;; esac
[ "${#SPARK_CONNECT_GATEWAY_TOKEN}" -ge 32 ] || invalid SPARK_CONNECT_GATEWAY_TOKEN "shorter than 32 characters"
[ "${#GATEWAY_PASSWORD}" -ge 24 ] || invalid GATEWAY_PASSWORD "shorter than 24 characters"

# Cost 10 (Caddy's default is 14, about 16 times slower): the password is 192 random bits, so a slow hash adds no security,
# and every WRONG password a LAN client sends costs one check (the CPU quota of the container bounds the damage).
GATEWAY_PASSWORD_HASH="$(printf '%s\n' "$GATEWAY_PASSWORD" | caddy hash-password --bcrypt-cost 10)"
[ -n "$GATEWAY_PASSWORD_HASH" ] || { echo "gateway: caddy hash-password produced nothing" >&2; exit 1; }
export GATEWAY_PASSWORD_HASH
unset GATEWAY_PASSWORD

if [ "${GATEWAY_OWN_CERT:-}" = 1 ]; then
  for f in /data/own-tls/cert.pem /data/own-tls/key.pem; do
    [ -r "$f" ] || { echo "gateway: GATEWAY_OWN_CERT=1 but $f is missing (host path: DATA_DIR/gateway/own-tls/)" >&2; exit 1; }
  done
  GATEWAY_TLS="/data/own-tls/cert.pem /data/own-tls/key.pem"
else
  GATEWAY_TLS="internal"
fi
export GATEWAY_TLS

exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
