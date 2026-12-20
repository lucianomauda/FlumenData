#!/bin/bash
# Bootstrap of the Unity Catalog server (a Compose `post_start` hook of the server's container): creates, through the
# REST API, what Spark needs to create managed tables on RustFS. Idempotent: it converges what exists.
#
#   credential         `rustfs`: the S3 workload key (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY), an
#                      s3_compatible_access_key credential (the server stores the secret encrypted)
#   external location  `lakehouse`: FD_UC_STORAGE_ROOT on the S3-compatible endpoint S3_ENDPOINT (the managed
#                      storage of the catalog), and `lakehouse-external`: FD_UC_EXTERNAL_ROOT (the place of
#                      external tables; UC's documentation says it refuses them under a managed root, 0.8.0 does not)
#   catalog            FD_UC_CATALOG, whose managed storage root is FD_UC_STORAGE_ROOT
#
# No curl in the image: plain HTTP/1.0 over bash's /dev/tcp. The secret is in the request body only
# (never on a command line).
#
# Environment (FlumenData's own names carry the FD_UC_ prefix: the server reads every UC_<KEY> variable as
# one of its settings): FD_UC_HOST (default 127.0.0.1: it runs inside the server's container), FD_UC_PORT
# (8080), FD_UC_CATALOG (uc), FD_UC_STORAGE_ROOT (s3://lakehouse/uc), FD_UC_EXTERNAL_ROOT
# (s3://lakehouse/uc-external), S3_ENDPOINT (http://rustfs:9000), AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY.
# Static S3 key only: a credential with a role (STS) was probed by hand, see docs/adr/0012-unity-catalog.md.
set -euo pipefail

host="${FD_UC_HOST:-127.0.0.1}"
port="${FD_UC_PORT:-8080}"
catalog="${FD_UC_CATALOG:-uc}"
root="${FD_UC_STORAGE_ROOT:-s3://lakehouse/uc}"
external="${FD_UC_EXTERNAL_ROOT:-s3://lakehouse/uc-external}"
endpoint="${S3_ENDPOINT:-http://rustfs:9000}"
: "${AWS_ACCESS_KEY_ID:?AWS_ACCESS_KEY_ID is required}"
: "${AWS_SECRET_ACCESS_KEY:?AWS_SECRET_ACCESS_KEY is required}"
api=/api/2.1/unity-catalog

# Only characters that need no JSON escaping are accepted in what goes into a body.
for v in "$catalog" "$root" "$external" "$endpoint" "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY"; do
  case "$v" in *[!A-Za-z0-9_./:@+=-]*) echo "uc-bootstrap: a value has a character that needs JSON escaping" >&2; exit 1 ;; esac
done

# http METHOD PATH [BODY]: sets STATUS and BODY.
http() {
  local method="$1" path="$2" payload="${3:-}" reply
  exec 3<>"/dev/tcp/${host}/${port}"
  printf '%s %s HTTP/1.0\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s' \
    "$method" "$path" "$host" "${#payload}" "$payload" >&3
  reply="$(cat <&3)" || true
  exec 3<&-
  STATUS="$(printf '%s' "$reply" | head -n 1 | cut -d' ' -f2)"
  BODY="${reply#*$'\r\n\r\n'}"
}

# ensure NAME GET_PATH POST_PATH CREATE_BODY [UPDATE_BODY]: create when absent (404); otherwise
# update it when an update body is given.
ensure() {
  local name="$1" get="$2" post="$3" create="$4" update="${5:-}"
  http GET "$get"
  case "$STATUS" in
    200)
      if [ -n "$update" ]; then
        http PATCH "$get" "$update"
        [ "$STATUS" = 200 ] || { echo "uc-bootstrap: updating $name failed: HTTP $STATUS $BODY" >&2; exit 1; }
        echo "uc-bootstrap: $name updated"
      else
        echo "uc-bootstrap: $name exists"
      fi
      ;;
    404)
      http POST "$post" "$create"
      [ "$STATUS" = 200 ] || { echo "uc-bootstrap: creating $name failed: HTTP $STATUS $BODY" >&2; exit 1; }
      echo "uc-bootstrap: $name created"
      ;;
    *)
      echo "uc-bootstrap: looking up $name failed: HTTP $STATUS $BODY" >&2
      exit 1
      ;;
  esac
}

# The hook runs as soon as the container starts, before the server listens: wait up to 3 minutes for its API.
STATUS=""
for _ in $(seq 1 90); do
  { http GET "$api/catalogs"; } 2>/dev/null && [ "$STATUS" = 200 ] && break
  sleep 2
done
[ "$STATUS" = 200 ] || { echo "uc-bootstrap: the server does not answer (HTTP ${STATUS:-none})" >&2; exit 1; }

keys="\"access_key_id\":\"${AWS_ACCESS_KEY_ID}\",\"secret_access_key\":\"${AWS_SECRET_ACCESS_KEY}\""
s3="{${keys}}"

ensure "credential rustfs" "$api/credentials/rustfs" "$api/credentials" \
  "{\"name\":\"rustfs\",\"purpose\":\"STORAGE\",\"comment\":\"S3 workload key of the lakehouse\",\"s3_compatible_access_key\":${s3}}" \
  "{\"s3_compatible_access_key\":${s3}}"

ensure "external location lakehouse" "$api/external-locations/lakehouse" "$api/external-locations" \
  "{\"name\":\"lakehouse\",\"url\":\"${root}\",\"credential_name\":\"rustfs\",\"endpoint\":\"${endpoint}\",\"path_style_access\":true}"

ensure "external location lakehouse-external" "$api/external-locations/lakehouse-external" "$api/external-locations" \
  "{\"name\":\"lakehouse-external\",\"url\":\"${external}\",\"credential_name\":\"rustfs\",\"endpoint\":\"${endpoint}\",\"path_style_access\":true}"

ensure "catalog $catalog" "$api/catalogs/$catalog" "$api/catalogs" \
  "{\"name\":\"${catalog}\",\"comment\":\"FlumenData proof of concept\",\"storage_root\":\"${root}\"}"

echo "uc-bootstrap: done"
