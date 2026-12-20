"""The four calls the benchmark DAG makes to the Docker Engine API, through docker-socket-proxy.

Airflow has no Docker client and no Docker socket. docker-socket-proxy (compose/orchestration.yaml) is the only
way to the API, and it answers only these, on the two containers `flumendata-bench-runner-1` (scenario 4x4) and
`flumendata-bench-runner-2-1` (scenario 4x8):

    GET  /containers/<name>/json                 inspect
    GET  /containers/<name>/logs                 the log
    POST /containers/<name>/start                start
    POST /containers/<name>/stop                 stop

Anything else (create, exec, build, images, volumes, networks, `wait`, another name, an id) is refused with 403
by the proxy. The paths carry NO API version (`/v1.47/...`): the engine then uses its own newest version, so the
calls work on any engine, and the proxy's allowlist does not depend on one. Standard library only.
"""

from __future__ import annotations

import datetime
import http.client
import json
import os
import re
import urllib.parse

#: Compose names the container of the service `bench-runner` (scenario 4x4) of the project `flumendata` like this.
RUNNER = "flumendata-bench-runner-1"
#: ... and the service `bench-runner-2` (scenario 4x8) like this. The proxy allows exactly these two names.
RUNNER_2 = "flumendata-bench-runner-2-1"
PROXY_URL = os.environ.get("DOCKER_PROXY_URL", "http://docker-socket-proxy:2375")
TIMEOUT = 15.0


class DockerApiError(RuntimeError):
    def __init__(self, status: int, what: str, body: bytes = b""):
        super().__init__(f"{what}: HTTP {status} {body[:200].decode('utf-8', 'replace')}")
        self.status = status


def request(
    method: str, path: str, query: dict[str, str | int] | None = None, base: str | None = None
) -> tuple[int, bytes]:
    """One HTTP call to the proxy; returns (status, body). Only a transport problem raises."""
    parts = urllib.parse.urlsplit(base or PROXY_URL)
    target = path + ("?" + urllib.parse.urlencode(query) if query else "")
    connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=TIMEOUT)
    try:
        connection.request(method, target)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def inspect(name: str = RUNNER) -> dict | None:
    """The container's description, or None when it does not exist."""
    status, body = request("GET", f"/containers/{name}/json")
    if status == 404:
        return None
    if status != 200:
        raise DockerApiError(status, f"inspect {name}", body)
    return json.loads(body)


def start(name: str = RUNNER) -> None:
    status, body = request("POST", f"/containers/{name}/start")
    if status not in (204, 304):  # 304: already running
        raise DockerApiError(status, f"start {name}", body)


def stop(name: str = RUNNER, seconds: int = 10) -> None:
    status, body = request("POST", f"/containers/{name}/stop", {"t": seconds})
    if status not in (204, 304, 404):  # 304: already stopped
        raise DockerApiError(status, f"stop {name}", body)


_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z?")


def parse_time(text: str) -> datetime.datetime:
    """A Docker timestamp (RFC 3339 with nanoseconds, `0001-01-01T00:00:00Z` for 'never') as an aware datetime;
    the nanoseconds are cut to microseconds."""
    m = _TIME.match(text)
    if not m:
        raise ValueError(f"not a Docker timestamp: {text!r}")
    micro = ((m.group(3) or "") + "000000")[:6]
    return datetime.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}.{micro}+00:00")


def demux(data: bytes) -> list[tuple[int, bytes]]:
    """Split Docker's log stream (a container without a TTY): frames of an 8-byte header (stream 1 = stdout, 2 =
    stderr, 3 bytes of zeros, a big-endian length) and the payload."""
    frames, pos = [], 0
    while pos + 8 <= len(data):
        stream, size = data[pos], int.from_bytes(data[pos + 4 : pos + 8], "big")
        if stream not in (0, 1, 2) or data[pos + 1 : pos + 4] != b"\0\0\0":
            return [(1, data[pos:])]  # not framed (a TTY): the rest is plain text
        frames.append((stream, data[pos + 8 : pos + 8 + size]))
        pos += 8 + size
    return frames


def log_lines(name: str, started_at: str, tail: int = 2000) -> list[str]:
    """The last `tail` log lines of the container written SINCE `started_at` (its State.StartedAt): a container
    that was started again keeps the log of its earlier runs, and those lines are not wanted."""
    since = f"{parse_time(started_at).timestamp():.6f}"
    status, body = request(
        "GET", f"/containers/{name}/logs", {"stdout": 1, "stderr": 1, "since": since, "tail": tail}
    )
    if status != 200:
        raise DockerApiError(status, f"logs {name}", body)
    return [line for _stream, payload in demux(body) for line in payload.decode("utf-8", "replace").splitlines()]
