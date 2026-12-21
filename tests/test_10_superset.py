"""Superset (profile `bi`): login, web security headers, the Trino connection with DML off, the sample
datasets, and what the read-only Trino user can and cannot do.

Skipped as a whole when `superset` is not among the running services (`just test` passes them in
RUNNING_SERVICES, so the core alone stays green). When it IS listed there, the module runs and an
unreachable Superset FAILS: a silent skip would hide a broken service. Without the variable (a plain
pytest run) nothing optional is expected, and the module skips.

The server is reached from the client network, like any other client: SUPERSET_URL, default
http://superset:8088. The admin logs in with SUPERSET_ADMIN_PASSWORD, the value of `.env` (kept in
step by `just superset-password`; a password changed only in the UI fails the login tests). Only the
standard library is used for HTTP (cookies and the CSRF token are handled by a small client below), so
the tests image needs nothing new.

* No login, no access: anonymous API calls are refused; a wrong password does not log in; both the API
  login and the browser form login (CSRF form token, session cookie) work for the admin.
* The web headers and the cookie are the ones conf/superset/superset_config.py sets: a Content-Security-
  Policy without third parties, framing and sniffing protection, an HttpOnly SameSite=Lax cookie with
  its own name, no self-registration, a Host allow-list and a limit on failed logins.
* The Trino connection is provisioned by superset-init with "allow DML" off, and a SQL Lab query
  through the API on the sample dataset returns rows.
* The engine-lab dashboard (task 4.4) is provisioned by superset-init with its seven charts, its disclaimer and its
  scenario filter, on datasets that do not hard-code a round; every chart loads, with or without the table
  `bench.results` (CI never runs a round: then Trino's "does not exist" is the expected answer).
* Writes are refused in layers: by Superset ("allow DML" off) and by Trino, which makes the connection's
  user `superset` read-only through the connectors of the read-only catalogs `delta_ro` and `hive_ro`
  (conf/trino/catalog), including table procedures (`ALTER TABLE ... EXECUTE`), which Superset's own
  check does not recognise inside `EXECUTE IMMEDIATE`. The user has no access to the writable `delta` and
  `hive`, may not set the catalog session properties that join the twins (so it cannot redirect one to
  a writable catalog), and can stop its own queries but no other user's. This is a guard against
  mistakes and non-admin users: Trino has no authentication and a Superset admin can edit the
  connection (conf/trino/access-control.properties).
* Failed logins are throttled (429 with the guard's text, also for the right password while locked and
  with a forged X-Forwarded-For), only real failures count, and the lock lifts.

Wrong passwords are random text and pytest runs with `--tb=short` (tests/pytest.ini): a failure never
prints the admin password, which a long traceback would show as a function argument.
"""

from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pytest
import trino.dbapi as trino_dbapi
from trino.exceptions import TrinoQueryError

BASE = os.environ.get("SUPERSET_URL", "http://superset:8088").rstrip("/")
LOGIN_PATH = urllib.parse.urlsplit(BASE).path + "/login"  # with the gateway the application lives under /superset
ADMIN_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("SUPERSET_ADMIN_PASSWORD", "")
CONNECTION_NAME = "FlumenData Trino"
SESSION_COOKIE = "superset_session"
RO_CATALOGS = ("delta_ro", "hive_ro")

_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    "superset" not in _running, reason="superset is not among the running services (profile `bi` is off)"
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    """A browser-less Superset client: session cookie, JWT access token and CSRF token."""

    last_failure = float("-inf")  # when any client last sent a wrong password (the login guard counts those)

    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect)
        self.token: str | None = None
        self.csrf: str | None = None
        self.last_body = ""  # the body of the last form_login answer

    def raw(self, method: str, path: str, data: bytes | None = None, headers: dict | None = None):
        """One request; returns (status, text, response headers). Redirects are not followed."""
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
        try:
            with self.opener.open(req, timeout=120) as resp:
                status, body, out_headers = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as err:
            status, body, out_headers = err.code, err.read(), err.headers
        return status, body.decode("utf-8", "replace"), out_headers

    def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        """A JSON API call; returns (status, parsed JSON or the text, response headers)."""
        data = json.dumps(body).encode() if body is not None else None
        hdrs = {"Accept": "application/json", "Referer": BASE + "/"}
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        if self.csrf and method != "GET":
            hdrs["X-CSRFToken"] = self.csrf
        hdrs.update(headers or {})
        status, text, out_headers = self.raw(method, path, data, hdrs)
        try:
            return status, json.loads(text), out_headers
        except ValueError:
            return status, text, out_headers

    def login(self, user: str, password: str, headers: dict | None = None):
        credentials = {"username": user, "password": password, "provider": "db", "refresh": True}
        status, body, _ = self.call("POST", "/api/v1/security/login", credentials, headers)
        if status == 200:
            self.token = body["access_token"]
            csrf_status, csrf, _ = self.call("GET", "/api/v1/security/csrf_token/")
            assert csrf_status == 200, f"logged in, but the CSRF token request answered {csrf_status}"
            self.csrf = csrf["result"]
        elif status == 401:
            Client.last_failure = time.monotonic()
        return status, body

    def form_token(self) -> str:
        """GET /login/ and return the CSRF token of its form (the session cookie is kept)."""
        status, page, _ = self.raw("GET", "/login/")
        assert status == 200, status
        tag = re.search(r'<input[^>]*name="csrf_token"[^>]*>', page)
        assert tag, "the login form has no csrf_token field"
        value = re.search(r'value="([^"]+)"', tag.group(0))
        assert value, "the csrf_token field has no value"
        return value.group(1)

    def form_login(self, user: str, password: str, headers: dict | None = None):
        """The browser path: GET /login/, send the form with its CSRF token. Returns (status, Location)."""
        form = urllib.parse.urlencode({"csrf_token": self.form_token(), "username": user, "password": password})
        status, self.last_body, out = self.raw(
            "POST",
            "/login/",
            form.encode(),
            {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})},
        )
        location = out.get("Location", "")
        if status in (302, 303) and urllib.parse.urlsplit(location).path.startswith(LOGIN_PATH):
            Client.last_failure = time.monotonic()
        return status, location


