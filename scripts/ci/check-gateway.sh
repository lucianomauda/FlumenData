#!/usr/bin/env bash
# Checks of the gateway configuration (task 5.1) with the pinned Caddy image, no stack needed:
#   1. conf/caddy/Caddyfile validates in both certificate modes (Caddy's internal CA, and the owner's own certificate files
#      of GATEWAY_OWN_CERT=1), and when PUBLIC_HOST is `localhost` (the default: every name of a site address repeats);
#   2. the adapted configuration has no listener on :80, no admin endpoint and no HTTP/3, and offers exactly the five TLS
#      ports 8443-8447;
#   3. conf/caddy/start.sh refuses to start without the gateway password, without the token, and with GATEWAY_OWN_CERT=1
#      when the certificate files are missing, and it produces a bcrypt hash (the pinned image's own `caddy hash-password`).
# Part of `just lint` (check name: gateway). Needs Docker and openssl.
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
require_cmd openssl
cd "$REPO_ROOT"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/data/own-tls" "$tmp/empty"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=gateway" -addext "subjectAltName=DNS:gateway" \
  -keyout "$tmp/data/own-tls/key.pem" -out "$tmp/data/own-tls/cert.pem" 2>/dev/null
chmod -R a+rwX "$tmp"

caddy() { # caddy <extra docker options...> -- <caddy arguments...>: the pinned image, our configuration, a scratch /data
  run_image CADDY_IMAGE -v "$tmp/data:/data" --tmpfs /config --tmpfs /tmp -v "$REPO_ROOT/conf/caddy:/etc/caddy:ro" "$@"
}

hash="$(caddy -- caddy hash-password --bcrypt-cost 10 --plaintext "a-password-for-the-check")"
case "$hash" in
  "\$2a\$10\$"* | "\$2b\$10\$"*) ;;
  *) echo "gateway: caddy hash-password did not give a bcrypt hash" >&2; exit 1 ;;
esac

env_args=(
  -e "PUBLIC_HOST=${1:-gateway.example.lan}" -e GATEWAY_USER=flumen
  -e "GATEWAY_PASSWORD_HASH=$hash" -e SPARK_CONNECT_GATEWAY_TOKEN=a-token
  -e GATEWAY_PUBLIC_PORT=8443 -e GATEWAY_TRINO_PORT=8444 -e GATEWAY_S3_PORT=8445 -e GATEWAY_CONSOLE_PORT=8446
  -e GATEWAY_JUPYTER_PORT=8447
)

validate() { # validate <GATEWAY_TLS value> [PUBLIC_HOST]
  local -a e=("${env_args[@]}")
  [ -z "${2:-}" ] || e=("${e[@]/PUBLIC_HOST=*/PUBLIC_HOST=$2}")
  caddy "${e[@]}" -e "GATEWAY_TLS=$1" -- caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>"$tmp/err" \
    || { cat "$tmp/err" >&2; echo "gateway: the Caddyfile does not validate (GATEWAY_TLS=$1, PUBLIC_HOST=${2:-${1:-}})" >&2; return 1; }
}

validate internal
validate "/data/own-tls/cert.pem /data/own-tls/key.pem"
validate internal localhost # PUBLIC_HOST=localhost: the names repeat (localhost, localhost)
validate internal 192.168.1.20 # PUBLIC_HOST is the LAN address of the server (no DNS)
echo "gateway: the Caddyfile validates (internal CA, own certificate files, PUBLIC_HOST=localhost and an address)"

