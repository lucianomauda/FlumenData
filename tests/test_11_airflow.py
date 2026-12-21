"""Airflow (profile `orchestration`): login, the DAG processor, and one DAG run that reaches Spark Connect.

Skipped as a whole when `airflow` is not among the running services (`just test` passes them in
RUNNING_SERVICES, so the core alone stays green). When it IS listed there, the module runs and an
unreachable Airflow FAILS: a silent skip would hide a broken service. Without the variable (a plain
pytest run) nothing optional is expected, and the module skips.

The server is reached from the client network, like any other client: AIRFLOW_URL, default
http://airflow:8080. The admin logs in with AIRFLOW_ADMIN_PASSWORD, the value of `.env` (kept in step by
`just airflow-password`; a password changed only in the UI fails the login tests). Only the standard
library is used for HTTP, so the tests image needs nothing new.

* No login, no access: anonymous API calls are refused; a wrong password does not log in (API token and
  browser form); the admin gets a token and can use the API, and logs in through the browser's form (right
  password: a redirect, HttpOnly cookies, a session the API accepts).
* The login form is rate limited (FAB's Flask-Limiter, conf/airflow/webserver_config.py): after a few wrong
  passwords from one address it answers 429.
* The login guard (conf/airflow/flumendata_auth.py, condition H10 of the compatibility page): an unknown Host
  is 400, the API documentation pages are 404, every answer has X-Frame-Options and X-Content-Type-Options, and
  at most four password checks run at once. providers-fab 3.12 limits each password route to five failures per
  40 s: EACH of the four routes is checked to answer 429 after that limit (so that a regression of the provider
  is seen), and a burst of 60 simultaneous wrong passwords is checked to get at most about ten guesses through.
  (The rules that need a second address, a body that never ends and a base path are proved
  at build time by images/airflow/guard-selftest.py, and on the running service by the task 3.1 report.) The
  tests that lock the address come last and wait by the clock for FAB's 40 s window, as test_10 does: a second
  `just test` right after the first passes.
* A token and a browser cookie issued before a password change are refused after it (CVE-2026-140280), and a
  cookie is refused after the logout (CVE-2026-146866). The tests use a temporary user that they create and
  delete through the FAB API; the admin's password is never changed.
* The service is healthy as a whole: the metadata database, scheduler, DAG processor and triggerer.
* The DAGs parse without import errors, and Airflow's own example DAGs are absent.
* One DAG run (tests/airflow-dags/fdsmoke_connect.py, paused, tagged `fdsmoke`, writes nothing) succeeds:
  the task runs as a LocalExecutor child process and reaches Spark Connect.
* The task log does not contain the admin password. (The container log is checked by
  scripts/ci/check-airflow-log.sh, run by `just test` after pytest: a test container cannot read it.)

Wrong passwords are random text and pytest runs with `--tb=short` (tests/pytest.ini): a failure never prints
the admin password, which a long traceback would show as a function argument.
"""

from __future__ import annotations

import datetime
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pytest