def wrong_password() -> str:
    """A password nobody has: random text, so that a failure message never shows a real secret."""
    return "wrong-" + uuid.uuid4().hex


def jwt_claims(token: str) -> dict:
    """The claims of a JWT (not verified: only read, to check the lifetime)."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


@pytest.fixture(scope="module", autouse=True)
def _superset_ready():
    """The port answers before the application is up: wait for /health."""
    deadline = time.time() + 120
    while True:
        try:
            status, body, _ = Client().call("GET", "/health")
            assert status == 200 and str(body).strip() == "OK"
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(3)


@pytest.fixture(scope="module")
def admin() -> Client:
    assert ADMIN_PASSWORD, "SUPERSET_ADMIN_PASSWORD is not set in the tests container"
    client = Client()
    status, body = client.login(ADMIN_USER, ADMIN_PASSWORD)
    assert status == 200, f"admin login failed ({status}): the password of .env must be the one Superset has"
    return client


@pytest.fixture(scope="module")
def connection(admin) -> dict:
    """The provisioned Trino database connection (its id and its settings)."""
    status, body, _ = admin.call("GET", "/api/v1/database/?q=" + urllib.parse.quote(json.dumps({"page_size": 100})))
    assert status == 200
    found = [d for d in body["result"] if d["database_name"] == CONNECTION_NAME]
    assert len(found) == 1, f"expected exactly one connection named {CONNECTION_NAME!r}, got {len(found)}"
    status, detail, _ = admin.call("GET", f"/api/v1/database/{found[0]['id']}")
    assert status == 200
    return detail["result"]


def sql_lab(client: Client, database_id: int, sql: str):
    return client.call(
        "POST",
        "/api/v1/sqllab/execute/",
        {"database_id": database_id, "sql": sql, "runAsync": False, "queryLimit": 1000, "expand_data": False},
    )


def trino_conn(user: str, catalog: str = "delta"):
    """One Trino connection (one session: `SET SESSION` stays for the statements that follow on it)."""
    return trino_dbapi.connect(host="trino", port=8080, user=user, catalog=catalog, http_scheme="http")


def trino_as(user: str, sql: str, catalog: str = "delta", conn=None) -> list[tuple]:
    cur = (conn or trino_conn(user, catalog)).cursor()
    cur.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


def assert_denied(user: str, sql: str, catalog: str = "delta", conn=None) -> None:
    """The statement fails with PERMISSION_DENIED (not with any other error: a table that does not
    exist or a syntax error must not pass for a denial)."""
    with pytest.raises(TrinoQueryError) as exc:
        trino_as(user, sql, catalog, conn)
    assert exc.value.error_name == "PERMISSION_DENIED", (user, sql, exc.value.error_name, str(exc.value))


def delta_version(mdb: str, name: str) -> int:
    """The newest commit of a Delta table, read by a normal user (a write would raise it)."""
    return trino_as("fdsmoke", f'SELECT max(version) FROM delta.{mdb}."{name}$history"')[0][0]


# ---- authentication -----------------------------------------------------------------------------


def test_health_is_public():
    status, body, _ = Client().call("GET", "/health")
    assert (status, str(body).strip()) == (200, "OK")


def test_anonymous_requests_are_refused():
    anon = Client()
    for path in ("/api/v1/database/", "/api/v1/dataset/", "/api/v1/chart/", "/api/v1/me/"):
        status, body, _ = anon.call("GET", path)
        assert status == 401, f"{path} answered {status} without a login"
    status, _, headers = anon.call("GET", "/superset/welcome/")
    redirected = status in (301, 302, 303, 307, 308) and "/login" in headers.get("Location", "")
    assert redirected, "the UI must redirect to /login"
    status, _, _ = anon.call("POST", "/api/v1/sqllab/execute/", {"database_id": 1, "sql": "SELECT 1"})
    assert status in (400, 401, 403), f"SQL Lab answered {status} without a login"


def test_wrong_password_is_refused():
    # Random wrong passwords: a failing assertion must never print the real one.
    status, body = Client().login(ADMIN_USER, wrong_password())
    assert status == 401 and "access_token" not in str(body)
    status, body = Client().login("nobody", wrong_password())
    assert status == 401 and "access_token" not in str(body)


def test_admin_logs_in(admin):
    status, body, _ = admin.call("GET", "/api/v1/me/")
    assert status == 200 and body["result"]["username"] == ADMIN_USER


def test_browser_form_login_works():
    """The path a browser takes: login form with its CSRF token, session cookie, an authenticated page."""
    browser = Client()
    status, location = browser.form_login(ADMIN_USER, ADMIN_PASSWORD)
    assert status in (302, 303) and "/login" not in location, (status, location)
    assert SESSION_COOKIE in {c.name for c in browser.jar}, "no session cookie after the form login"
    status, _, _ = browser.raw("GET", "/api/v1/me/", headers={"Accept": "application/json"})
    assert status == 200, f"the session cookie does not authenticate (got {status})"
    status, _, _ = browser.raw("GET", "/superset/welcome/")
    assert status == 200, f"an authenticated page answered {status}"
    # A wrong password through the form does not log in.
    other = Client()
    other.form_login(ADMIN_USER, wrong_password())
    status, _, _ = other.raw("GET", "/api/v1/me/", headers={"Accept": "application/json"})
    assert status == 401


def test_a_state_changing_call_needs_the_csrf_token(admin):
    # CSRF protection is on: the same authenticated call without the token is refused.
    bare = Client()
    bare.token = admin.token
    status, _, _ = bare.call(
        "POST", "/api/v1/sqllab/execute/", {"database_id": 1, "sql": "SELECT 1", "runAsync": False}
    )
    assert status == 400, f"expected a CSRF refusal (400), got {status}"


# ---- web security configuration --------------------------------------------------------------------


def test_login_page_headers_and_cookie():
    status, _, headers = Client().raw("GET", "/login/")
    assert status == 200
    csp = headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp, csp
    for third_party in ("scarf", "mapbox", "openstreetmap", "cartocdn"):
        assert third_party not in csp.lower(), f"the CSP names {third_party}: {csp}"
    assert headers.get("X-Frame-Options"), "no X-Frame-Options"
    assert headers.get("X-Content-Type-Options", "").lower() == "nosniff"
    cookies = headers.get_all("Set-Cookie") or []
    ours = [c for c in cookies if c.startswith(f"{SESSION_COOKIE}=")]
    assert ours, f"no {SESSION_COOKIE} cookie in {cookies}"
    assert "httponly" in ours[0].lower() and "samesite=lax" in ours[0].lower(), ours[0]
    assert not [c for c in cookies if c.startswith("session=")], "the default cookie name is still used"


def test_no_cors_headers():
    # ENABLE_CORS is off: a foreign origin gets no Access-Control-Allow-Origin, not on a page, not on an
    # API call and not on a preflight request.
    evil = {"Origin": "https://evil.example"}
    for method, path, extra in (
        ("GET", "/login/", {}),
        ("GET", "/api/v1/me/", {}),
        ("OPTIONS", "/api/v1/security/login", {"Access-Control-Request-Method": "POST"}),
    ):
        _, _, headers = Client().raw(method, path, headers={**evil, **extra})
        assert headers.get("Access-Control-Allow-Origin") is None, f"{method} {path} allows a foreign origin"


def test_self_registration_is_off():
    # Superset 6.1 always mounts the /register/ page (a GET answers 200 whatever AUTH_USER_REGISTRATION
    # says), but the form posts to /register/form, a route Flask-AppBuilder adds only when registration is
    # on. With a valid CSRF token the POST must still find no route.
    client = Client()
    fields = {"username": "x", "email": "x@example.com", "password": "x", "conf_password": "x"}
    form = urllib.parse.urlencode({"csrf_token": client.form_token(), **fields})
    status, _, _ = client.raw(
        "POST", "/register/form", form.encode(), {"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert status == 404, f"POST /register/form answered {status}"


def test_refresh_token_lifetime_is_twelve_hours():
    status, body = Client().login(ADMIN_USER, ADMIN_PASSWORD)
    assert status == 200, status
    assert "refresh_token" in set(body)  # only the names: a failure message must not show a token
    claims = jwt_claims(body["refresh_token"])
    assert claims["exp"] - claims["iat"] == 12 * 3600, claims


def test_unknown_host_header_is_refused():
    # DNS rebinding guard: a name that is not localhost, superset, PUBLIC_HOST or an IP address.
    status, _, _ = Client().raw("GET", "/login/", headers={"Host": "rebind.example.com"})
    assert status == 400, f"an unknown Host answered {status}"
    for host in ("localhost:8088", "superset:8088", "127.0.0.1:8088", "[::1]:8088", "10.1.2.3"):
        status, _, _ = Client().raw("GET", "/login/", headers={"Host": host})
        assert status == 200, f"Host {host} answered {status}"


# ---- the Trino connection -------------------------------------------------------------------------


def test_trino_connection_is_provisioned_with_dml_off(admin, connection):
    assert connection["backend"] == "trino"
    assert connection["allow_dml"] is False
    assert connection["allow_ctas"] is False and connection["allow_cvas"] is False
    assert connection["allow_file_upload"] is False
    assert connection["expose_in_sqllab"] is True
    status, conn, _ = admin.call("GET", f"/api/v1/database/{connection['id']}/connection")
    assert status == 200, conn
    uri = conn["result"]["sqlalchemy_uri"]
    assert uri.startswith("trino://superset@trino:8080/delta_ro"), uri
    assert "@" in uri and ":" not in uri.split("//", 1)[1].split("@", 1)[0], "the URI must carry no password"


def test_sql_lab_queries_the_sample_dataset(admin, connection):
    status, body, _ = sql_lab(admin, connection["id"], "SELECT count(*) AS n FROM tpch.tiny.orders")
    assert status == 200, body
    assert body["data"] == [{"n": 15000}]
    status, body, _ = sql_lab(admin, connection["id"], "SELECT name FROM tpch.tiny.nation ORDER BY nationkey LIMIT 3")
    assert status == 200 and [r["name"] for r in body["data"]] == ["ALGERIA", "ARGENTINA", "BRAZIL"]


def test_datasets_are_provisioned_and_queryable_through_the_api(admin):
    status, body, _ = admin.call("GET", "/api/v1/dataset/?q=" + urllib.parse.quote(json.dumps({"page_size": 100})))
    assert status == 200
    by_name = {d["table_name"]: d for d in body["result"]}
    assert {"tpch_orders", "tpch_revenue_by_nation"} <= set(by_name)
    dataset_id = by_name["tpch_orders"]["id"]
    query = {
        "datasource": {"id": dataset_id, "type": "table"},
        "force": True,
        "queries": [
            {
                "columns": ["orderpriority"],
                "metrics": [{"expressionType": "SQL", "sqlExpression": "COUNT(*)", "label": "n"}],
                "orderby": [[{"expressionType": "SQL", "sqlExpression": "COUNT(*)", "label": "n"}, False]],
                "row_limit": 10,
            }
        ],
        "result_format": "json",
        "result_type": "full",
    }
    status, body, _ = admin.call("POST", "/api/v1/chart/data", query)
    assert status == 200, body
    rows = body["result"][0]["data"]
    assert len(rows) == 5 and sum(r["n"] for r in rows) == 15000


# ---- the engine-lab dashboard (task 4.4) -----------------------------------------------------------

ENGINE_LAB_SLUG = "engine-lab"
ENGINE_LAB_CHARTS = [
    "Warm time per query and engine",
    "Ratio to the fastest engine",
    "Total warm time by engine",
    "Cold against warm",
    "Memory: engines inside the runner",
    "Memory: servers",
    "Failed, timed-out and invalid runs",
]
# The disclaimer of the TPC fair-use policy (plan decision D7), word for word.
TPC_DISCLAIMER = (
    "The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC "
    "Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification."
)
EXISTENCE_ERRORS = ("does not exist", "table_not_found", "schema_not_found")


def bench_results_exist() -> bool:
    """Whether the benchmark loader has created bench.results (CI never runs a round, so usually it has not)."""
    try:
        return "results" in {r[0] for r in trino_as("fdsmoke", "SHOW TABLES FROM delta.bench")}
    except TrinoQueryError as err:
        assert err.error_name == "SCHEMA_NOT_FOUND", str(err)
        return False


@pytest.fixture(scope="module")
def engine_lab(admin) -> dict:
    status, body, _ = admin.call("GET", f"/api/v1/dashboard/{ENGINE_LAB_SLUG}")
    assert status == 200, f"the dashboard '{ENGINE_LAB_SLUG}' is not provisioned ({status}): see the superset-init log"
    status, charts, _ = admin.call("GET", f"/api/v1/dashboard/{ENGINE_LAB_SLUG}/charts")
    assert status == 200, charts
    return {"dashboard": body["result"], "charts": {c["slice_name"]: c for c in charts["result"]}}


def test_engine_lab_dashboard_is_provisioned_with_its_charts(admin, engine_lab):
    dashboard = engine_lab["dashboard"]
    assert dashboard["dashboard_title"] == "Engine lab" and dashboard["published"]
    assert sorted(engine_lab["charts"]) == sorted(ENGINE_LAB_CHARTS)
    # the first panel carries the disclaimer, word for word, and never says "TPC-H results" as its own
    layout = json.loads(dashboard["position_json"])
    texts = " ".join(n["meta"].get("code", "") for n in layout.values() if isinstance(n, dict) and "meta" in n)
    assert TPC_DISCLAIMER in texts.replace("**", "")
    metadata = json.loads(dashboard["json_metadata"])
    # colours follow the entity: 4x4 and cold are one colour, 4x8 and warm another
    colors = metadata["label_colors"]
    assert colors["4x4"] == colors["cold"] != colors["4x8"] == colors["warm"]
    assert metadata["shared_label_colors"] == []
    filters = metadata["native_filter_configuration"]
    assert [f["name"] for f in filters] == ["Scenario"]
    # the native filter must reach exactly the charts that have a scenario (the time, ratio and cold/warm charts)
    scoped = set(filters[0]["chartsInScope"])
    in_scope = {c["id"] for n, c in engine_lab["charts"].items() if n in ENGINE_LAB_CHARTS[:2] + [ENGINE_LAB_CHARTS[3]]}
    assert scoped == in_scope, (scoped, in_scope)


def test_engine_lab_dashboard_survives_an_export_and_an_import(admin, engine_lab):
    # Superset's own v1 importer validates the metadata, the layout, the charts and the datasets: the export of the
    # provisioned dashboard has to come back in without an error, and leave the dashboard as it was.
    dashboard = engine_lab["dashboard"]
    request = urllib.request.Request(
        BASE + "/api/v1/dashboard/export/?q=" + urllib.parse.quote(f"!({dashboard['id']})"),
        headers={"Authorization": f"Bearer {admin.token}", "Referer": BASE + "/"},
    )
    with admin.opener.open(request, timeout=120) as response:  # bytes: the answer is a zip archive
        raw_zip = response.read()
    assert raw_zip.startswith(b"PK"), raw_zip[:200]
    boundary = "----fdtest" + uuid.uuid4().hex
    parts = []
    for name, value in (("overwrite", "true"),):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="formData"; filename="dashboard.zip"\r\n'
        "Content-Type: application/zip\r\n\r\n".encode() + raw_zip + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    status, text, _ = admin.raw(
        "POST",
        "/api/v1/dashboard/import/",
        b"".join(parts),
        {
            "Authorization": f"Bearer {admin.token}",
            "X-CSRFToken": admin.csrf,
            "Referer": BASE + "/",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
    )
    assert status == 200, f"the import of the exported dashboard failed ({status}): {text[:1500]}"
    status, charts, _ = admin.call("GET", f"/api/v1/dashboard/{ENGINE_LAB_SLUG}/charts")
    assert status == 200 and sorted(c["slice_name"] for c in charts["result"]) == sorted(ENGINE_LAB_CHARTS)
    # ... and the parts of the dashboard that carry its meaning are the same as before the round trip
    status, after, _ = admin.call("GET", f"/api/v1/dashboard/{ENGINE_LAB_SLUG}")
    assert status == 200, after
    shown = {
        label: {k: v.get("meta", {}).get("chartId") for k, v in json.loads(d["position_json"]).items()
                if isinstance(v, dict) and v.get("type") == "CHART"}
        for label, d in (("before", dashboard), ("after", after["result"]))
    }
    assert dashboard_essentials(after["result"]) == dashboard_essentials(dashboard), json.dumps(shown)


def dashboard_essentials(dashboard: dict) -> dict:
    """What a user sees of the dashboard: the native filter (targets, scope), the colours, the charts in the layout."""
    metadata = json.loads(dashboard["json_metadata"])
    layout = json.loads(dashboard["position_json"])
    nodes = [n for n in layout.values() if isinstance(n, dict) and n.get("type") == "CHART"]
    chart_ids = sorted(n["meta"]["chartId"] for n in nodes)
    filters = [
        {k: f.get(k) for k in ("name", "filterType", "targets", "chartsInScope", "scope", "controlValues")}
        for f in metadata["native_filter_configuration"]
    ]
    return {"filters": filters, "label_colors": metadata["label_colors"], "charts_in_layout": chart_ids}


def test_engine_lab_dashboard_accepts_its_own_metadata_and_lists_its_datasets(admin, engine_lab):
    dashboard = engine_lab["dashboard"]
    # the same call the UI makes when a user saves the dashboard
    status, body, _ = admin.call(
        "PUT",
        f"/api/v1/dashboard/{dashboard['id']}",
        {"json_metadata": dashboard["json_metadata"], "position_json": dashboard["position_json"]},
    )
    assert status == 200, (status, body)
    status, body, _ = admin.call("GET", f"/api/v1/dashboard/{ENGINE_LAB_SLUG}/datasets")
    assert status == 200, (status, body)
    assert {"bench_runs", "bench_query_engine"} <= {d["table_name"] for d in body["result"]}


def test_engine_lab_datasets_do_not_depend_on_the_table_or_on_a_round(admin):
    status, body, _ = admin.call("GET", "/api/v1/dataset/?q=" + urllib.parse.quote(json.dumps({"page_size": 100})))
    assert status == 200
    by_name = {d["table_name"]: d for d in body["result"]}
    assert {"bench_runs", "bench_query_engine"} <= set(by_name)
    for name in ("bench_runs", "bench_query_engine"):
        status, detail, _ = admin.call("GET", f"/api/v1/dataset/{by_name[name]['id']}")
        assert status == 200
        result = detail["result"]
        assert "delta_ro.bench.results" in result["sql"]
        # no round id is written in the SQL: the latest complete reference round of each scenario is chosen by the query
        assert not re.search(r"\d{8}T\d{6}Z", result["sql"]), "a round id is hard-coded in the dataset"
        assert "full-sf1" in result["sql"] and "round_complete" in result["sql"] and "scenario_applied" in result["sql"]
        assert result["columns"], name
    columns = {c["column_name"] for c in detail["result"]["columns"]}
    assert {"engine", "scenario", "warm_s", "ratio_to_fastest", "complete_engine"} <= columns


def test_engine_lab_charts_load_with_or_without_results(admin, engine_lab):
    exists = bench_results_exist()
    for name, chart in engine_lab["charts"].items():
        status, detail, _ = admin.call("GET", f"/api/v1/chart/{chart['id']}")
        assert status == 200, (name, detail)
        context = json.loads(detail["result"]["query_context"])
        context["force"] = True
        status, body, _ = admin.call("POST", "/api/v1/chart/data", context)
        if exists:
            assert status == 200, (name, body)
            data = body["result"][0]["data"]
            # What the chart's dataset holds, counted through the dataset's own SQL (not through a copy of its row
            # rule written here): an empty answer is only acceptable when the dataset itself has no rows. The failures
            # table may legitimately be empty (a round where every run was confirmed and validated).
            dataset_id = context["datasource"]["id"]
            status, dataset, _ = admin.call("GET", f"/api/v1/dataset/{dataset_id}")
            assert status == 200, dataset
            sql = dataset["result"]["sql"].strip().rstrip(";")
            where = context["queries"][0].get("extras", {}).get("where") or "true"  # the chart's own filters
            held = trino_as("superset", f"SELECT count(*) FROM ({sql}) WHERE {where}", "delta_ro")[0][0]
            assert bool(data) == bool(held), f"{name}: the dataset holds {held} matching rows, the chart {len(data)}"
        else:
            # no table yet: Trino says so, and the dashboard's first panel explains how to produce results
            assert status in (400, 422) or "error" in json.dumps(body).lower(), (name, status, body)
            assert any(word in json.dumps(body).lower() for word in EXISTENCE_ERRORS), (name, body)
    # the same through GET /chart/<id>/data/ (what a report or a thumbnail uses)
    first = next(iter(engine_lab["charts"].values()))
    status, body, _ = admin.call("GET", f"/api/v1/chart/{first['id']}/data/?force=true")
    assert (status == 200) if exists else (status in (400, 422))


# ---- writes are refused ---------------------------------------------------------------------------


@pytest.fixture
def trino_table(mdb):
    """A table made by a normal Trino user (not `superset`) in this run's database, dropped at the end."""
    name = "t_superset_readonly"
    trino_as("fdsmoke", f"DROP TABLE IF EXISTS delta.{mdb}.{name}")
    trino_as("fdsmoke", f"CREATE TABLE delta.{mdb}.{name} (id integer, v varchar)")
    trino_as("fdsmoke", f"INSERT INTO delta.{mdb}.{name} VALUES (1, 'a')")
    yield mdb, name
    trino_as("fdsmoke", f"DROP TABLE IF EXISTS delta.{mdb}.{name}")


