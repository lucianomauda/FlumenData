"""The example DAGs (dags/, task 3.2) and the Docker socket proxy (profile `orchestration`).

Skipped as a whole when `airflow` is not among the running services, like tests/test_11_airflow.py (and it fails,
not skips, when airflow is listed and unreachable).

* The four DAGs are there (parsed after this module started), without an import error, created paused
  (`is_paused_upon_creation`: a user may unpause or schedule them later), tagged `example`, documented; every task
  that writes (and VACUUM, and the benchmark trigger) is in the pool `fd_writer` with no Airflow retry; the pool
  has ONE slot (airflow-init sets it on every `up`).
* The tables the DAGs write are checked when they exist, like test_08: the partitioned table of example_pyspark_job,
  and the medallion tables after Delta maintenance (the counts of test_08 still hold).
* docker-socket-proxy: from the airflow container (a task of tests/airflow-dags/fdsmoke_proxy.py) every request that
  is not "inspect, logs, start or stop of flumendata-bench-runner-1" is refused (create, exec, build, wait, kill,
  remove, images, volumes, networks, other containers, ids, other indexes, API versions, dot-dot and encoded paths,
  other methods), nothing was created by a refused create, and from this container (the client network) the proxy
  cannot be reached at all, by name or by the IP address the probe saw. Every probe aims at something that cannot
  exist, so it is harmless even if the proxy were permissive.
* The benchmark DAG goes through the proxy end to end: with the runner container created (`just bench-create`) the
  task ends as the runner's own environment says it must (exit code and duration of the placeholder) and copies the
  container's log into the task log; without the container the task is SKIPPED with a message that names the
  recipe. With a runner that is not the placeholder (task 4.3) this test is skipped: it cannot know the outcome.
* Not here (they need Compose, which a test container cannot run): the cut-off tests (`docker compose stop`,
  `docker kill`, "marked failed" in the middle of a pipeline write and of a benchmark round) are
  `scripts/ci/airflow-cutoff.sh`, run by hand on a running stack; the pool reset by airflow-init; `just dag-run`.
"""

from __future__ import annotations

import datetime
import json
import socket
import time
import uuid

import pytest
from test_11_airflow import (
    ADMIN_PASSWORD,
    ADMIN_USER,
    COMPONENTS,
    _running,
    _wait_for,
    call,
    login_when_free,
)

pytestmark = pytest.mark.skipif(
    "airflow" not in _running, reason="airflow is not among the running services (profile `orchestration` is off)"
)

EXAMPLES = {
    "example_medallion_pipeline": ["run_pipeline", "check_gold"],
    "example_pyspark_job": ["write_events", "check_count"],
    "example_delta_maintenance": ["maintain"],
    "example_benchmark_trigger": ["run_benchmark"],
}
WRITERS = {"run_pipeline", "write_events", "maintain", "run_benchmark"}  # the tasks that must run in the pool
POOL = "fd_writer"
PROXY_DAG = "fdsmoke_proxy"
MODULE_START = time.time()


@pytest.fixture(scope="module", autouse=True)
def _airflow_ready():
    deadline = time.time() + 180
    while True:
        try:
            status, body = call("GET", "/api/v2/monitor/health")
            assert status == 200 and all(body[k]["status"] == "healthy" for k in COMPONENTS)
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(3)


