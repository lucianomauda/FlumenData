"""Health check of the `airflow` container (compose/orchestration.yaml).

Healthy only when the API server answers AND the metadata database, the scheduler, the DAG processor and the
triggerer all report "healthy" in GET /api/v2/monitor/health, with a heartbeat NEWER than the start of this
container. Each of the three processes heartbeats into the metadata database, so a process that died or hangs
turns the container unhealthy within the heartbeat threshold (30 s); a process that exits at once ends the
container (serve.sh). The start mark is the file /tmp/airflow-started that serve.sh writes (a tmpfs, so it is
new on every start): after a restart or a recreate the database still holds the heartbeats of the previous
run, which Airflow calls healthy for 30 s, and without the comparison the service would look ready at once.
Prints the failing component, never a credential (the endpoint needs none). Exit status 0 = healthy.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

# The API lives under the path of [api] base_url when the gateway mode sets one (AIRFLOW__API__BASE_URL: /airflow/).
PREFIX = urllib.parse.urlsplit(os.environ.get("AIRFLOW__API__BASE_URL", "")).path.rstrip("/")
URL = f"http://127.0.0.1:8080{PREFIX}/api/v2/monitor/health"
START_MARK = "/tmp/airflow-started"
HEARTBEATS = {
    "scheduler": "latest_scheduler_heartbeat",
    "dag_processor": "latest_dag_processor_heartbeat",
    "triggerer": "latest_triggerer_heartbeat",
}


def main() -> int:
    try:
        with open(START_MARK, encoding="ascii") as mark:
            started = datetime.datetime.fromtimestamp(float(mark.read().strip()), datetime.UTC)
    except (OSError, ValueError):
        print(f"unhealthy: {START_MARK} is missing (serve.sh did not start)")
        return 1
    try:
        with urllib.request.urlopen(URL, timeout=8) as response:  # noqa: S310 (fixed http URL)
            health = json.load(response)
    except Exception as err:  # noqa: BLE001 (any failure means unhealthy)
        print(f"unhealthy: {URL}: {type(err).__name__}")
        return 1
    bad = []
    if (health.get("metadatabase") or {}).get("status") != "healthy":
        bad.append("metadatabase=" + str((health.get("metadatabase") or {}).get("status")))
    for name, field in HEARTBEATS.items():
        component = health.get(name) or {}
        if component.get("status") != "healthy":
            bad.append(f"{name}={component.get('status')}")
            continue
        try:
            beat = datetime.datetime.fromisoformat(component[field])
        except (KeyError, TypeError, ValueError):
            bad.append(f"{name}=no heartbeat")
            continue
        if beat < started:
            bad.append(f"{name}=heartbeat older than the start")
    if bad:
        print("unhealthy: " + ", ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