@pytest.fixture
def parquet_table(spark, mdb):
    """A Hive-style (Parquet) table, made by Spark like the other shared tables. It exercises the `hive`
    connector (hive.security=read-only) which the Delta table above never reaches."""
    name = "t_superset_parquet"
    spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")
    spark.sql(f"CREATE TABLE {mdb}.{name} (id INT, v STRING) USING parquet")
    spark.sql(f"INSERT INTO {mdb}.{name} VALUES (1, 'a')")
    yield mdb, name
    spark.sql(f"DROP TABLE IF EXISTS {mdb}.{name}")


def table_procedures(catalog: str, mdb: str, name: str) -> tuple[str, str]:
    """A table procedure as a plain statement and inside EXECUTE IMMEDIATE (Superset's own DML check
    does not look inside the latter)."""
    plain = f"ALTER TABLE {catalog}.{mdb}.{name} EXECUTE optimize"
    return plain, f"EXECUTE IMMEDIATE '{plain}'"


def test_superset_refuses_dml(admin, connection, mdb):
    name = "t_superset_dml"
    ctas = f"CREATE TABLE delta_ro.{mdb}.{name} AS SELECT 1 AS a"
    status, body, _ = sql_lab(admin, connection["id"], ctas)
    assert status >= 400, f"a CREATE TABLE ... AS must be refused, got {status}"
    assert "manipulation" in json.dumps(body).lower() or "dml" in json.dumps(body).lower(), body
    assert name not in {r[0] for r in trino_as("fdsmoke", f"SHOW TABLES FROM delta.{mdb}")}