@pytest.fixture(scope="module")
def token() -> str:
    assert ADMIN_PASSWORD, "AIRFLOW_ADMIN_PASSWORD is not set in the tests container"
    status, body = login_when_free(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (200, 201), f"admin login failed ({status})"
    return body["access_token"]


@pytest.fixture(scope="module")
def parsed(token):
    """Wait until the DAG processor has parsed the four example DAGs and the probe DAG AFTER this module started
    (it re-parses every 30 s; the rows of an earlier run are in the database already)."""

    def ready():
        for dag_id in [*EXAMPLES, PROXY_DAG]:
            status, dag = call("GET", f"/api/v2/dags/{dag_id}", token=token)
            stamp = dag.get("last_parsed_time") if status == 200 and isinstance(dag, dict) else None
            if not stamp or datetime.datetime.fromisoformat(stamp).timestamp() <= MODULE_START:
                return False
        return True

    _wait_for(ready, "the DAG processor to parse the example DAGs and fdsmoke_proxy again", 240, step=3)


def _task_log(token: str, dag_id: str, run_id: str, task_id: str, try_number: int) -> str:
    path = f"/api/v2/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}/logs/{try_number}"
    _, log = call("GET", path, token=token)
    content = log.get("content", []) if isinstance(log, dict) else []
    lines = []
    for c in content:
        lines.append(c if isinstance(c, str) else str(c.get("event", c)))
        for err in (c.get("error_detail") or []) if isinstance(c, dict) else []:  # the exception of a failed task
            lines.append(f"{err.get('exc_type')}: {err.get('exc_value')}")
    return "\n".join(lines)


def run_dag(token: str, dag_id: str, timeout: int = 300) -> dict:
    """Unpause, trigger, wait for the end, pause again, delete the run. Returns {state, tasks: {task_id: state},
    logs: {task_id: log of the last try}, xcom: {task_id: return value}} read BEFORE the run is deleted."""
    run_id = f"fdsmoke_{uuid.uuid4().hex[:8]}"
    assert call("PATCH", f"/api/v2/dags/{dag_id}", {"is_paused": False}, token)[0] == 200
    try:
        body = {"dag_run_id": run_id, "logical_date": None}
        status, run = call("POST", f"/api/v2/dags/{dag_id}/dagRuns", body, token)
        assert status == 200, (status, str(run)[:300])

        def finished():
            _, state = call("GET", f"/api/v2/dags/{dag_id}/dagRuns/{run_id}", token=token)
            return state if state.get("state") in ("success", "failed") else None

        state = _wait_for(finished, f"{dag_id} to finish", timeout, step=3)
        _, tis = call("GET", f"/api/v2/dags/{dag_id}/dagRuns/{run_id}/taskInstances", token=token)
        out = {"state": state["state"], "tasks": {}, "logs": {}, "xcom": {}}
        for ti in tis["task_instances"]:
            out["tasks"][ti["task_id"]] = ti["state"]
            out["logs"][ti["task_id"]] = _task_log(token, dag_id, run_id, ti["task_id"], ti["try_number"] or 1)
            path = f"/api/v2/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{ti['task_id']}/xcomEntries/return_value"
            status, xcom = call("GET", path, token=token)
            if status == 200:
                value = xcom["value"]
                if isinstance(value, str):
                    value = json.loads(value.replace("'", '"'))
                out["xcom"][ti["task_id"]] = value
        return out
    finally:
        call("PATCH", f"/api/v2/dags/{dag_id}", {"is_paused": True}, token)
        call("DELETE", f"/api/v2/dags/{dag_id}/dagRuns/{run_id}", token=token)


# ---- the four DAGs --------------------------------------------------------------------------------------


def test_the_four_example_dags_are_created_paused_tagged_and_documented(token, parsed):
    # The CURRENT pause state and schedule are the user's to change: only how the DAGs are written is checked.
    for dag_id in EXAMPLES:
        status, dag = call("GET", f"/api/v2/dags/{dag_id}/details", token=token)
        assert status == 200, (dag_id, status)
        assert not dag["has_import_errors"], f"{dag_id} has an import error"
        assert dag["is_paused_upon_creation"], f"{dag_id} must be created paused (is_paused_upon_creation=True)"
        assert "example" in {t["name"] for t in dag["tags"]}, (dag_id, dag["tags"])
        doc = dag["doc_md"] or ""
        assert "writes" in doc.lower(), f"{dag_id}: doc_md must say what it writes"
        assert "safe to run again" in doc.lower(), f"{dag_id}: doc_md must say that it is safe to run again"
        assert "fd_writer" in doc, f"{dag_id}: doc_md must name the pool"


def test_no_import_errors_anywhere(token, parsed):
    status, body = call("GET", "/api/v2/importErrors?limit=100", token=token)
    assert status == 200 and body["total_entries"] == 0, [e.get("filename") for e in body.get("import_errors", [])]


def test_every_writing_task_is_in_the_one_slot_pool_with_no_airflow_retry(token, parsed):
    found = set()
    for dag_id, tasks in EXAMPLES.items():
        status, body = call("GET", f"/api/v2/dags/{dag_id}/tasks", token=token)
        assert status == 200, (dag_id, status)
        by_id = {t["task_id"]: t for t in body["tasks"]}
        assert set(by_id) == set(tasks), (dag_id, sorted(by_id))
        for task_id, t in by_id.items():
            if task_id in WRITERS:
                found.add(task_id)
                assert t["pool"] == POOL, f"{dag_id}.{task_id} must run in the pool {POOL}, not {t['pool']}"
                assert t["retries"] == 0, f"{dag_id}.{task_id}: retries must be 0 (a retry would repeat any error)"
            else:
                assert t["pool"] != POOL, f"{dag_id}.{task_id} only reads: it must not hold the writers' slot"
    assert found == WRITERS


def test_the_writers_pool_has_one_slot(token):
    status, pool = call("GET", f"/api/v2/pools/{POOL}", token=token)
    assert status == 200, (status, str(pool)[:200])
    assert pool["slots"] == 1, f"the pool {POOL} has {pool['slots']} slots: airflow-init sets it back to 1 on every up"


# ---- the tables ------------------------------------------------------------------------------------------


def test_the_pyspark_job_table_when_it_exists(spark):
    if not spark.catalog.tableExists("example_pyspark.daily_events"):
        pytest.skip("run `just dag-run example_pyspark_job` first: its table does not exist on this stack")
    detail = spark.sql("DESCRIBE DETAIL example_pyspark.daily_events").collect()[0]
    assert detail["format"] == "delta" and list(detail["partitionColumns"]) == ["event_date"]
    assert detail["location"].startswith("s3a://lakehouse/warehouse/example_pyspark.db/"), detail["location"]
    assert spark.table("example_pyspark.daily_events").count() == 70000
    assert spark.sql("SELECT count(DISTINCT event_date) FROM example_pyspark.daily_events").collect()[0][0] == 10
    info = {r[0]: r[1] for r in spark.sql("DESCRIBE DATABASE example_pyspark").collect()}
    assert info["Location"] == "s3a://lakehouse/warehouse/example_pyspark.db", info


def test_the_medallion_tables_when_they_exist_hold_the_figures_of_test_08(spark):
    if not spark.catalog.tableExists("medallion_gold.daily_sales"):
        pytest.skip("run `just dag-run example_medallion_pipeline` first: the medallion tables do not exist")
    counts = {
        "medallion_bronze.orders_raw": 312,
        "medallion_silver.orders": 294,
        "medallion_gold.daily_sales": 31,
        "medallion_gold.sales_by_country_product": 30,
    }
    for table, expected in counts.items():
        assert spark.table(table).count() == expected, table  # also after OPTIMIZE and VACUUM of the maintenance DAG


# ---- docker-socket-proxy -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def proxy_answers(token, parsed):
    """What docker-socket-proxy answers to tests/airflow-dags/fdsmoke_proxy.py (sent from the airflow container)."""
    result = run_dag(token, PROXY_DAG, timeout=240)
    logs = "\n".join(f"--- log of {task}:\n{log}" for task, log in result["logs"].items())
    assert result["state"] == "success", f"{PROXY_DAG} ended {result['state']} {result['tasks']}\n{logs}"
    return result["xcom"]["probe"]


def test_the_proxy_refuses_everything_but_inspect_logs_start_and_stop_of_the_runner(proxy_answers):
    refused = proxy_answers["refused"]
    assert len(refused) >= 50, "the probe list shrank"
    passed = {n: a for n, a in refused.items() if a[0] not in (403, 405)}
    assert not passed, f"the proxy let these through (or answered something else than 403/405): {passed}"
    for name, (_status, body) in refused.items():
        assert "No such container" not in body and "message" not in body, f"{name}: Docker answered: {body!r}"


def test_the_proxy_lets_the_runner_calls_through_to_docker(proxy_answers):
    allowed = proxy_answers["allowed"]
    for name, (status, body) in allowed.items():
        # Docker's own answer: 200 when the container exists, 404 when it does not (the proxy said nothing).
        assert status in (200, 404), (name, status, body)
    assert allowed["inspect"][0] == allowed["inspect, with a query"][0]


def test_the_probes_changed_nothing(proxy_answers):
    """The runner (the one container the proxy lets through) is the same container, in the same state, after all
    the probes (a create, a kill or a remove that got through would show here, if it aimed at the runner)."""
    assert proxy_answers["runner_before"] == proxy_answers["runner_after"], proxy_answers


def test_the_proxy_cannot_be_reached_from_the_client_network(proxy_answers):
    """The proxy is on the `internal` network, shared only with airflow: this container is on `default`. Both the
    name and the address of the proxy (the probe DAG saw it from airflow) are tried: a name that does not resolve
    would pass the first on its own."""
    address = proxy_answers["proxy_address"]
    assert address and address[0].isdigit(), f"the probe did not return the proxy's address: {address!r}"
    for host in ("docker-socket-proxy", address):
        with pytest.raises(OSError):
            socket.create_connection((host, 2375), timeout=5)


# ---- the benchmark DAG through the proxy ---------------------------------------------------------------------


def test_the_benchmark_dag_runs_through_the_proxy_or_is_skipped_with_the_recipe_named(token, parsed, proxy_answers):
    env = proxy_answers["runner_environment"]  # None: no runner container; else its BENCH_PLACEHOLDER_* variables
    if env is not None and not {"BENCH_PLACEHOLDER_SECONDS", "BENCH_PLACEHOLDER_EXIT"} <= set(env):
        pytest.skip("the runner container is not the placeholder (task 4.3): this test cannot know how it ends")
    seconds, code = (int(env["BENCH_PLACEHOLDER_SECONDS"]), int(env["BENCH_PLACEHOLDER_EXIT"])) if env else (0, 0)
    result = run_dag(token, "example_benchmark_trigger", timeout=seconds + 240)
    log = result["logs"]["run_benchmark"]
    if env is None:
        assert result["tasks"] == {"run_benchmark": "skipped"}, result["tasks"]
        assert result["state"] == "success"
        assert "just bench-create" in log and "just down" in log, log[-500:]
    elif code == 0:
        assert result["tasks"] == {"run_benchmark": "success"}, (result["tasks"], log[-1500:])
        assert result["xcom"]["run_benchmark"]["exit_code"] == 0
        assert "bench-runner (placeholder" in log and "finished, exit code 0" in log, log[-1500:]
    else:
        assert result["tasks"] == {"run_benchmark": "failed"}, (result["tasks"], log[-1500:])
        assert f"exited with code {code}" in log and f"finished, exit code {code}" in log, log[-1500:]