BASE = os.environ.get("AIRFLOW_URL", "http://airflow:8080").rstrip("/")
ADMIN_USER = os.environ.get("AIRFLOW_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("AIRFLOW_ADMIN_PASSWORD", "")
SMOKE_DAG = "fdsmoke_connect"
SMOKE_TASK = "spark_connect"
COMPONENTS = ("metadatabase", "scheduler", "dag_processor", "triggerer")
_MODULE_START = time.time()

_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    "airflow" not in _running, reason="airflow is not among the running services (profile `orchestration` is off)"
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def raw(method: str, path: str, data: bytes | None = None, headers: dict | None = None):
    """One request; returns (status, text, response headers). Redirects are not followed."""
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
    try:
        with _opener.open(req, timeout=60) as resp:
            status, body, out_headers = resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        status, body, out_headers = err.code, err.read(), err.headers
    return status, body.decode("utf-8", "replace"), out_headers


def call(method: str, path: str, body: dict | None = None, token: str | None = None):
    """A JSON API call; returns (status, parsed JSON or the text)."""
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    status, text, _ = raw(method, path, data, headers)
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


LOCK_WINDOW = 40  # seconds: providers-fab AUTH_RATE_LIMIT "5 per 40 second" (conf/airflow/webserver_config.py)
_last_failure = float("-inf")  # when this module last sent a wrong password (FAB counts those)


def _failed() -> None:
    global _last_failure
    _last_failure = time.monotonic()


def wait_for_a_clean_window() -> None:
    """Wait by the clock: FAB forgets a failure LOCK_WINDOW seconds after it, so no lock outlives the last failure
    by more than that. A refusal (429) is not a failure and does not extend it."""
    time.sleep(max(0.0, _last_failure + LOCK_WINDOW + 2 - time.monotonic()))


def login(user: str, password: str, path: str = "/auth/token"):
    status, body = call("POST", path, {"username": user, "password": password})
    if status == 401:
        _failed()
    return status, body


def login_when_free(user: str, password: str):
    """A right-password login that waits for a lock left by an earlier run (a second `just test` right after the
    first) to lift: up to the window plus a margin. Only 429 is waited out."""
    deadline = time.time() + LOCK_WINDOW + 20
    while True:
        status, body = login(user, password)
        if status != 429 or time.time() > deadline:
            return status, body
        time.sleep(3)


def wrong_password() -> str:
    """A password nobody has: random text, so that a failure message never shows a real secret."""
    return "wrong-" + uuid.uuid4().hex


@pytest.fixture(scope="module", autouse=True)
def _airflow_ready():
    """The port answers before the application is up: wait for the health endpoint to say all is healthy."""
    deadline = time.time() + 180
    while True:
        try:
            status, body = call("GET", "/api/v2/monitor/health")
            assert status == 200, status
            bad = [k for k in COMPONENTS if body[k]["status"] != "healthy"]
            assert not bad, bad
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(3)


@pytest.fixture(scope="module")
def token() -> str:
    assert ADMIN_PASSWORD, "AIRFLOW_ADMIN_PASSWORD is not set in the tests container"
    status, body = login_when_free(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (200, 201), f"admin login failed ({status}): the password of .env must be the one Airflow has"
    return body["access_token"]


# ---- authentication -----------------------------------------------------------------------------


def test_health_reports_every_component_healthy():
    status, body = call("GET", "/api/v2/monitor/health")
    assert status == 200
    for component in COMPONENTS:
        assert body[component]["status"] == "healthy", (component, body[component])


def test_anonymous_requests_are_refused():
    for method, path, payload in (
        ("GET", "/api/v2/dags", None),
        ("GET", "/api/v2/importErrors", None),
        ("GET", "/api/v2/connections", None),
        ("GET", "/api/v2/variables", None),
        ("POST", f"/api/v2/dags/{SMOKE_DAG}/dagRuns", {"logical_date": None}),
        ("PATCH", f"/api/v2/dags/{SMOKE_DAG}", {"is_paused": False}),
    ):
        status, _ = call(method, path, payload)
        assert status in (401, 403), f"{method} {path} answered {status} without a login"
    # A made-up token is refused too.
    status, _ = call("GET", "/api/v2/dags", token="not-a-token")
    assert status in (401, 403), status


def test_wrong_password_is_refused():
    # Random wrong passwords: a failing assertion must never print the real one.
    status, body = login(ADMIN_USER, wrong_password())
    assert status in (400, 401, 403) and "access_token" not in str(body), status
    status, body = login("nobody", wrong_password())
    assert status in (400, 401, 403) and "access_token" not in str(body), status
    status, body = login(ADMIN_USER, "")
    assert status in (400, 401, 403) and "access_token" not in str(body), status


def test_admin_logs_in(token):
    status, body = call("GET", "/api/v2/dags?limit=1", token=token)
    assert status == 200, (status, str(body)[:200])
    assert "total_entries" in body


def test_the_api_docs_and_the_configuration_are_not_served(token):
    # [api] enable_swagger_ui = False (the page would load its script from a CDN): /docs falls through to
    # the UI's single-page shell, which names no Swagger and no third-party host; expose_config = False.
    status, page, _ = raw("GET", "/docs")
    assert status in (200, 401, 403, 404), f"/docs answered {status}"
    assert "swagger" not in page.lower() and "http" not in page.lower(), "/docs serves a documentation page"
    # The other three documentation pages are 404 from the login guard (they load unpinned scripts from CDNs).
    status, body = call("GET", "/api/v2/config", token=token)
    assert status in (403, 404), f"the configuration endpoint answered {status} to the admin"


# ---- the DAGs ---------------------------------------------------------------------------------------


def _wait_until_parsed(token: str) -> None:
    """"No import errors" and "no example DAGs" mean nothing until the DAG processor has parsed the folders AFTER
    this test run began: right after a (re)start it has parsed nothing yet, and the rows of an earlier run
    (the smoke DAG itself) are still in the metadata database. The processor re-parses every file about every
    30 s, so the smoke DAG (the last bundle of conf/airflow/airflow.cfg, parsed by the one parsing process after
    the folder of the user's DAGs) gets a `last_parsed_time` newer than this module's start; waiting for that
    costs up to about 35 s, once."""

    def parsed_since_start():
        status, body = call("GET", f"/api/v2/dags/{SMOKE_DAG}", token=token)
        stamp = body.get("last_parsed_time") if status == 200 and isinstance(body, dict) else None
        return bool(stamp) and datetime.datetime.fromisoformat(stamp).timestamp() > _MODULE_START

    _wait_for(parsed_since_start, f"the DAG processor to parse {SMOKE_DAG} again", 150, step=3)


def test_no_import_errors(token):
    _wait_until_parsed(token)
    status, body = call("GET", "/api/v2/importErrors?limit=100", token=token)
    assert status == 200, (status, str(body)[:200])
    assert body["total_entries"] == 0, [e.get("filename") for e in body.get("import_errors", [])]


def test_airflows_example_dags_are_absent(token):
    _wait_until_parsed(token)
    status, body = call("GET", "/api/v2/dags?limit=100", token=token)
    assert status == 200
    # The DAGs of this stack are named example_* too (dags/, tag `example`, task 3.2): what must be absent is the
    # code of Airflow's own example DAGs (airflow/example_dags/..., plus the tutorial ones).
    foreign = [
        (d["dag_id"], d["fileloc"])
        for d in body["dags"]
        if not d["fileloc"].startswith(("/opt/airflow/dags/", "/opt/airflow/dags-smoke/"))
    ]
    assert not foreign, foreign
    assert not [d["dag_id"] for d in body["dags"] if d["dag_id"].startswith("tutorial")]


def _wait_for(predicate, what: str, seconds: float, step: float = 2.0):
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"timed out after {seconds:.0f} s waiting for {what} (last: {last!r})")


def test_a_dag_run_succeeds_and_reaches_spark_connect(token, spark):
    # The smoke DAG is parsed by the DAG processor within its refresh interval (30 s).
    _wait_for(lambda: call("GET", f"/api/v2/dags/{SMOKE_DAG}", token=token)[0] == 200, f"DAG {SMOKE_DAG}", 180)
    status, body = call("PATCH", f"/api/v2/dags/{SMOKE_DAG}", {"is_paused": False}, token)
    assert status == 200, (status, str(body)[:200])
    run_id = f"fdsmoke_{uuid.uuid4().hex[:8]}"
    try:
        trigger = {"dag_run_id": run_id, "logical_date": None}
        status, run = call("POST", f"/api/v2/dags/{SMOKE_DAG}/dagRuns", trigger, token)
        assert status == 200, (status, str(run)[:300])

        def finished():
            _, state = call("GET", f"/api/v2/dags/{SMOKE_DAG}/dagRuns/{run_id}", token=token)
            return state["state"] if state.get("state") in ("success", "failed") else None

        assert _wait_for(finished, "the DAG run to finish", 240, step=3) == "success"
        instance = f"/api/v2/dags/{SMOKE_DAG}/dagRuns/{run_id}/taskInstances/{SMOKE_TASK}"
        status, xcom = call("GET", f"{instance}/xcomEntries/return_value", token=token)
        assert status == 200, (status, str(xcom)[:200])
        value = xcom["value"]
        if isinstance(value, str):
            value = json.loads(value.replace("'", '"'))
        assert value["spark_version"] == spark.version, value
        assert value["client_version"] == spark.version, f"the image's pyspark-client is not the server's: {value}"
        assert value["sum_1_to_10"] == 55 and value["pandas_rows"] == 3, value
        # The task log is readable and does not hold the admin password.
        status, log = call("GET", f"{instance}/logs/1", token=token)
        assert status == 200, status
        assert ADMIN_PASSWORD not in json.dumps(log), "the admin password is in the task log"
    finally:
        # Leave the DAG paused, and the run removed, whatever happened.
        call("PATCH", f"/api/v2/dags/{SMOKE_DAG}", {"is_paused": True}, token)
        call("DELETE", f"/api/v2/dags/{SMOKE_DAG}/dagRuns/{run_id}", token=token)


# ---- the browser's login form (last: the rate limit locks this client's address out of the form for a while) --


class _Browser:
    """One browser: a cookie jar, redirects not followed (the login form carries a CSRF token tied to the
    session cookie)."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect)

    def send(self, method: str, path: str, data: bytes | None = None):
        request = urllib.request.Request(BASE + path, data=data, method=method)
        try:
            with self._opener.open(request, timeout=60) as response:
                return response.status, response.read().decode("utf-8", "replace"), response.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace"), err.headers

    def csrf_token(self) -> str:
        status, page, _ = self.send("GET", "/auth/login/")
        assert status == 200, status
        tag = re.search(r'<input[^>]*name="csrf_token"[^>]*>', page)
        assert tag, "the login form has no csrf_token field"
        return re.search(r'value="([^"]+)"', tag.group(0)).group(1)

    def post_login(self, csrf: str, password: str, user: str = ADMIN_USER):
        form = urllib.parse.urlencode({"csrf_token": csrf, "username": user, "password": password})
        status, text, headers = self.send("POST", "/auth/login/", form.encode())
        if status in (302, 303) and "next=" in headers.get("Location", ""):
            _failed()  # back to the login page: a wrong password
        return status, text, headers


# ---- the login guard: what it answers without locking anything -------------------------------------------


def _headers_ok(headers) -> None:
    assert headers.get("X-Frame-Options") == "DENY", dict(headers)
    assert headers.get("X-Content-Type-Options") == "nosniff", dict(headers)


def test_every_answer_carries_the_two_security_headers(token):
    for path in ("/", "/auth/login/", "/api/v2/monitor/health", "/api/v2/dags?limit=1", "/auth/docs", "/nothing-here"):
        status, _, headers = raw("GET", path, headers={"Authorization": f"Bearer {token}"})
        _headers_ok(headers)
    status, _, headers = raw("GET", "/api/v2/dags", headers={})  # a 401
    assert status == 401
    _headers_ok(headers)


def test_an_unknown_host_is_refused_and_the_known_ones_are_not():
    # DNS rebinding: a web page can make a browser send requests to http://localhost:8085 under its own name.
    for host in ("attacker.example", "attacker.example:8085", "localhost.attacker.example", "airflow.attacker.example"):
        status, text, headers = raw("GET", "/api/v2/monitor/health", headers={"Host": host})
        assert status == 400, f"Host {host} answered {status}"
        assert host not in text, "the answer must not echo the Host value"
        _headers_ok(headers)
    for host in ("localhost:8085", "airflow:8080", "127.0.0.1:8085", "[::1]:8085", "10.1.2.3", "192.168.1.10:8085"):
        status, _, _ = raw("GET", "/api/v2/monitor/health", headers={"Host": host})
        assert status == 200, f"Host {host} answered {status}"
    # The login routes check the Host first: a refused name never reaches the password check.
    status, _, _ = raw(
        "POST", "/auth/token", json.dumps({"username": ADMIN_USER, "password": wrong_password()}).encode(),
        {"Host": "attacker.example", "Content-Type": "application/json"},
    )
    assert status == 400, status


def test_the_api_documentation_pages_are_not_served():
    # They load scripts from public CDNs, with no integrity hash, into the origin that holds the admin cookie.
    for path in ("/auth/docs", "/auth/redoc", "/execution/docs", "/execution/redoc", "/auth/docs/", "//auth/docs"):
        status, text, _ = raw("GET", path)
        assert status == 404, f"{path} answered {status}"
        assert "cdn" not in text.lower() and "script" not in text.lower(), path


def test_correct_logins_are_not_counted(token):
    # 15 right passwords on each API route, more than the 10 failures that lock an address: none is refused.
    for path in ("/auth/token", "/auth/token/cli"):
        for _ in range(15):
            status, body = login(ADMIN_USER, ADMIN_PASSWORD, path)
            assert status in (200, 201) and "access_token" in body, f"{path}: a right password answered {status}"
    for _ in range(15):
        credentials = {"username": ADMIN_USER, "password": ADMIN_PASSWORD, "provider": "db"}
        status, body = call("POST", "/auth/api/v1/security/login", credentials)
        assert status == 200 and "access_token" in body, f"FAB's login API answered {status} to a right password"


# ---- a password change and a logout end the old tokens and cookies ------------------------------------------


def _temporary_user(admin_token: str):
    """A user made for one test (role Viewer) and removed by it: the admin's own password is never touched."""
    name = "fdsmoke_" + uuid.uuid4().hex[:8]
    password = "Tmp" + uuid.uuid4().hex
    status, body = call(
        "POST",
        "/auth/fab/v1/users",
        {
            "username": name,
            "first_name": "Smoke",
            "last_name": "Test",
            "email": f"{name}@example.invalid",
            "roles": [{"name": "Viewer"}],
            "password": password,
        },
        admin_token,
    )
    assert status == 200, f"the temporary user could not be created ({status}): {str(body)[:200]}"
    return name, password


def _drop_user(admin_token: str, name: str) -> None:
    call("DELETE", f"/auth/fab/v1/users/{name}", token=admin_token)


def _api_with_cookies(cookie_header: str) -> int:
    status, _, _ = raw("GET", "/api/v2/dags?limit=1", headers={"Cookie": cookie_header, "Accept": "application/json"})
    return status


def _cookie_header(jar) -> str:
    return "; ".join(f"{c.name}={c.value}" for c in jar)


def test_a_token_and_a_cookie_from_before_a_password_change_are_refused(token):
    name, password = _temporary_user(token)
    try:
        status, body = login(name, password)
        assert status in (200, 201), status
        old_token = body["access_token"]
        browser = _Browser()
        status, _, _ = browser.post_login(browser.csrf_token(), password, name)
        assert status in (302, 303)
        old_cookies = _cookie_header(browser.jar)
        assert call("GET", "/api/v2/dags?limit=1", token=old_token)[0] == 200, "the new token does not work"
        assert _api_with_cookies(old_cookies) == 200, "the new browser session does not work"
        # The admin sets a new password for the temporary user through the FAB API (the same security manager
        # call as `just airflow-password` -> set-password.py makes; that script is run against a temporary
        # user in the task 3.1 session).
        new_password = "Tmp" + uuid.uuid4().hex
        status, body = call("PATCH", f"/auth/fab/v1/users/{name}", {"password": new_password}, token)
        assert status == 200, f"the password change answered {status}: {str(body)[:200]}"
        assert call("GET", "/api/v2/dags?limit=1", token=old_token)[0] in (401, 403), "the old token still works"
        assert _api_with_cookies(old_cookies) in (401, 403), "the old browser cookies still work"
        status, body = login(name, new_password)
        assert status in (200, 201), "the new password does not log in"
        assert call("GET", "/api/v2/dags?limit=1", token=body["access_token"])[0] == 200
    finally:
        _drop_user(token, name)


def test_a_cookie_is_refused_after_the_logout(token):
    name, password = _temporary_user(token)
    try:
        browser = _Browser()
        status, _, _ = browser.post_login(browser.csrf_token(), password, name)
        assert status in (302, 303)
        cookies_before = _cookie_header(browser.jar)
        assert _api_with_cookies(cookies_before) == 200
        # The route the UI's menu uses is /api/v2/auth/logout: it revokes the token cookie and redirects to
        # /auth/logout, which redirects to /auth/logout/, which ends the server-side session. Follow the chain
        # like a browser. (/auth/logout alone only asks the browser to drop the cookie: it revokes nothing.)
        path = "/api/v2/auth/logout"
        for _ in range(4):
            status, _, headers = browser.send("GET", path)
            if status not in (301, 302, 303, 307, 308):
                break
            path = urllib.parse.urlsplit(headers["Location"]).path
        assert status in (200, 302, 303), status
        assert _api_with_cookies(cookies_before) in (401, 403), "the cookies from before the logout still work"
        # The session cookie alone, copied before the logout, is refused as well (the server-side session is gone).
        session_only = "; ".join(c for c in cookies_before.split("; ") if c.startswith("session="))
        assert _api_with_cookies(session_only) in (401, 403)
    finally:
        _drop_user(token, name)


def test_the_admin_logs_in_through_the_login_form():
    """What a user does in the browser: open the login page, post the form with the right password, and land
    on a page that the API accepts. Cookies the server sets are HttpOnly."""
    assert ADMIN_PASSWORD, "AIRFLOW_ADMIN_PASSWORD is not set in the tests container"
    browser = _Browser()
    csrf = browser.csrf_token()
    # The form refuses an address for 40 s after the rate-limit test below (a second `just test` right after the
    # first one): wait for the lock to lift instead of failing on its 429.
    deadline = time.time() + 60
    while True:
        status, _, headers = browser.post_login(csrf, ADMIN_PASSWORD)
        if status != 429 or time.time() > deadline:
            break
        time.sleep(3)
    assert status in (302, 303), f"the form login with the right password answered {status}"
    location = headers.get("Location", "")
    assert "login" not in location.split("?")[0].lower(), f"the right password led back to {location!r}"
    cookies = headers.get_all("Set-Cookie") or []
    for name in ("_token", "session"):
        mine = [c for c in cookies if c.startswith(name + "=")]
        assert mine, f"the login did not set the {name} cookie"
        assert "httponly" in mine[0].lower(), f"the {name} cookie is readable by scripts"
    status, text, _ = browser.send("GET", "/api/v2/dags?limit=1")
    assert status == 200 and "total_entries" in text, f"the browser's session was refused by the API ({status})"


def test_the_login_form_is_rate_limited():
    """A browser login with a wrong password is refused, and after a few of them from one address the form
    answers 429 (FAB's AUTH_RATE_LIMIT, 5 per 40 seconds)."""
    browser = _Browser()
    csrf = browser.csrf_token()
    statuses = []
    # 12 posts: with 5 allowed per window, any 12 posts that fall into at most two windows include a 429.
    for _ in range(12):
        status, _, headers = browser.post_login(csrf, wrong_password())
        statuses.append(status)
        if status in (302, 303):
            location = headers.get("Location", "")
            assert "next=" in location, f"a wrong password led to {location!r}"  # back to the login page
        if status == 429:
            break
    assert 429 in statuses, f"12 wrong form logins in a row were never answered with 429: {statuses}"
    # The limit is per address and lifts by itself after the 40 s window (not waited for here).


def _wrong_attempt(route: str, browser: _Browser | None = None, csrf: str = ""):
    """One wrong password to one of the four routes; returns (status, text)."""
    if route == "form":
        form = urllib.parse.urlencode({"csrf_token": csrf, "username": ADMIN_USER, "password": wrong_password()})
        status, text, out = browser.send("POST", "/auth/login/", form.encode())
        if status in (302, 303) and "next=" in out.get("Location", ""):
            _failed()
            return 302, text
        return status, text
    body = {"username": ADMIN_USER, "password": wrong_password()}
    if "security" in route:
        body["provider"] = "db"
    status, text, _ = raw("POST", route, json.dumps(body).encode(), {"Content-Type": "application/json"})
    if status == 401:
        _failed()
    return status, text


def test_each_password_route_answers_429_after_fabs_limit():
    """providers-fab 3.12 limits every route that takes a password to five failures per 40 s: /auth/token and
    /auth/token/cli share one counter, the FAB login API and the form have one each. Each route is checked: five
    refused logins, then 429 (so a regression of the provider shows here, because the guard has no counter of its
    own), and the RIGHT password is refused on the locked routes too."""
    wait_for_a_clean_window()  # earlier tests sent wrong passwords: start from an address with no failure
    browser = _Browser()
    csrf = browser.csrf_token()
    # token and token/cli share a counter: 5 failures on token, then token/cli is locked at once.
    first = [_wrong_attempt("/auth/token")[0] for _ in range(6)]
    assert first == [401] * 5 + [429], f"/auth/token: {first}"
    status, _ = _wrong_attempt("/auth/token/cli")
    assert status == 429, f"/auth/token/cli does not share the counter of /auth/token ({status})"
    security = [_wrong_attempt("/auth/api/v1/security/login")[0] for _ in range(6)]
    assert security == [401] * 5 + [429], f"/auth/api/v1/security/login: {security}"
    form = [_wrong_attempt("form", browser, csrf)[0] for _ in range(6)]
    assert form == [302] * 5 + [429], f"/auth/login/: {form}"
    for route in ("/auth/token", "/auth/token/cli", "/auth/api/v1/security/login"):
        body = {"username": ADMIN_USER, "password": ADMIN_PASSWORD, "provider": "db"}
        status, _ = call("POST", route, body)
        assert status == 429, f"{route}: the right password answered {status} while the route is locked"
    wait_for_a_clean_window()
    status, body = login(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (200, 201) and "access_token" in body, f"the lock did not lift: {status}"


def test_a_burst_of_60_wrong_passwords_gets_few_guesses_through():
    """Simultaneous requests pass FAB's limit together; the guard lets only four password checks run at once. 60
    wrong passwords sent at the same moment: at most about ten are checked (401), the rest are refused (429). The
    route may or may not be locked afterwards (the guard refuses most of the burst before FAB counts it), but the
    answer to the right password is then either a login or a 429. A forged X-Forwarded-For changes nothing."""
    import collections
    import concurrent.futures

    wait_for_a_clean_window()

    def send(_):
        headers = {"Content-Type": "application/json", "X-Forwarded-For": "203.0.113.7"}
        body = json.dumps({"username": ADMIN_USER, "password": wrong_password()}).encode()
        status, _, _ = raw("POST", "/auth/token", body, headers)
        return status

    with concurrent.futures.ThreadPoolExecutor(60) as pool:
        statuses = list(pool.map(send, range(60)))
    _failed()
    counts = collections.Counter(statuses)
    assert set(counts) <= {401, 429}, f"unexpected answers in the burst: {dict(counts)}"
    assert counts[401] <= 10, f"{counts[401]} wrong passwords were checked: {dict(counts)}"
    assert counts[429] >= 50, f"the burst was not refused: {dict(counts)}"
    status, _ = login(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (200, 201, 429), f"the right password answered {status} right after the burst"
    wait_for_a_clean_window()
    status, body = login(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (200, 201) and "access_token" in body, f"the lock did not lift: {status}"