def test_trino_makes_the_superset_user_read_only_in_the_ro_catalogs(trino_table, parquet_table):
    mdb, name = trino_table
    _, parquet_name = parquet_table
    # Reading works through both read-only catalogs, for both table formats (each twin redirects the
    # other format to its partner).
    for catalog in RO_CATALOGS:
        for table in (name, parquet_name):
            assert trino_as("superset", f"SELECT id, v FROM {catalog}.{mdb}.{table}", catalog) == [(1, "a")]
    assert trino_as("superset", "SELECT count(*) FROM tpch.tiny.nation", "tpch") == [(25,)]
    new_schema = f"fdsmoke_{uuid.uuid4().hex[:8]}"  # a name the leftover sweep matches
    try:
        for catalog in RO_CATALOGS:
            writes = [
                f"INSERT INTO {catalog}.{mdb}.{name} VALUES (2, 'b')",
                f"DELETE FROM {catalog}.{mdb}.{name} WHERE id = 1",
                f"DROP TABLE {catalog}.{mdb}.{name}",
                f"ALTER TABLE {catalog}.{mdb}.{name} ADD COLUMN extra integer",
                f"CREATE TABLE {catalog}.{mdb}.t_superset_new (a integer)",
                f"CREATE SCHEMA {catalog}.{new_schema}",
            ]
            for sql in writes:
                assert_denied("superset", sql, catalog)
            # The Parquet table too (the `hive` connector side of the read-only pair).
            assert_denied("superset", f"INSERT INTO {catalog}.{mdb}.{parquet_name} VALUES (2, 'b')", catalog)
            assert_denied("superset", f"DROP TABLE {catalog}.{mdb}.{parquet_name}", catalog)
    finally:
        # Only does something if a refusal above ever fails to hold.
        trino_as("fdsmoke", f"DROP SCHEMA IF EXISTS delta.{new_schema}")
    # Nothing changed, and other users keep their access.
    assert trino_as("fdsmoke", f"SELECT id, v FROM delta.{mdb}.{name}") == [(1, "a")]
    assert new_schema not in {r[0] for r in trino_as("fdsmoke", "SHOW SCHEMAS FROM delta")}
    assert "t_superset_new" not in {r[0] for r in trino_as("fdsmoke", f"SHOW TABLES FROM delta.{mdb}")}


