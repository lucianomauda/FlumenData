"""Run one DAG to the end and report (`just dag-run <dag_id>`; runs in a one-off container of the airflow-init service).

One process, one login, no `airflow` CLI (each CLI call imports the whole application: about 146 MiB). It talks to
the API server of the stack (AIRFLOW_URL, default http://airflow:8080) as the admin, with AIRFLOW_ADMIN_PASSWORD
(the value of .env, the initial password: `just airflow-password` keeps .env in step).

It unpauses the DAG when it is paused (a run of a paused DAG does not start), triggers one run, polls it, prints
each task state change and the result, and puts the pause back the way it found it (also when it fails, and on
Ctrl-C). Nothing else of the DAG or of Airflow is changed.

Exit status:
  0  the run succeeded: every task succeeded (tasks that the DAG itself skipped next to tasks that succeeded do not
     change that: the benchmark DAG skips the runner of the scenario that has no container)
  1  the run failed: a task failed (its log tail is printed)
  3  the run ended without a failure, but EVERY task was skipped (for example the benchmark trigger, when
     `just bench-create` has not created a runner): the DAG did not do its work
  2  the recipe could not do its job: unknown DAG, import error, login or API error, or the run did not end in
     --timeout (then the DAG is left unpaused, because the run goes on; the message says how to pause it)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("AIRFLOW_URL", "http://airflow:8080").rstrip("/")


class ApiError(Exception):
    pass


def call(method: str, path: str, body: dict | None = None, token: str | None = None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as err:
        raw, status = err.read(), err.code
    except urllib.error.URLError as err:
        raise ApiError(f"cannot reach {BASE}: {err.reason}") from err
    try:
        return status, json.loads(raw) if raw else {}
    except ValueError:
        return status, {"text": raw.decode("utf-8", "replace")}


def main() -> int:
    parser = argparse.ArgumentParser(prog="dag-run")
    parser.add_argument("dag_id")
    parser.add_argument("--timeout", type=int, default=3600, help="seconds to wait for the run to end (default 3600)")
    args = parser.parse_args()
    user, password = os.environ.get("AIRFLOW_ADMIN_USER", "admin"), os.environ.get("AIRFLOW_ADMIN_PASSWORD", "")
    if not password:
        print("dag-run: AIRFLOW_ADMIN_PASSWORD is not set", file=sys.stderr)
        return 2
    status, body = call("POST", "/auth/token", {"username": user, "password": password})
    if status not in (200, 201):
        print(
            f"dag-run: login as {user} failed (HTTP {status}): "
            "is AIRFLOW_ADMIN_PASSWORD of .env the password Airflow has?",
            file=sys.stderr,
        )
        return 2
    token = body["access_token"]
    dag = f"/api/v2/dags/{args.dag_id}"

    # The DAG must be there, parsed, and without an import error.
    deadline = time.time() + 120
    while True:
        status, info = call("GET", dag, token=token)
        if status == 200 and not info.get("has_import_errors"):
            break
        if (status == 200 and info.get("has_import_errors")) or time.time() > deadline:
            print(
                f"dag-run: {args.dag_id} is not usable (HTTP {status}, import errors: "
                f"{info.get('has_import_errors')}): see the UI, 'Import errors'",
                file=sys.stderr,
            )
            return 2
        time.sleep(3)
    was_paused = bool(info["is_paused"])
    repause = True
    run_id = f"just_{time.strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    try:
        if was_paused:
            call("PATCH", dag, {"is_paused": False}, token)
            print(f"dag-run: {args.dag_id} was paused: unpaused for this run, paused again at the end")
        status, run = call("POST", f"{dag}/dagRuns", {"dag_run_id": run_id, "logical_date": None}, token)
        if status != 200:
            print(f"dag-run: could not trigger {args.dag_id} (HTTP {status}): {str(run)[:300]}", file=sys.stderr)
            return 2
        print(f"dag-run: run {run_id} started")
        seen: dict[str, str] = {}
        end = time.time() + args.timeout
        while True:
            _, run = call("GET", f"{dag}/dagRuns/{run_id}", token=token)
            _, tis = call("GET", f"{dag}/dagRuns/{run_id}/taskInstances", token=token)
            for ti in tis.get("task_instances", []):
                if seen.get(ti["task_id"]) != ti["state"]:
                    seen[ti["task_id"]] = ti["state"]
                    print(f"dag-run:   task {ti['task_id']}: {ti['state']}")
            if run.get("state") in ("success", "failed"):
                break
            if time.time() > end:
                repause = False  # the run goes on, and a paused DAG would not start its next tasks
                print(
                    f"dag-run: run {run_id} did not end in {args.timeout} s: it keeps running, and {args.dag_id} is "
                    "left UNPAUSED so that it can finish. Pause it afterwards with: "
                    f"docker compose --profile orchestration exec airflow airflow dags pause {args.dag_id}",
                    file=sys.stderr,
                )
                return 2
            time.sleep(3)
        states = {t["task_id"]: (t["state"], t.get("try_number")) for t in tis.get("task_instances", [])}
        failed = [t for t, (s, _) in states.items() if s in ("failed", "upstream_failed")]
        skipped = [t for t, (s, _) in states.items() if s == "skipped"]
        if run["state"] == "failed" or failed:
            for task_id, (state, tries) in states.items():
                if state == "failed":
                    path = f"{dag}/dagRuns/{run_id}/taskInstances/{task_id}/logs/{tries or 1}"
                    _, log = call("GET", path, token=token)
                    content = log.get("content", []) if isinstance(log, dict) else []
                    lines = []
                    for c in content:
                        if not isinstance(c, dict):
                            lines.append(str(c))
                            continue
                        lines.append(str(c.get("event", c)))
                        # Airflow keeps the exception of a failed task beside the text ("Task failed with exception"):
                        # without it the reason would be missing from the tail printed here.
                        errors = c.get("error_detail")
                        for err in errors if isinstance(errors, list) else []:
                            if isinstance(err, dict):
                                text = f"{err.get('exc_type', 'error')}: {err.get('exc_value', '')}"
                                lines.extend(text.splitlines()[:10])
                    print(f"dag-run: log of the failed task {task_id} (last 25 lines):")
                    for line in lines[-25:]:
                        print("  | " + line)
            print(f"dag-run: FAILED: {args.dag_id} run {run_id}: failed tasks {failed or 'none (the run failed)'}")
            return 1
        # A DAG whose tasks all ended skipped did not do its work. Some tasks skipped next to others that succeeded is a
        # DAG that chose what to run: the benchmark DAG skips the runner of the scenario that has no container.
        if skipped and not any(s == "success" for s, _ in states.values()):
            print(
                f"dag-run: SKIPPED: {args.dag_id} run {run_id} did not do its work: skipped tasks {skipped} "
                "(read the task log: the reason is there)"
            )
            return 3
        if skipped:
            done = sorted(t for t in states if t not in skipped)
            print(
                f"dag-run: SUCCESS: {args.dag_id} run {run_id}: {', '.join(done)} succeeded; skipped by the DAG "
                f"itself: {', '.join(sorted(skipped))}"
            )
            return 0
        print(f"dag-run: SUCCESS: {args.dag_id} run {run_id}: every task succeeded ({', '.join(sorted(states))})")
        return 0
    except ApiError as err:
        print(f"dag-run: {err}", file=sys.stderr)
        return 2
    finally:
        if was_paused and repause:
            try:
                call("PATCH", dag, {"is_paused": True}, token)
            except ApiError:
                print(f"dag-run: could not pause {args.dag_id} again: do it in the UI", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
