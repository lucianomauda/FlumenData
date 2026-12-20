#!/bin/bash
# Readiness check of the Unity Catalog server: a real API call, not a port. It asks for the list of
# catalogs and requires "HTTP 200" with the JSON object that the API answers with (no curl in the
# image: plain HTTP/1.0 over bash's /dev/tcp). Compose: healthcheck: { test: ["CMD", "uc-healthcheck"] }
# FD_UC_CATALOG: when set, that catalog must be in the list (what the bootstrap creates).
set -u
host="${FD_UC_HOST:-127.0.0.1}"
port="${FD_UC_PORT:-8080}"
exec 3<>"/dev/tcp/${host}/${port}" || exit 1
printf 'GET /api/2.1/unity-catalog/catalogs HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n' "$host" >&3
reply="$(cat <&3)" || true
exec 3<&-
case "$reply" in
  "HTTP/1.1 200"* | "HTTP/1.0 200"*) ;;
  *) echo "uc-healthcheck: unexpected answer: ${reply%%$'\r'*}" >&2; exit 1 ;;
esac
if [ -n "${FD_UC_CATALOG:-}" ]; then
  case "$reply" in
    *"\"name\":\"${FD_UC_CATALOG}\""*) ;;
    *) echo "uc-healthcheck: catalog ${FD_UC_CATALOG} is not listed" >&2; exit 1 ;;
  esac
fi