adapted="$(caddy "${env_args[@]}" -e GATEWAY_TLS=internal -- caddy adapt --config /etc/caddy/Caddyfile --adapter caddyfile)"
listens="$(python3 -c '
import json, sys
c = json.load(sys.stdin)
http = c["apps"]["http"]["servers"]
ports = sorted({a.rsplit(":", 1)[1] for s in http.values() for a in s["listen"]})
print(" ".join(ports))
print("admin-disabled" if c.get("admin", {}).get("disabled") else "admin-ENABLED")
print("no-h3" if all("h3" not in s.get("protocols", ["h3"]) for s in http.values()) else "h3-ENABLED")
print("no-redirects" if all(s.get("automatic_https", {}).get("disable_redirects") for s in http.values()) else "redirects-ENABLED")
' <<<"$adapted")"
[ "$(sed -n 1p <<<"$listens")" = "8443 8444 8445 8446 8447" ] || { echo "gateway: the listeners are not exactly 8443-8447: $(sed -n 1p <<<"$listens")" >&2; exit 1; }
for want in admin-disabled no-h3 no-redirects; do
  grep -qx "$want" <<<"$listens" || { echo "gateway: $(grep -v '^[0-9]' <<<"$listens" | tr '\n' ' ')(expected $want)" >&2; exit 1; }
done
echo "gateway: the adapted configuration listens on 8443-8447 only, with no admin endpoint, no HTTP/3 and no :80"

start() { # start <expected failure text> <docker -e options...>: start.sh must stop with that message
  local want="$1"; shift
  if caddy "$@" -- sh /etc/caddy/start.sh >"$tmp/out" 2>&1; then
    echo "gateway: start.sh started although it should refuse ($want)" >&2; exit 1
  fi
  grep -q "$want" "$tmp/out" || { cat "$tmp/out" >&2; echo "gateway: start.sh refused, but not with '$want'" >&2; exit 1; }
}
start "GATEWAY_PASSWORD is empty" -e GATEWAY_USER=flumen -e SPARK_CONNECT_GATEWAY_TOKEN=x
start "SPARK_CONNECT_GATEWAY_TOKEN is empty" -e GATEWAY_USER=flumen -e GATEWAY_PASSWORD=x
# Values of the right shape (the same rules as scripts/check-pins.sh): the rest of start.sh is reached only with them.
ok_password=0123456789abcdef0123456789abcdef; ok_token=fedcba9876543210fedcba9876543210fedcba98
start "GATEWAY_OWN_CERT=1 but" -e GATEWAY_USER=flumen -e "GATEWAY_PASSWORD=$ok_password" -e "SPARK_CONNECT_GATEWAY_TOKEN=$ok_token" -e GATEWAY_OWN_CERT=1 -v "$tmp/empty:/data/own-tls"
echo "gateway: start.sh refuses an empty password, an empty token and a missing own certificate"
# Inputs that would change the Caddyfile or the token matcher are refused, and the message names the variable only.
start "PUBLIC_HOST is not valid" -e PUBLIC_HOST="a b" -e GATEWAY_USER=flumen -e "GATEWAY_PASSWORD=$ok_password" -e "SPARK_CONNECT_GATEWAY_TOKEN=$ok_token"
start "GATEWAY_USER is not valid" -e "GATEWAY_USER=ad{min" -e "GATEWAY_PASSWORD=$ok_password" -e "SPARK_CONNECT_GATEWAY_TOKEN=$ok_token"
start "SPARK_CONNECT_GATEWAY_TOKEN is not valid" -e GATEWAY_USER=flumen -e "GATEWAY_PASSWORD=$ok_password" -e "SPARK_CONNECT_GATEWAY_TOKEN=${ok_token}*"
start "SPARK_CONNECT_GATEWAY_TOKEN is not valid" -e GATEWAY_USER=flumen -e "GATEWAY_PASSWORD=$ok_password" -e SPARK_CONNECT_GATEWAY_TOKEN=abc
start "GATEWAY_PASSWORD is not valid" -e GATEWAY_USER=flumen -e GATEWAY_PASSWORD=short -e "SPARK_CONNECT_GATEWAY_TOKEN=$ok_token"
echo "gateway: start.sh refuses a PUBLIC_HOST, GATEWAY_USER, token or password of the wrong shape"
