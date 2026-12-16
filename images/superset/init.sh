#!/bin/sh
# superset-init (compose/bi.yaml): the one-shot that prepares Superset on every `just up bi`.
# Idempotent: every step is safe to run again. Any failing step stops it (set -e), so `superset`
# (which waits for this container to exit 0) never starts on a half-prepared metadata database.
set -eu

echo "superset-init: database upgrade"
superset db upgrade
echo "superset-init: roles and permissions"
superset init
# The admin user (only if absent), the Trino connection and the sample datasets.
exec python /opt/flumendata/provision.py
