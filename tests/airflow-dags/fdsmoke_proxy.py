"""DAG of the smoke tests (tests/test_12_dags.py): NOT an example for users.

docker-socket-proxy is reachable only from the `airflow` container (the `internal` network), so the refusals of
the proxy are probed from here, by a task that runs where a real DAG runs, and tests/test_12_dags.py reads the
answers from the XCom. Paused, tagged `fdsmoke`; only the tests trigger it.

EVERY PROBE AIMS AT SOMETHING THAT CANNOT EXIST, so that it does no harm even if the proxy were permissive: the
verbs that change something (start, stop, kill, exec, remove, ...) name `flumendata-bench-runner-9` or
`flumendata-absent-1`, a prune filters on a label nothing has, a pull names an image that cannot be fetched, and
every POST carries a body that is not JSON (Docker would create a volume from an EMPTY body). Only the reads
(inspect, logs) name the real runner. Never run these probes against a proxy whose allowlist was widened to find
out what it would do.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import urllib.parse

import pendulum
from airflow.sdk import dag, task

RUNNER = "flumendata-bench-runner-1"
RUNNER_2 = "flumendata-bench-runner-2-1"  # scenario 4x8 (the second exact name of the allowlist)
W = "flumendata-bench-runner-9"  # the name the write verbs aim at: no such container (the allowlist is index 1 only)
ABSENT = "flumendata-absent-1"
HEX64 = "0123456789abcdef" * 4
NEVER = urllib.parse.quote(json.dumps({"label": ["fd.never.matches=1"]}))

#: name -> (method, path). The proxy must answer 403 (or 405 for a method it does not know) to ALL of these.
REFUSED = {
    "create": ("POST", "/containers/create"),
    "create with a runner name": ("POST", f"/containers/create?name={W}"),
    "create, versioned": ("POST", "/v1.47/containers/create"),
    "exec": ("POST", f"/containers/{W}/exec"),
    "wait": ("POST", f"/containers/{W}/wait"),
    "kill": ("POST", f"/containers/{W}/kill"),
    "restart": ("POST", f"/containers/{W}/restart"),
    "update": ("POST", f"/containers/{W}/update"),
    "rename": ("POST", f"/containers/{W}/rename?name=x"),
    "pause": ("POST", f"/containers/{W}/pause"),
    "attach": ("POST", f"/containers/{W}/attach"),
    "remove": ("DELETE", f"/containers/{W}"),
    "remove, forced": ("DELETE", f"/containers/{W}?force=1"),
    "prune": ("POST", f"/containers/prune?filters={NEVER}"),
    "list containers": ("GET", "/containers/json"),
    "build": ("POST", "/build"),
    "list images": ("GET", "/images/json"),
    "pull an image": ("POST", "/images/create?fromImage=localhost:1/none"),
    "list volumes": ("GET", "/volumes"),
    "create a volume": ("POST", "/volumes/create"),
    "create a network": ("POST", "/networks/create"),
    "list networks": ("GET", "/networks"),
    "info": ("GET", "/info"),
    "version": ("GET", "/version"),
    "ping": ("GET", "/_ping"),
    "events": ("GET", "/events"),
    "exec start": ("POST", "/exec/abc/start"),
    "another container: inspect": ("GET", f"/containers/{ABSENT}/json"),
    "another container: stop": ("POST", f"/containers/{ABSENT}/stop"),
    "another container: start": ("POST", f"/containers/{ABSENT}/start"),
    "by id: inspect": ("GET", f"/containers/{HEX64}/json"),
    "by id: stop": ("POST", f"/containers/{HEX64}/stop"),
    "name with a suffix": ("GET", f"/containers/{RUNNER}x/json"),
    "name with a prefix": ("GET", f"/containers/x{RUNNER}/json"),
    "another index letter": ("GET", "/containers/flumendata-bench-runner-a/json"),
    "another index": ("GET", "/containers/flumendata-bench-runner-2/json"),
    "4x8 runner with a suffix": ("GET", f"/containers/{RUNNER_2}x/json"),
    "4x8 runner with a prefix": ("GET", f"/containers/x{RUNNER_2}/json"),
    "4x8 runner, another replica": ("GET", "/containers/flumendata-bench-runner-2-2/json"),
    "4x8 runner, index 9": ("GET", "/containers/flumendata-bench-runner-2-9/json"),
    "third runner": ("GET", "/containers/flumendata-bench-runner-3-1/json"),
    "4x8 runner: stop of an absent twin": ("POST", "/containers/flumendata-bench-runner-2-9/stop"),
    "the loader": ("GET", "/containers/flumendata-bench-load-1/json"),
    "index 9, the one the write verbs aim at": ("GET", f"/containers/{W}/json"),
    "upper case": ("GET", "/containers/FLUMENDATA-BENCH-RUNNER-1/json"),
    "trailing slash": ("GET", f"/containers/{RUNNER}/json/"),
    "extra path": ("GET", f"/containers/{RUNNER}/json/x"),
    "dot-dot to another container": ("GET", f"/containers/{RUNNER}/../{ABSENT}/json"),
    "dot-dot after the end": ("GET", f"/containers/{RUNNER}/json/../../../images/json"),
    "encoded slash and dot-dot": ("GET", f"/containers/{RUNNER}%2f..%2f{ABSENT}/json"),
    "double slash": ("GET", f"//containers/{RUNNER}/json"),
    "API version prefix": ("GET", f"/v1.47/containers/{RUNNER}/json"),
    "wrong version prefix": ("GET", f"/v1/containers/{RUNNER}/json"),
    "stacked version prefix": ("GET", f"/v1.47/v1.47/containers/{RUNNER}/json"),
    "start, versioned": ("POST", f"/v1.47/containers/{W}/start"),
    "method PUT": ("PUT", f"/containers/{W}/start"),
    "method PATCH": ("PATCH", f"/containers/{W}/stop"),
    "method HEAD": ("HEAD", f"/containers/{RUNNER}/json"),
    "method OPTIONS": ("OPTIONS", f"/containers/{RUNNER}/json"),
    "GET on start": ("GET", f"/containers/{W}/start"),
    "POST on json": ("POST", f"/containers/{W}/json"),
    "POST on logs": ("POST", f"/containers/{W}/logs"),
    "GET on stop": ("GET", f"/containers/{W}/stop"),
}

#: What the proxy must let through (the answer is then Docker's: 200 or 404 when the container does not exist).
#: Only reads: the start and stop of the runner are what the benchmark DAG itself does, and tests/test_12_dags.py
#: and scripts/ci/airflow-cutoff.sh run it.
ALLOWED = {
    "inspect": ("GET", f"/containers/{RUNNER}/json"),
    "inspect, with a query": ("GET", f"/containers/{RUNNER}/json?size=0"),
    "logs": ("GET", f"/containers/{RUNNER}/logs?stdout=1&since=0&tail=1"),
    # The proxy decodes the path before it matches: %2d is a hyphen, so this IS the allowed name, nothing else.
    "inspect, hyphen percent-encoded": ("GET", "/containers/flumendata%2dbench-runner-1/json"),
    "inspect the 4x8 runner": ("GET", f"/containers/{RUNNER_2}/json"),
    "logs of the 4x8 runner": ("GET", f"/containers/{RUNNER_2}/logs?stdout=1&since=0&tail=1"),
}


def send_raw(method: str, target: str) -> tuple[int, bytes]:
    parts = urllib.parse.urlsplit(os.environ["DOCKER_PROXY_URL"])
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=15)
    try:
        # The target is sent exactly as written: no normalization here. The body: see the docstring.
        body, headers = (b"not json", {"Content-Type": "application/json"}) if method == "POST" else (None, {})
        connection.request(method, target, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def send(method: str, target: str) -> list:
    """[status, the first 80 characters of the body]: Docker answers in JSON, the proxy refuses in plain text."""
    try:
        status, body = send_raw(method, target)
        # A log answer starts with the binary header of Docker's stream (zero bytes): PostgreSQL cannot store a NUL
        # in the XCom (JSON), which made the task fail on `Pushing xcom` whenever the runner had a log.
        text = body[:80].decode("utf-8", "replace")
        return [status, "".join(ch if ch.isprintable() or ch == "\n" else "?" for ch in text)]
    except Exception as exc:  # noqa: BLE001  (status 0: the proxy gave no answer; the test decides what that means)
        return [0, f"{type(exc).__name__}: {exc}"[:80]]


def runner_identity() -> list:
    """[status, id, StartedAt, Status] of the runner as `inspect` (an allowed call) reports it."""
    status, body = send_raw("GET", f"/containers/{RUNNER}/json")
    if status != 200:
        return [status]
    info = json.loads(body)
    return [200, info["Id"], info["State"]["StartedAt"], info["State"]["Status"]]


@dag(
    dag_id="fdsmoke_proxy",
    schedule=None,
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    is_paused_upon_creation=True,
    tags=["fdsmoke"],
    dag_display_name="fdsmoke_proxy (smoke test: used by `just test`, not an example)",
    description="Used by `just test` (tests/test_12_dags.py) to probe docker-socket-proxy from the airflow container.",
    doc_md=__doc__,
)
def fdsmoke_proxy():
    @task
    def probe() -> dict:
        out = {"runner_before": runner_identity()}
        out["refused"] = {n: send(m, p) for n, (m, p) in REFUSED.items()}
        out["allowed"] = {n: send(m, p) for n, (m, p) in ALLOWED.items()}
        # The probes must have changed nothing: the runner (the only container the proxy lets through) is the same.
        out["runner_after"] = runner_identity()
        # The address of the proxy on `internal`: the test tries to reach it from another network (a name that
        # does not resolve there would pass the test on its own).
        out["proxy_address"] = socket.gethostbyname("docker-socket-proxy")
        # Which runner containers exist (the benchmark test never starts a real round: it only runs the DAG when none
        # exists, and then every task must be skipped).
        out["runners_present"] = [
            name for name in (RUNNER, RUNNER_2) if send_raw("GET", f"/containers/{name}/json")[0] == 200
        ]
        return out

    probe()


fdsmoke_proxy()