def test_table_procedures_are_refused_for_the_superset_user(trino_table, parquet_table):
    """`ALTER TABLE ... EXECUTE` is a write the file-based rules cannot restrict and Superset's DML check
    does not see inside EXECUTE IMMEDIATE. In the read-only catalogs the connectors refuse it; in the
    writable `delta` and `hive` (the original attack) the user has no access at all. Every combination
    of catalog and table format, plain and inside EXECUTE IMMEDIATE, and the table is left untouched.

    The Parquet table is tried in the read-only catalogs only. In the writable `hive` catalog Trino
    484 refuses `optimize` on a Parquet table with NOT_SUPPORTED while it analyses the statement
    (`non_transactional_optimize_enabled` is off, HiveMetadata.getTableHandleForOptimize), and the
    file-based rules do not look at table procedures: the statement never reaches an access check
    that could deny it. What keeps `superset` from turning that property on is the last assertion."""
    mdb, name = trino_table
    _, parquet_name = parquet_table
    before = delta_version(mdb, name)
    for catalog in (*RO_CATALOGS, "delta", "hive"):
        tables = (name, parquet_name) if catalog in RO_CATALOGS else (name,)
        for table in tables:
            for sql in table_procedures(catalog, mdb, table):
                assert_denied("superset", sql, catalog)
    # The switch that would let `optimize` run on a Parquet table in `hive` is a catalog session
    # property, and `superset` may set none.
    assert_denied("superset", "SET SESSION hive.non_transactional_optimize_enabled = true", "delta_ro")
    assert delta_version(mdb, name) == before, "a commit was written to the Delta table"
    assert trino_as("fdsmoke", f"SELECT count(*) FROM hive.{mdb}.{parquet_name}", "hive") == [(1,)]


