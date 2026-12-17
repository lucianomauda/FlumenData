"""A tiny Airflow API client for scripts/ci/airflow-cutoff.sh (run in a one-off container of the airflow-init
service, which has AIRFLOW_ADMIN_PASSWORD and reaches http://airflow:8080). One command per call, one line out
(or the log). Exit 2 when the API cannot be reached (for example Airflow is down).

  paused <dag>                 prints "true" or "false"
  pause|unpause <dag>
  trigger <dag> <run_id>       prints the HTTP status
  run <dag> <run_id>           prints the run state
  ti <dag> <run_id> <task>     prints "<state> <try number>"
  fail <dag> <run_id> <task>   a person marks the task failed
  clear <dag> <run_id> <task>  a person clears the task
  log <dag> <run_id> <task> <try>
  var-get|var-del <key>
  delete-run <dag> <run_id>
"""

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("AIRFLOW_URL", "http://airflow:8080")


def call(method, path, body=None, token=None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw, status = response.read(), response.status
    except urllib.error.HTTPError as err:
        raw, status = err.read(), err.code
    except Exception as err:  # noqa: BLE001
        print("API-DOWN", type(err).__name__, err)
        sys.exit(2)
    try:
        return status, json.loads(raw) if raw else {}
    except ValueError:
        return status, {"text": raw.decode("utf-8", "replace")}


def main() -> None:
    status, body = call(
        "POST", "/auth/token", {"username": "admin", "password": os.environ["AIRFLOW_ADMIN_PASSWORD"]}
    )
    if status not in (200, 201):
        print("LOGIN-FAILED", status)
        sys.exit(2)
    token = body["access_token"]
    cmd, a = sys.argv[1], sys.argv[2:]
    dag = f"/api/v2/dags/{a[0]}" if a else ""
    if cmd == "paused":
        print(str(call("GET", dag, token=token)[1].get("is_paused")).lower())
    elif cmd in ("pause", "unpause"):
        print(call("PATCH", dag, {"is_paused": cmd == "pause"}, token)[0])
    elif cmd == "trigger":
        print(call("POST", f"{dag}/dagRuns", {"dag_run_id": a[1], "logical_date": None}, token)[0])
    elif cmd == "run":
        print(call("GET", f"{dag}/dagRuns/{a[1]}", token=token)[1].get("state"))
    elif cmd == "ti":
        ti = call("GET", f"{dag}/dagRuns/{a[1]}/taskInstances/{a[2]}", token=token)[1]
        print(ti.get("state"), ti.get("try_number"))
    elif cmd == "fail":
        print(call("PATCH", f"{dag}/dagRuns/{a[1]}/taskInstances/{a[2]}", {"new_state": "failed"}, token)[0])
    elif cmd == "clear":
        body = {"dry_run": False, "task_ids": [a[2]], "dag_run_id": a[1], "only_failed": False}
        print(call("POST", f"{dag}/clearTaskInstances", body, token)[0])
    elif cmd == "log":
        _, log = call("GET", f"{dag}/dagRuns/{a[1]}/taskInstances/{a[2]}/logs/{a[3]}", token=token)
        for c in log.get("content", []) if isinstance(log, dict) else []:
            if isinstance(c, str):
                print(c)
                continue
            print(f"{c.get('event', c)} | {c.get('timestamp', '')}")
            for err in c.get("error_detail") or []:  # the exception of a failed task is here, not in the event
                print(f"{err.get('exc_type')}: {err.get('exc_value')} | {c.get('timestamp', '')}")
    elif cmd == "var-get":
        status, var = call("GET", f"/api/v2/variables/{a[0]}", token=token)
        print(var.get("value") if status == 200 else "(none)")
    elif cmd == "var-del":
        print(call("DELETE", f"/api/v2/variables/{a[0]}", token=token)[0])
    elif cmd == "delete-run":
        print(call("DELETE", f"{dag}/dagRuns/{a[1]}", token=token)[0])
    else:
        sys.exit(f"unknown command {cmd}")


main()
