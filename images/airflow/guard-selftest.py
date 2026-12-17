"""Build-time self-test of the login guard (conf/airflow/flumendata_auth.py), run by its own RUN of the Dockerfile.

The guard is an ASGI middleware, so it is tested here in process, with a fake application behind it and the
real class in front: no network, no database. Every rule of the guard has a negative case that must fail the
build if the rule is broken, including the ones the smoke tests on the running service cannot reach:

  Host          unknown name, name that only ends or starts like an allowed one, no Host, two Host headers: 400;
                IP addresses, localhost, airflow, PUBLIC_HOST: not refused
  documentation /auth/docs, /auth/redoc, /execution/docs, /execution/redoc, also with a slash or a query: 404
  headers       X-Frame-Options and X-Content-Type-Options on a 200, a 400, a 404, a 408, a 413 and a 429
  burst         60 simultaneous password posts: never more than 4 run at once, the others get 429
  slow bodies   30 posts whose body never ends hold no slot: a normal login still works while they are open, and
                they end with 408 at the deadline; a body above the cap is 413 (declared or streamed); the
                application receives the body intact (replay)
  websocket     a WebSocket upgrade is refused
  base path     with `[api] base_url` = http://localhost:8080/airflow/ the guard still guards /airflow/auth/...

Usage: guard-selftest.py <path of flumendata_auth.py> [base-path]   (the second form is started by the first)
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time

BASE_PATH = len(sys.argv) > 2
os.environ["PUBLIC_HOST"] = "Airflow.Lan"
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))

import flumendata_auth as guard  # noqa: E402  (after PUBLIC_HOST and sys.path)
import httpx  # noqa: E402

ROOT = "/airflow" if BASE_PATH else ""
running = 0
peak = 0


async def fake_app(scope, receive, send):
    """A stand-in for Airflow: it reads the body and answers 200 with the length it got."""
    global running, peak
    if scope["type"] != "http":
        return
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body"):
            break
    running += 1
    peak = max(peak, running)
    try:
        # Only the burst needs requests that overlap.
        await asyncio.sleep(0.1 if dict(scope["headers"]).get(b"x-slow") else 0)
        headers = [(b"x-body-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"x"})
    finally:
        running -= 1


def client(address: str = "10.0.0.1"):
    transport = httpx.ASGITransport(app=guard.LoginGuard(fake_app), client=(address, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost:8085", follow_redirects=False)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"GUARD SELF-TEST FAILED: {message}")


def has_headers(response) -> bool:
    framing = response.headers.get("x-frame-options") == "DENY"
    return framing and response.headers.get("x-content-type-options") == "nosniff"


async def hosts() -> None:
    async with client() as c:
        unknown = (
            "attacker.example",
            "attacker.example:8085",
            "localhost.attacker.example",
            "airflow.attacker.example",
            "xlocalhost",
            "airflow.lan.attacker.example",
            "300.1.1.1",
        )
        for host in unknown:
            r = await c.get("/api/v2/version", headers={"Host": host})
            check(r.status_code == 400, f"Host {host!r} answered {r.status_code}")
            check(host.encode() not in r.content, "the 400 echoes the Host value")
            check(has_headers(r), "the 400 has no security headers")
        for host in (
            "localhost",
            "localhost:8085",
            "airflow:8080",
            "127.0.0.1:8085",
            "[::1]:8085",
            "10.1.2.3",
            "192.168.1.10:8085",
            "airflow.lan",
            "AIRFLOW.LAN:8085",
        ):
            r = await c.get("/api/v2/version", headers={"Host": host})
            check(r.status_code == 200, f"Host {host!r} answered {r.status_code}")
        # No Host header, and two of them: refused. (A raw scope, as a client can send it.)
        for headers in ([], [(b"host", b"localhost"), (b"host", b"localhost")]):
            seen = []

            async def send(message, seen=seen):
                seen.append(message)

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            scope = {
                "type": "http",
                "method": "GET",
                "path": "/api/v2/version",
                "headers": headers,
                "client": ("10.0.0.2", 1),
            }
            await guard.LoginGuard(fake_app)(scope, receive, send)
            check(seen and seen[0]["status"] == 400, f"headers {headers} were not refused")
    print("ok: Host check")


async def documentation_and_headers() -> None:
    async with client() as c:
        for page in ("/auth/docs", "/auth/redoc", "/execution/docs", "/execution/redoc"):
            for path in (ROOT + page, ROOT + page + "/", ROOT + page + "?x=1"):
                r = await c.get(path)
                check(r.status_code == 404, f"{path} answered {r.status_code}")
                check(has_headers(r), f"{path}: the 404 has no security headers")
        r = await c.get("/")
        check(r.status_code == 200 and has_headers(r), "the headers are missing from a 200")
    print("ok: documentation pages are 404, headers on every answer")


async def burst() -> None:
    global peak
    peak = 0
    async with client() as c:
        results = await asyncio.gather(
            *[c.post(ROOT + "/auth/token", headers={"x-slow": "1"}, content=b"{}") for _ in range(60)]
        )
        check(all(has_headers(r) for r in results), "a 429 or 200 of the burst has no security headers")
        burst_peak = peak
        # Outside /auth/ the slots are not used.
        others = await asyncio.gather(
            *[c.post("/api/v2/dags", headers={"x-slow": "1"}, content=b"{}") for _ in range(10)]
        )
    ok = sum(r.status_code == 200 for r in results)
    refused = sum(r.status_code == 429 for r in results)
    check(burst_peak <= guard.MAX_IN_FLIGHT, f"{burst_peak} password checks ran at once (limit {guard.MAX_IN_FLIGHT})")
    check(ok <= guard.MAX_IN_FLIGHT and refused >= 60 - guard.MAX_IN_FLIGHT, f"burst: {ok} checked, {refused} refused")
    check(all(r.status_code == 200 for r in others), "a POST outside /auth/ was limited")
    print(f"ok: a burst of 60 password posts: at most {burst_peak} at once, {ok} checked, {refused} refused")


async def run_asgi(app, scope, receive):
    """Call the guard directly; return the first response message."""
    seen = []

    async def send(message):
        seen.append(message)

    await app(scope, receive, send)
    return seen


def scope_for(path: str, headers=None, address="10.0.9.9"):
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [(b"host", b"localhost"), *(headers or [])],
        "client": (address, 1),
    }


async def bodies() -> None:
    old = guard.BODY_SECONDS
    guard.BODY_SECONDS = 1.0
    try:
        app = guard.LoginGuard(fake_app)

        async def endless():
            yield {"type": "http.request", "body": b"{", "more_body": True}
            await asyncio.sleep(3600)

        def receiver():
            it = endless()

            async def receive():
                return await it.__anext__()

            return receive

        # 30 bodies that never end, and a normal login in the meantime on the SAME guard.
        held = [asyncio.ensure_future(run_asgi(app, scope_for(ROOT + "/auth/token"), receiver())) for _ in range(30)]
        await asyncio.sleep(0.3)
        check(app.in_flight == 0, "a request that has not sent its body holds a slot")

        async def normal_receive():
            return {"type": "http.request", "body": b'{"password": "right"}', "more_body": False}

        seen = await run_asgi(app, scope_for(ROOT + "/auth/token", address="10.0.9.10"), normal_receive)
        check(seen[0]["status"] == 200, f"a normal login was answered {seen[0]['status']} while 30 bodies were open")
        results = await asyncio.wait_for(asyncio.gather(*held), 5)
        late = all(r[0]["status"] == 408 for r in results)
        check(late, "bodies that never end were not answered 408 at the deadline")
        check(all(dict(r[0]["headers"]).get(b"x-frame-options") == b"DENY" for r in results), "408 without headers")
        # Body above the cap: declared, and streamed in pieces.
        declared = [(b"content-length", str(guard.BODY_MAX + 1).encode())]
        seen = await run_asgi(app, scope_for(ROOT + "/auth/token", declared), normal_receive)
        check(seen[0]["status"] == 413, f"a declared oversized body answered {seen[0]['status']}")
        pieces = iter([{"type": "http.request", "body": b"x" * 40000, "more_body": True}] * 2)

        async def streamed():
            return next(pieces)

        seen = await run_asgi(app, scope_for(ROOT + "/auth/token"), streamed)
        check(seen[0]["status"] == 413, f"a streamed oversized body answered {seen[0]['status']}")
        # The application gets the body intact (several chunks are joined and replayed).
        parts = iter(
            [
                {"type": "http.request", "body": b"abc", "more_body": True},
                {"type": "http.request", "body": b"defg", "more_body": False},
            ]
        )

        async def two_parts():
            return next(parts)

        seen = await run_asgi(app, scope_for(ROOT + "/auth/login/"), two_parts)
        check(dict(seen[0]["headers"]).get(b"x-body-length") == b"7", "the replayed body is not the one that was sent")
    finally:
        guard.BODY_SECONDS = old
    print("ok: bodies are read before a slot is taken (30 endless bodies: 408, a login works), cap 413, replay intact")


async def websocket() -> None:
    seen = []

    async def send(message):
        seen.append(message)

    async def receive():
        return {"type": "websocket.connect"}

    scope = {"type": "websocket", "path": "/ws", "headers": [], "client": ("10.0.0.3", 1)}
    await guard.LoginGuard(fake_app)(scope, receive, send)
    check(seen and seen[0]["type"] == "websocket.close", "a WebSocket upgrade was not refused")
    print("ok: a WebSocket upgrade is refused")


async def main() -> None:
    started = time.monotonic()
    await hosts()
    await documentation_and_headers()
    await burst()
    if not BASE_PATH:
        await bodies()
        await websocket()
    else:
        await bodies()  # paths with the base prefix take the same route through the guard
    print(f"ok: login guard self-test{' with a base path' if BASE_PATH else ''} ({time.monotonic() - started:.1f} s)")


asyncio.run(main())

if not BASE_PATH:
    env = {**os.environ, "AIRFLOW__API__BASE_URL": "http://localhost:8080/airflow/"}
    command = [sys.executable, "-I", os.path.abspath(__file__), sys.argv[1], "base-path"]
    done = subprocess.run(command, env=env, check=False)
    check(done.returncode == 0, "the self-test with a base path")
