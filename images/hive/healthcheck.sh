#!/bin/bash
# TCP healthcheck of the metastore Thrift port (no nc/curl in the image).
# Compose: healthcheck: { test: ["CMD", "hive-healthcheck"] }
exec 3<>"/dev/tcp/127.0.0.1/${METASTORE_PORT:-9083}"
