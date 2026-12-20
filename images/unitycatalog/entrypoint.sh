#!/bin/bash
# FlumenData Unity Catalog entrypoint.
#
# 1. validates the required environment,
# 2. runs the server's own schema step, `--upgrade-schema` (idempotent: it sets up an empty
#    database, applies the steps that are missing and does nothing at the current version; the
#    server itself never changes the schema, and Hibernate's schema generation is refused),
# 3. execs the server in the foreground (the JVM is this process, so it gets SIGTERM from the
#    init process and drains before it exits).
#
# The server reads EVERY environment variable UC_<KEY> as one of its settings. The two it must
# read by design are the secrets below; FlumenData's own variables use the prefix FD_UC_ and are
# removed from the environment before the JVM starts.
#
# Environment:
#   UC_HIBERNATE_CONNECTION_PASSWORD    required, read by the server: the password of the `unitycatalog` role
#   UC_SERVER_CREDENTIAL_ENCRYPTION_KEY required, read by the server: 32 random bytes in base64; encrypts the
#                                       secret of an S3-compatible storage credential in the database
#   FD_UC_JAVA_OPTS                     JVM options, default below (heap 512m inside the 1 GB limit)
#   FD_UC_SKIP_SCHEMA_UPGRADE=true      skip the schema step (for debugging only)
# The catalog bootstrap (credential, external locations, catalog) is not run from here: it is the
# `post_start` hook of the container (compose/uc.yaml), which runs `uc-bootstrap` with the S3 key in the
# hook's own environment.
set -euo pipefail

: "${UC_HIBERNATE_CONNECTION_PASSWORD:?UC_HIBERNATE_CONNECTION_PASSWORD is required}"
: "${UC_SERVER_CREDENTIAL_ENCRYPTION_KEY:?UC_SERVER_CREDENTIAL_ENCRYPTION_KEY is required}"

# The JVM options: heap, and the off-heap parts capped so that heap + caps + threads fit the
# container limit by construction (the numbers are measured, see compose/uc.yaml).
default_opts="-Xms256m -Xmx512m -XX:MaxMetaspaceSize=192m -XX:ReservedCodeCacheSize=64m \
-XX:MaxDirectMemorySize=128m -XX:ActiveProcessorCount=2 -XX:+ExitOnOutOfMemoryError \
-Djava.io.tmpdir=/tmp -Dlog4j2.shutdownHookEnabled=false"
read -r -a opts <<< "${FD_UC_JAVA_OPTS:-$default_opts}"
skip_schema="${FD_UC_SKIP_SCHEMA_UPGRADE:-false}"
# The healthcheck and the hook read the container's configured environment, not the JVM's.
unset FD_UC_JAVA_OPTS FD_UC_SKIP_SCHEMA_UPGRADE FD_UC_CATALOG FD_UC_STORAGE_ROOT FD_UC_EXTERNAL_ROOT FD_UC_HOST FD_UC_PORT

# The classpath is the file written at build time, in the order of the upstream server's classpath
# (the JVM's own expansion of a wildcard would follow the directory order of the host's file system,
# and a few classes exist in two jars).
cp=""
while read -r _ name; do cp="${cp:+$cp:}/opt/unitycatalog/lib/$name"; done < /opt/unitycatalog/classpath.txt
cd /opt/unitycatalog

# The server reads etc/conf relative to its working directory and, without a token signing key file, writes
# a key pair there at start (it is only used to sign tokens, which authorization=disable never issues). The
# root filesystem is read-only, so etc/conf is a tmpfs owned by the runtime user (compose mounts it) and
# the static configuration, /opt/unitycatalog/conf (a read-only mount of conf/unitycatalog over the baked
# copy), is copied into it. The key pair therefore lives in memory only and changes at every start.
if [ -d /opt/unitycatalog/etc/conf ] && [ -w /opt/unitycatalog/etc/conf ]; then
  command cp -R /opt/unitycatalog/conf/. /opt/unitycatalog/etc/conf/
fi

if [ "$skip_schema" != "true" ]; then
  echo "Initializing or upgrading the Unity Catalog schema"
  java "${opts[@]}" -cp "$cp" io.unitycatalog.server.UnityCatalogServer --upgrade-schema
  echo "Unity Catalog schema is ready."
fi

exec java "${opts[@]}" -cp "$cp" io.unitycatalog.server.UnityCatalogServer "$@"
