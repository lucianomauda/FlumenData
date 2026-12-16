#!/bin/sh
# The Superset web server (compose/bi.yaml, service `superset`): gunicorn with a small, fixed
# footprint for the 1 GiB container limit.
#   --workers 2 --threads 4   2 processes x 4 threads (gthread): enough for one user, small in memory
#   --timeout 120             a slow Trino query may keep a request open for a while; Superset's own
#                             SQLLAB_TIMEOUT (90 s) and SUPERSET_WEBSERVER_TIMEOUT (100 s) in
#                             conf/superset/superset_config.py stay below it
#   --max-requests 1000       recycle a worker now and then (jitter: not both at once), which bounds
#                             the slow growth of a long-lived Python process
#   --worker-tmp-dir /dev/shm gunicorn's heartbeat files in memory (the root filesystem is read-only)
#   --limit-request-*         the largest values gunicorn allows for the request line (8190): the
#                             Explore view puts its state in the URL
# Logs go to stderr/stdout (docker logs); the access log is off (the health check would fill it).
set -eu
exec gunicorn \
  --bind 0.0.0.0:8088 \
  --workers 2 --worker-class gthread --threads 4 \
  --timeout 120 --keep-alive 5 \
  --max-requests 1000 --max-requests-jitter 100 \
  --worker-tmp-dir /dev/shm \
  --limit-request-line 8190 --limit-request-field_size 16380 \
  --error-logfile - \
  "superset.app:create_app()"