def test_superset_cannot_redirect_a_read_only_catalog_to_a_writable_one(trino_table, parquet_table):
    """The twins name each other through catalog SESSION properties, and SQL Lab runs every statement
    on one connection: without a rule, SET SESSION could point hive_ro at the writable `delta` (or
    delta_ro at `hive`) and ALTER TABLE ... EXECUTE would then run there."""
    mdb, name = trino_table
    _, parquet_name = parquet_table
    before = delta_version(mdb, name)
    for catalog, prop, current, target, table in (
        ("hive_ro", "delta_lake_catalog_name", "delta_ro", "delta", name),
        ("delta_ro", "hive_catalog_name", "hive_ro", "hive", parquet_name),
    ):
        # The property exists and a normal user may set it (so the denial below is the rule's).
        trino_as("fdsmoke", f"SET SESSION {catalog}.{prop} = '{current}'", catalog)
        conn = trino_conn("superset", catalog)
        assert_denied("superset", f"SET SESSION {catalog}.{prop} = '{target}'", catalog, conn)
        for sql in table_procedures(catalog, mdb, table):
            assert_denied("superset", sql, catalog, conn)
    assert delta_version(mdb, name) == before, "a commit was written to the Delta table"


def test_superset_user_has_no_access_to_the_writable_catalogs(trino_table):
    mdb, name = trino_table
    for catalog in ("delta", "hive"):
        assert_denied("superset", f"SELECT id FROM {catalog}.{mdb}.{name}", catalog)
    # CALL is denied to `superset` by the rules (the writable catalog) and kept for every other user.
    assert_denied("superset", "CALL delta.system.flush_metadata_cache()", "delta")
    trino_as("fdsmoke", "CALL delta.system.flush_metadata_cache()")
    assert trino_as("fdsmoke", "SELECT count(*) FROM system.runtime.nodes", "system")[0][0] >= 1


_LONG_QUERY = (
    "SELECT /* {marker} */ count(*) FROM tpch.sf1.lineitem a CROSS JOIN tpch.sf1.orders b "
    "WHERE a.orderkey + b.orderkey = -1"
)  # a nested-loop join of 9 * 10^12 pairs: it does not end by itself


