"""FlumenData login guard for the Airflow api-server (task 3.1).

Mounted read-only at /opt/airflow/config/flumendata_auth.py (Airflow puts that directory on sys.path) and
named in `[core] auth_manager` of conf/airflow/airflow.cfg. It is the FAB auth manager of the
`apache-airflow-providers-fab` package with ONE addition: an ASGI middleware that Airflow adds in front of
everything the api-server serves (the UI, the public API, the task Execution API and the FAB application
mounted under /auth). The service does not start without this file: if the module is missing, Airflow cannot
import the auth manager and exits, and so do `airflow db migrate` and the other CLI commands.

Why it exists (docs/reference/compatibility.md, H10). providers-fab 3.12 limits the password routes itself
(five per 40 s: `/auth/token` and `/auth/token/cli` share one counter, `/auth/api/v1/security/login` and the
form `/auth/login/` have their own). The form counts every POST. The API routes count failures, when the answer
is sent, so simultaneous requests all pass the check together, and every password check costs about 32 MiB and 80 ms of
scrypt: a burst of 60 would run dozens of checks at once and could exhaust the container's memory limit and
hand out far more guesses than five. And Airflow checks no Host header, so a web page could use DNS rebinding
to reach http://localhost:8085 under its own name; its API documentation pages load scripts from public CDNs.

The rules, with the same Host wording as the Superset guard in conf/superset/superset_config.py:

1. Host. Only an IP address, `localhost`, `airflow` (the Compose name) and PUBLIC_HOST (the .env name of this
   server) are accepted; anything else, and a request with no or several Host headers, gets 400. IP addresses
   cannot be rebound, so http://<server-ip>:8085 works. No /health exemption is needed (the health check calls
   http://127.0.0.1:8080, an IP address).
2. Password checks at most MAX_IN_FLIGHT (4) at a time in the whole service. Every POST under /auth/ is a
   password check or a form post. Its body is read first, completely, with a size cap (BODY_MAX, 64 KiB: 413)
   and a deadline (BODY_SECONDS, 10 s: 408), and only then does the request take one of the four slots; the
   application gets the body replayed. So a request whose body never ends holds no slot (without this, four
   such requests would lock everybody out), and the burst limit cannot be slipped past by slow requests. More
   than four at once get 429.
3. The API documentation pages `/auth/docs`, `/auth/redoc`, `/execution/docs` and `/execution/redoc` answer
   404: they load scripts from public CDNs, with no integrity hash, into the origin that holds the admin's
   cookie.
4. `X-Frame-Options: DENY` and `X-Content-Type-Options: nosniff` on every answer, the guard's own included.
5. A WebSocket upgrade is refused (Airflow's api-server serves none).

There is no failure counter of its own: FAB's per-route limit is the counter, and rule 2 closes the gap that
FAB leaves for simultaneous requests (tested on the running service, tests/test_11_airflow.py).

The prefixes come from Airflow's own constants (AUTH_MANAGER_FASTAPI_APP_PREFIX, API_ROOT_PATH of
airflow.api_fastapi.app), so a `[api] base_url` with a path (/airflow/) does not switch the guard off; the
unprefixed paths are guarded too.

State is in the memory of the one api-server worker (`[api] workers = 1`).
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re

from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

MAX_IN_FLIGHT = 4
BODY_MAX = 64 * 1024
BODY_SECONDS = 10.0

ALLOWED_HOSTS = {"localhost", "airflow"}
if os.environ.get("PUBLIC_HOST", "").strip():
    ALLOWED_HOSTS.add(os.environ["PUBLIC_HOST"].strip().lower())

_SECURITY_HEADERS = ((b"x-frame-options", b"DENY"), (b"x-content-type-options", b"nosniff"))


def host_allowed(host_header: str) -> bool:
    """True for an IP address, localhost, airflow and PUBLIC_HOST (with or without a port)."""
    host = host_header.strip().lower()
    if host.startswith("["):  # [::1]:8080
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:  # name:port or a.b.c.d:port
        host = host.split(":", 1)[0]
    if host in ALLOWED_HOSTS:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def normalise(path: str) -> str:
    """The path without repeated or trailing slashes."""
    return re.sub(r"/+", "/", path).rstrip("/") or "/"


def prefixes() -> tuple[set[str], set[str]]:
    """(auth prefixes, execution prefixes): Airflow's own, with the root path of `[api] base_url`, and without."""
    from airflow.api_fastapi.app import API_ROOT_PATH, AUTH_MANAGER_FASTAPI_APP_PREFIX

    auth = {normalise(AUTH_MANAGER_FASTAPI_APP_PREFIX), "/auth"}
    execution = {normalise(f"{API_ROOT_PATH}execution"), "/execution"}
    return auth, execution


class LoginGuard:
    """ASGI middleware: Host check, documentation pages off, body first then 4 password checks at once, headers."""

    def __init__(self, app):
        self.app = app
        self.in_flight = 0
        self.auth, self.execution = prefixes()
        self.docs = {f"{p}/{page}" for p in self.auth | self.execution for page in ("docs", "redoc")}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            return await receive_and_close(receive, send)
        if scope["type"] != "http":  # lifespan: nothing to guard
            return await self.app(scope, receive, send)
        hosts = [value.decode("latin1") for name, value in scope["headers"] if name == b"host"]
        if len(hosts) != 1 or not host_allowed(hosts[0]):
            # What to do, without echoing the Host value back.
            return await self.refuse(
                send,
                400,
                b"Bad Request: unknown Host header. Set PUBLIC_HOST in .env to the name you use to reach "
                b"Airflow and run `just up orchestration`, or open Airflow by its IP address.\n",
            )
        path = normalise(scope["path"])
        if path in self.docs:
            return await self.refuse(send, 404, b"Not Found\n")
        if scope["method"] == "POST" and any((path + "/").startswith(p + "/") for p in self.auth):
            return await self.password_request(scope, receive, send)
        return await self.app(scope, receive, self.with_headers(send))

    async def password_request(self, scope, receive, send):
        declared = next((v for k, v in scope["headers"] if k == b"content-length"), b"0")
        if declared.isdigit() and int(declared) > BODY_MAX:
            return await self.refuse(send, 413, b"Request body too large\n")
        chunks, size = [], 0
        try:
            async with asyncio.timeout(BODY_SECONDS):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunks.append(message.get("body", b""))
                    size += len(chunks[-1])
                    if size > BODY_MAX:
                        return await self.refuse(send, 413, b"Request body too large\n")
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            return await self.refuse(send, 408, b"Request Timeout: the request body did not arrive\n")
        body, replayed = b"".join(chunks), False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()  # the disconnect, when the client goes

        if self.in_flight >= MAX_IN_FLIGHT:
            return await self.refuse(send, 429, b"Too Many Requests: too many password checks at once, try again\n")
        self.in_flight += 1
        try:
            await self.app(scope, replay, self.with_headers(send))
        finally:
            self.in_flight -= 1

    def with_headers(self, send):
        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", [])}
                extra = [(n, v) for n, v in _SECURITY_HEADERS if n not in present]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        return send_with_headers

    async def refuse(self, send, status: int, body: bytes):
        await self.with_headers(send)(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


async def receive_and_close(receive, send):
    """Refuse a WebSocket upgrade (the api-server serves none)."""
    await receive()
    await send({"type": "websocket.close", "code": 1008})


class GuardedFabAuthManager(FabAuthManager):
    """The FAB auth manager, plus the LoginGuard in front of the whole api-server."""

    def get_fastapi_middlewares(self):
        return [*super().get_fastapi_middlewares(), (LoginGuard, {})]
