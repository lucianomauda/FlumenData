#!/bin/bash
# FlumenData Hive Metastore entrypoint.
#
# 1. validates the required environment,
# 2. runs `schematool -initOrUpgradeSchema` (idempotent: it creates the schema on
#    an empty database, upgrades an older one and does nothing at the current
#    version; nothing else may create tables: datanucleus auto-creation is off
#    and schema verification is on),
# 3. execs the metastore in the foreground.
#
# Environment (all read by /opt/hive/conf/metastore-site.xml and core-site.xml):
#   METASTORE_DB_PASSWORD    required
#   METASTORE_DB_HOST        default postgres
#   METASTORE_DB_PORT        default 5432
#   METASTORE_DB_NAME        default metastore
#   METASTORE_DB_USER        default metastore
#   AWS_ENDPOINT_URL          default http://rustfs:9000
#   AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY   required for s3a:// locations
#   AWS_REGION               default us-east-1
#   HADOOP_HEAPSIZE          JVM heap in MB, default 512
#   METASTORE_SKIP_SCHEMA_INIT=true   skip schematool (for debugging only)
set -euo pipefail

: "${METASTORE_DB_PASSWORD:?METASTORE_DB_PASSWORD is required}"
export METASTORE_DB_HOST="${METASTORE_DB_HOST:-postgres}"
export METASTORE_DB_PORT="${METASTORE_DB_PORT:-5432}"
export METASTORE_DB_NAME="${METASTORE_DB_NAME:-metastore}"
export METASTORE_DB_USER="${METASTORE_DB_USER:-metastore}"
export HADOOP_HEAPSIZE="${HADOOP_HEAPSIZE:-512}"

# Extra JVM options for the service and for schematool (optional).
export HADOOP_CLIENT_OPTS="${HADOOP_CLIENT_OPTS:-} ${SERVICE_OPTS:-}"

if [ "${METASTORE_SKIP_SCHEMA_INIT:-false}" != "true" ]; then
  echo "Initializing or upgrading the metastore schema on ${METASTORE_DB_HOST}:${METASTORE_DB_PORT}/${METASTORE_DB_NAME}"
  "${HIVE_HOME}/bin/schematool" -dbType postgres -initOrUpgradeSchema
  echo "Metastore schema is ready."
fi

export METASTORE_PORT="${METASTORE_PORT:-9083}"
exec "${HIVE_HOME}/bin/start-metastore"