def _run_long_query(user: str, marker: str, outcome: list) -> None:
    try:
        trino_as(user, _LONG_QUERY.format(marker=marker), "tpch")
        outcome.append("finished")
    except TrinoQueryError as err:
        outcome.append(err.error_name)
    except Exception as err:  # noqa: BLE001 (any other failure is reported, not hidden)
        outcome.append(type(err).__name__)


def _running_query_id(marker: str, timeout: float = 60) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = trino_as(
            "fdsmoke",
            "SELECT query_id FROM system.runtime.queries "
            f"WHERE state = 'RUNNING' AND query LIKE '%{marker}%' AND query NOT LIKE '%system.runtime.queries%'",
            "system",
        )
        if found:
            return found[0][0]
        time.sleep(1)
    raise AssertionError(f"the query marked {marker} never started running")


def _query_state(query_id: str) -> str:
    rows = trino_as("fdsmoke", f"SELECT state FROM system.runtime.queries WHERE query_id = '{query_id}'", "system")
    return rows[0][0] if rows else "GONE"


def test_superset_can_stop_its_own_queries_but_not_another_users():
    """SQL Lab's Stop button runs CALL system.runtime.kill_query as `superset`: allowed for the user's
    own queries (the `queries` rules), denied for the queries of other users."""
    own_marker, other_marker = (f"fdsmoke_kill_{uuid.uuid4().hex[:12]}" for _ in range(2))
    runs = {}
    for user, marker in (("superset", own_marker), ("fdsmoke", other_marker)):
        outcome: list = []
        thread = threading.Thread(target=_run_long_query, args=(user, marker, outcome), daemon=True)
        thread.start()
        runs[marker] = (thread, outcome)
    ids: list[str] = []
    try:
        own_id, other_id = _running_query_id(own_marker), _running_query_id(other_marker)
        ids += [own_id, other_id]
        kill = "CALL system.runtime.kill_query(query_id => '{}', message => 'stopped by the smoke test')"
        assert_denied("superset", kill.format(other_id), "system")
        assert _query_state(other_id) == "RUNNING", "the other user's query was stopped by `superset`"
        trino_as("superset", kill.format(own_id), "system")
        runs[own_marker][0].join(60)
        assert runs[own_marker][1] and runs[own_marker][1][0] != "finished", runs[own_marker][1]
        assert _query_state(own_id) == "FAILED"
        # `superset` does not even see the other user's query (system.runtime.queries is filtered by the
        # `view` right), while it sees its own.
        peek = "SELECT query_id FROM system.runtime.queries WHERE query_id = '{}'"
        assert trino_as("superset", peek.format(other_id), "system") == []
        assert trino_as("superset", peek.format(own_id), "system") == [(own_id,)]
    finally:
        for query_id in ids:
            if _query_state(query_id) == "RUNNING":
                cleanup = f"CALL system.runtime.kill_query(query_id => '{query_id}', message => 'cleanup')"
                trino_as("fdsmoke", cleanup, "system")
        for thread, _ in runs.values():
            thread.join(60)


def test_superset_user_cannot_become_another_user():
    with pytest.raises(TrinoQueryError) as exc:
        trino_as("superset", "SET SESSION AUTHORIZATION fdsmoke")
    assert exc.value.error_name == "PERMISSION_DENIED", (exc.value.error_name, str(exc.value))


def test_trino_refuses_a_write_sent_from_sql_lab(admin, connection, trino_table):
    """With "allow DML" switched on for this test, the write reaches Trino and Trino refuses it:
    the refusal does not depend on the Superset setting. An `EXECUTE IMMEDIATE` of a table procedure,
    which Superset's DML check does not recognise, is refused with "allow DML" off as well."""
    mdb, name = trino_table
    database_id = connection["id"]
    before = delta_version(mdb, name)

    def refused_by_trino(sql: str) -> None:
        status, body, _ = sql_lab(admin, database_id, sql)
        assert status >= 400, f"{sql!r} must fail, got {status}: {body}"
        text = json.dumps(body)
        assert "Access Denied" in text or "PERMISSION_DENIED" in text, text

    # Two statements on one connection: point a twin at the writable catalog, then run the procedure
    # (inside EXECUTE IMMEDIATE, otherwise Superset refuses the plain ALTER itself with "allow DML" off).
    two_statements = (
        "SET SESSION hive_ro.delta_lake_catalog_name = 'delta'; "
        f"EXECUTE IMMEDIATE 'ALTER TABLE hive_ro.{mdb}.{name} EXECUTE optimize'"
    )
    # "allow DML" off: the procedure inside EXECUTE IMMEDIATE (Superset does not see it) reaches Trino
    # and is refused there, in the read-only catalog and in the writable one.
    for catalog in ("delta_ro", "delta"):
        refused_by_trino(f"EXECUTE IMMEDIATE 'ALTER TABLE {catalog}.{mdb}.{name} EXECUTE optimize'")
    refused_by_trino(two_statements)
    assert delta_version(mdb, name) == before, "a commit was written to the Delta table"
    status, body, _ = admin.call("PUT", f"/api/v1/database/{database_id}", {"allow_dml": True})
    assert status == 200, body
    try:
        # "allow DML" on: Superset lets everything through, Trino refuses.
        refused_by_trino(f"INSERT INTO delta_ro.{mdb}.{name} VALUES (2, 'from sql lab')")
        refused_by_trino(f"INSERT INTO delta.{mdb}.{name} VALUES (2, 'from sql lab')")
        refused_by_trino(two_statements)
    finally:
        status, body, _ = admin.call("PUT", f"/api/v1/database/{database_id}", {"allow_dml": False})
        assert status == 200, body
    status, detail, _ = admin.call("GET", f"/api/v1/database/{database_id}")
    assert detail["result"]["allow_dml"] is False
    assert trino_as("fdsmoke", f"SELECT count(*) FROM delta.{mdb}.{name}") == [(1,)]
    assert delta_version(mdb, name) == before, "a commit was written to the Delta table"


# ---- login throttling (last: it locks this client's address out for a minute) -------------------


