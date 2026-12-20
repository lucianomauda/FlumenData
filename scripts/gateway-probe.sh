#!/usr/bin/env bash
# The gateway tests of `just test` (task 5.1): runs tests/test_15_gateway.py in the container `gateway-probe` (the `edge`
# network only: a route to Caddy and to nothing else, the way a computer on the LAN has none) with the PUBLIC root
# certificate of the gateway's CA, then the live check of the host's port bindings (scripts/ci/check-gateway-live.sh).
#
#   scripts/gateway-probe.sh <running services, comma separated> [pytest arguments...]
#
# The probe runs test_15 only: an argument that names a test file or a test (`test_03_delta.py`, `file.py::test`) belongs
# to the main run and is not passed on (tests/conftest.py deselects anything else as well). A selection that leaves no
# gateway test (`-k delta`) is not a failure (pytest exit status 5). Exit status: 0, or the first failure.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=scripts/env-setting.sh
. scripts/env-setting.sh

services="${1:?usage: gateway-probe.sh <services> [pytest arguments]}"; shift
args=()
for a in "$@"; do
  case "$a" in
    test_*.py | test_*.py::* | tests/* | */test_*.py | *::*) ;;
    *) args+=("$a") ;;
  esac
done

rc=0
d="$(setting DATA_DIR)"; d="${d:-./data}"
if [ -n "$(setting GATEWAY_OWN_CERT)" ]; then
  # Own certificate: the probe trusts the CA that signed it (DATA_DIR/gateway/own-tls/ca.pem), which the owner provides.
  pem="$(cat "$d/gateway/own-tls/ca.pem" 2>/dev/null || true)"
else
  pem="$(cat "$d/gateway/caddy/pki/authorities/local/root.crt" 2>/dev/null || true)"
fi
if [ -z "$pem" ]; then
  echo "The gateway has no root certificate to test with (internal CA: DATA_DIR/gateway/caddy/pki/authorities/local/root.crt; own certificate: DATA_DIR/gateway/own-tls/ca.pem)." >&2
  rc=1
else
  prc=0
  TEST_GATEWAY_ROOT_PEM="$pem" TEST_RUNNING_SERVICES="$services" \
    docker compose --profile test run --rm --no-deps gateway-probe pytest test_15_gateway.py ${args[@]+"${args[@]}"} || prc=$?
  if [ "$prc" -ne 0 ] && [ "$prc" -ne 5 ]; then rc="$prc"; fi
fi
scripts/ci/check-gateway-live.sh || rc=$?
exit "$rc"
