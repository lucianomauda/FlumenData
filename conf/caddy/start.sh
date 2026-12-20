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