def test_only_real_login_failures_are_counted():
    """Neither successful logins nor logins rejected for a missing CSRF token (which any web page can
    make a browser send) count towards the limit of 10 failures per worker."""
    for _ in range(15):
        status, _ = Client().login(ADMIN_USER, ADMIN_PASSWORD)
        assert status == 200, f"a successful login was refused with {status}"
    for _ in range(25):
        browser = Client()
        browser.form_token()  # a session cookie, but the form below carries a made-up token
        form = urllib.parse.urlencode({"csrf_token": "forged", "username": ADMIN_USER, "password": wrong_password()})
        status, _, out = browser.raw(
            "POST", "/login/", form.encode(), {"Content-Type": "application/x-www-form-urlencoded"}
        )
        location = out.get("Location", "")
        # Superset 6.1.0 (superset/views/error_handling.py, CSRFError handler): a form post is sent back to
        # the login page; only a JSON request gets the 400.
        assert status == 302 and urllib.parse.urlsplit(location).path.startswith(LOGIN_PATH), (
            f"a form without a valid CSRF token answered {status} {location!r}"
        )
    for _ in range(6):
        status, _ = Client().login(ADMIN_USER, ADMIN_PASSWORD)
        assert status == 200, f"the lock was triggered by uncounted requests (login answered {status})"


LOGIN_WINDOW = 60  # seconds; LOGIN_WINDOW of conf/superset/superset_config.py


def is_the_guards_429(status: int, body) -> bool:
    """The answer of the guard in superset_config.py, not the 429 of Superset's own rate limit."""
    return status == 429 and "wait a minute" in str(body)


def refusals(attempt, wanted: int = 1, seconds: float = 20) -> int:
    """Repeat `attempt` until it got `wanted` 429s from the guard, for at most `seconds`; returns how
    many it got. The guard counts per gunicorn worker (2 of them) and a client cannot choose its
    worker, so some attempts may reach the one that is not locked."""
    got, deadline = 0, time.monotonic() + seconds
    while got < wanted and time.monotonic() < deadline:
        got += is_the_guards_429(*attempt())
        time.sleep(0.1)  # a refusal takes milliseconds, and Superset's own limit is 50 requests a second
    return got


def wait_for_a_clean_window() -> None:
    """Wait by the clock: a worker forgets a wrong password LOGIN_WINDOW seconds after it, so no lock
    outlives the last one by more than that. Accepted logins do not prove it sooner: all of them may
    have reached the worker that is not locked."""
    time.sleep(max(0.0, Client.last_failure + LOGIN_WINDOW + 2 - time.monotonic()))


def assert_every_login_works() -> None:
    """30 logins, so that both workers answer some of them."""
    for _ in range(30):
        status, _ = Client().login(ADMIN_USER, ADMIN_PASSWORD)
        assert status == 200, f"{LOGIN_WINDOW + 2} s after the last wrong password, a login was answered {status}"


def test_failed_logins_are_throttled_and_the_lock_lifts():
    wait_for_a_clean_window()  # earlier tests sent wrong passwords, and the lock lifts with the oldest one
    # Two workers with a limit of 10 failures each: one of them is locked after 19 failures at most.
    locked_body = None
    for _ in range(40):
        status, body = Client().login("nobody", wrong_password())
        if status == 429:
            locked_body = body
            break
        assert status == 401, status
    assert locked_body is not None, "40 failed logins in a row were never answered with 429"
    assert is_the_guards_429(429, locked_body), f"429 without the guard's text: {str(locked_body)[:200]}"
    last_failure = Client.last_failure

    forged = {"X-Forwarded-For": "203.0.113.7", "X-Real-IP": "203.0.113.7"}

    def api_login(headers: dict | None = None):
        return Client().login(ADMIN_USER, ADMIN_PASSWORD, headers)

    def form_login():
        browser = Client()
        return browser.form_login(ADMIN_USER, ADMIN_PASSWORD, forged)[0], browser.last_body

    # While locked: the right password is refused too, a forged X-Forwarded-For does not help, and the
    # browser form is refused as well.
    assert refusals(api_login), "the right password is not refused"
    assert refusals(lambda: api_login(forged)), "X-Forwarded-For helps"
    assert refusals(form_login), "the form is not refused"
    # A refusal must not extend the lock. 19 refusals in the middle of it (2 workers x 9 + 1) put at
    # least 10 on one worker: if they counted as failures, it would still be locked after the wait.
    time.sleep(max(0.0, last_failure + LOGIN_WINDOW / 3 - time.monotonic()))
    started, attempts = time.monotonic(), []
    got = refusals(lambda: attempts.append(api_login()) or attempts[-1], wanted=19, seconds=30)
    assert got == 19, (
        f"{got} refusals in {len(attempts)} logins and {time.monotonic() - started:.0f} s in the middle of the lock: "
        "it lifted too early, or this machine is too slow for 19 of them in 30 s"
    )
    assert Client.last_failure == last_failure
    wait_for_a_clean_window()
    assert_every_login_works()
    # The browser form recovers too.
    for _ in range(4):
        status, location = Client().form_login(ADMIN_USER, ADMIN_PASSWORD)
        assert status in (302, 303) and "/login" not in location, (status, location)


def test_wrong_form_logins_reach_the_guards_own_429():
    """The browser path alone, without a single API login: wrong passwords sent through the login
    form (each with a valid CSRF token) are counted by the guard too, and the lock it sets is the
    guard's own 429 with its text, not the answer of another layer."""
    locked_body = None
    for _ in range(40):
        browser = Client()
        status, location = browser.form_login("nobody", wrong_password())
        if status == 429:
            locked_body = browser.last_body
            break
        # A wrong password: a redirect back to the login page, never a login.
        assert status in (302, 303) and urllib.parse.urlsplit(location).path.startswith(LOGIN_PATH), (status, location)
    assert locked_body is not None, "40 wrong form logins in a row were never answered with 429"
    assert is_the_guards_429(429, locked_body), f"429 without the guard's text: {locked_body[:200]}"
    wait_for_a_clean_window()  # so that whatever runs next can log in again
    assert_every_login_works()
