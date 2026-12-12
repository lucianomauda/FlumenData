#!/bin/bash
# Readiness checks of the Spark roles, used as Compose healthchecks:
#   healthcheck: { test: ["CMD", "spark-healthcheck", "<role>"] }
# Each check asks the service itself, so "healthy" means the role really works
# (not just that its JVM is alive). Only curl and the image's Python are used.
#
#   master   the master's REST/JSON status is ALIVE
#   worker   this worker is registered with the master and ALIVE there
#   connect  the Spark Connect gRPC server accepts a session (an AnalyzePlan
#            request for the Spark version, sent as a raw gRPC frame; no
#            executors are needed, so it works while the cluster is idle)
#   history  the History Server answers its REST API
set -euo pipefail

role="${1:?usage: spark-healthcheck master|worker|connect|history}"

case "$role" in
  master)
    out="$(curl -fsS --max-time 4 http://127.0.0.1:8080/json/)"
    grep -Eq '"status" *: *"ALIVE"' <<<"$out"
    ;;
  worker)
    exec /opt/python/bin/python -I - <<'PY'
import json
import urllib.request

def get(url):
    with urllib.request.urlopen(url, timeout=4) as r:
        return json.load(r)

me = get("http://127.0.0.1:8081/json/")["id"]
master = get("http://spark-master:8080/json/")
assert any(w["id"] == me and w["state"] == "ALIVE" for w in master["workers"]), "not registered"
PY
    ;;
  connect)
    # Frame = 1 flag byte (0) + 4 byte big-endian length (46) + the message:
    #   AnalyzePlanRequest { session_id = <fixed uuid>, user_context { user_id = "hc" },
    #                        spark_version {} }
    # A fixed session id keeps the server from accumulating sessions.
    # COUPLED TO SPARK_VERSION: the field numbers are those of spark.connect
    # AnalyzePlanRequest in Spark 4.2.1 (session_id = 1, user_context = 2,
    # spark_version = 10); re-check them in connect/base.proto when SPARK_VERSION
    # changes. A wrong number makes the server answer with a gRPC error and the
    # service never turns healthy (it fails loudly, not silently).
    out="$(printf '\000\000\000\000\056\012\044%s\022\004\012\002hc\122\000' \
        '00000000-0000-4000-8000-0000000000fd' |
      curl -sS --max-time 6 --http2-prior-knowledge -D - -o /dev/null \
        -H 'content-type: application/grpc' -H 'te: trailers' --data-binary @- \
        http://127.0.0.1:15002/spark.connect.SparkConnectService/AnalyzePlan)"
    grep -iq '^grpc-status: 0' <<<"$out"
    ;;
  history)
    curl -fsS --max-time 4 -o /dev/null http://127.0.0.1:18080/api/v1/version
    ;;
  *)
    echo "unknown role: $role" >&2
    exit 2
    ;;
esac
