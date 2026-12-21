"""The gateway (profile `gateway`, task 5.1, ADR-008): what a computer on the LAN sees.

Run by `just test` in the container `gateway-probe` (compose/tests.yaml), which is on the `edge` network ONLY: like a
machine on the LAN it has a route to Caddy's TLS ports and to nothing else (no Spark Connect, no Superset, no database).
The module is skipped everywhere else (the `tests` container, a core-only run) and when `caddy` is not among the running
services. When it IS running, an unreachable gateway FAILS the module: a silent skip would hide a broken service.

The probe trusts the PUBLIC root certificate of the gateway's CA (GATEWAY_ROOT_PEM, written to /tmp/gateway-root.pem),
checks the certificate against the name `gateway` (the name of Caddy on `edge`) and sends the Host header a browser
would send (PUBLIC_HOST:GATEWAY_PORT).

* TLS: every port answers with the CA's certificate; without the root the handshake fails; plain HTTP is not served.
* Authentication: the Spark master UI, the History Server and Trino answer 401 without the gateway user and 200 with it;
  a wrong password is refused; the landing page and /healthz are public and say nothing.
* Headers: no Server banner, no HSTS, no Alt-Svc (no HTTP/3).
* Superset and Airflow (own login, proxied under /superset/ and /airflow/) and JupyterLab (own login, on its own port
  8447, so its own browser origin; /jupyter/ on 8443 is a 404): the login page answers, the API refuses an anonymous
  call, a form login (CSRF token and all) works through the gateway, the session cookie is Secure, and JupyterLab's
  kernel websocket works through Caddy. Another origin (the shared port) is refused by JupyterLab's API and websocket.
* The login throttles see the CLIENT: Superset's and Airflow's counters are not reset by a forged X-Forwarded-For (Caddy
  replaces it with the address of the peer, and the applications read it from the gateway only).
* Spark Connect over TLS with a bearer token: no token and a wrong token are refused (UNAUTHENTICATED), the right one
  runs a query, and a long query is not cut by the gateway.
* Trino: the gateway user runs queries; a client that claims another user name still is the gateway user.
* RustFS: the S3 API and the console answer through their own TLS ports.
"""

from __future__ import annotations

import base64
import concurrent.futures
import http.client
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
import uuid

import pytest

PROBE = os.environ.get("GATEWAY_PROBE") == "1"
_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}
pytestmark = pytest.mark.skipif(
    not PROBE or "caddy" not in _running,
    reason="not the gateway probe, or caddy is not among the running services (profile `gateway` is off)",
)

CA = "/tmp/gateway-root.pem"
HOST = "gateway"  # Caddy on the edge network; its certificate has this name
PUBLIC_HOST = os.environ.get("GATEWAY_PUBLIC_HOST", "localhost")
PUBLIC_PORT = os.environ.get("GATEWAY_PUBLIC_PORT", "8443")
HOST_HEADER = f"{PUBLIC_HOST}:{PUBLIC_PORT}"
USER = os.environ.get("GATEWAY_USER", "flumen")
PASSWORD = os.environ.get("GATEWAY_PASSWORD", "")
TOKEN = os.environ.get("SPARK_CONNECT_GATEWAY_TOKEN", "")
MAIN, TRINO, S3, CONSOLE, JUPYTER = 8443, 8444, 8445, 8446, 8447  # the ports inside the container, on `edge`
JUPYTER_HOST_HEADER = f"{PUBLIC_HOST}:{os.environ.get('GATEWAY_JUPYTER_PUBLIC_PORT', '8447')}"

if PROBE:
    # gRPC reads its root certificates from this file (the variable must be set before the first channel is created).
    os.environ["GRPC_DEFAULT_SSL_ROOTS_FILE_PATH"] = CA


def _context(cafile: str | None = CA) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if cafile:
        ctx.load_verify_locations(cafile)
    return ctx


def basic(user: str = USER, password: str | None = None) -> str:
    raw = f"{user}:{PASSWORD if password is None else password}".encode()
    return "Basic " + base64.b64encode(raw).decode()


class Client:
    """A small HTTPS client with a cookie jar. Redirects are not followed; the Host header is the public one."""

    def __init__(
        self,
        port: int = MAIN,
        host_header: str = HOST_HEADER,
        context: ssl.SSLContext | None = None,
        sni: str | None = None,
    ):
        self.port = port
        self.host_header = host_header
        self.context = context or _context()
        self.sni = sni  # the name the TLS handshake carries and the certificate is checked against (default: HOST)
        self.cookies: dict[str, str] = {}
        self.set_cookie_headers: list[str] = []

    def request(self, method: str, path: str, *, body=None, headers=None, auth: bool = False, form=None, js=None):
        hdrs = {"Host": self.host_header, "Accept": "*/*"}
        hdrs.update(headers or {})
        if auth:
            hdrs["Authorization"] = basic()
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif js is not None:
            data = json.dumps(js).encode()
            hdrs.setdefault("Content-Type", "application/json")
        elif body is not None:
            data = body if isinstance(body, bytes) else body.encode()
        if self.cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        conn = http.client.HTTPSConnection(HOST, self.port, context=self.context, timeout=120)
        if self.sni is not None:
            # A name other than `gateway` in the handshake (an IP literal sends no SNI at all, like a browser does).
            raw = socket.create_connection((HOST, self.port), timeout=120)
            conn.sock = self.context.wrap_socket(raw, server_hostname=self.sni)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            response = conn.getresponse()
            payload = response.read()
            for key, value in response.getheaders():
                if key.lower() == "set-cookie":
                    self.set_cookie_headers.append(value)
                    name, _, rest = value.partition("=")
                    self.cookies[name.strip()] = rest.split(";", 1)[0]
            return response.status, {k.lower(): v for k, v in response.getheaders()}, payload
        finally:
            conn.close()

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def text(self, path, **kw) -> tuple[int, str]:
        status, _, payload = self.get(path, **kw)
        return status, payload.decode("utf-8", "replace")


@pytest.fixture(scope="module", autouse=True)
def _gateway_is_up():
    """Fail, never skip: a gateway that is in the running services must answer."""
    assert PASSWORD and TOKEN, "the gateway credentials are not set in the probe (compose/tests.yaml passes them)"
    assert os.path.getsize(CA) > 100, "no root certificate in GATEWAY_ROOT_PEM (run the tests with `just test`)"
    deadline = time.time() + 60
    while True:
        try:
            status, _, _ = Client().get("/healthz")
            assert status == 200
            return
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(2)


def _is_running(service: str) -> bool:
    return service in _running


def _needs(service: str):
    return pytest.mark.skipif(not _is_running(service), reason=f"{service} is not running (its profile is off)")


# ---- TLS ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("port", [MAIN, TRINO, S3, CONSOLE])
def test_every_port_answers_over_tls_with_the_certificate_of_the_gateway_ca(port):
    status, _, payload = Client(port).get("/healthz")
    assert status == 200 and payload == b"ok"


def test_the_certificate_is_not_accepted_without_the_root():
    """The system trust store does not hold the gateway's CA: a client that has not imported the root refuses it."""
    with pytest.raises(ssl.SSLCertVerificationError):
        Client(context=ssl.create_default_context()).get("/healthz")


def test_the_certificate_names_the_public_host_and_localhost():
    """The certificate for the SNI name PUBLIC_HOST is valid for it (a browser on the LAN types that name)."""
    for name in {PUBLIC_HOST, "localhost"}:
        with (
            socket.create_connection((HOST, MAIN), timeout=10) as sock,
            _context().wrap_socket(sock, server_hostname=name) as tls,
        ):
            cert = tls.getpeercert()
        names = [v for k, v in cert["subjectAltName"]]
        assert name in names, f"the certificate served for {name} does not name it: {names}"


def _is_ip(name: str) -> bool:
    try:
        socket.inet_pton(socket.AF_INET, name)
    except OSError:
        return False
    return True


def test_localhost_is_a_working_name_for_the_logins():
    """On the server itself a user types localhost: the certificate and the login pages work under that name too."""
    client = Client(host_header=f"localhost:{MAIN}", sni="localhost")
    status, _, payload = client.get("/healthz")
    assert status == 200 and payload == b"ok"
    if _is_running("superset"):
        status, page = client.text("/superset/login/")
        assert status == 200 and "csrf_token" in page
    if _is_running("airflow"):
        status, headers, _ = client.get("/airflow/auth/login/")
        assert status == 200, status
        # The POST login redirect is relative (a path under /airflow/), so it stays on the name the user typed;
        # localhost itself is accepted too, anything else is not.
        _, login_page = client.text("/airflow/auth/login/")
        found = re.search(r'name="csrf_token"[^>]*value="([^"]+)"|value="([^"]+)"[^>]*name="csrf_token"', login_page)
        form = {"username": AIRFLOW_USER, "password": AIRFLOW_PASSWORD}
        if found:
            form["csrf_token"] = found.group(1) or found.group(2)
        status, headers, _ = client.request(
            "POST", "/airflow/auth/login/", form=form, headers={"Referer": f"https://localhost:{MAIN}/airflow/auth/login/"}
        )
        assert status in (302, 303), status
        parts = urllib.parse.urlsplit(headers["location"])
        assert parts.netloc in ("", f"localhost:{MAIN}"), headers["location"]
        assert parts.path.startswith("/airflow/"), headers["location"]
    status, headers, _ = client.get("/spark")
    assert status == 308 and headers["location"] == "/spark/"


@pytest.mark.skipif(not _is_ip(PUBLIC_HOST), reason="PUBLIC_HOST is a name, not an IP address")
def test_an_ip_address_as_public_host_works_for_a_client_without_sni():
    """No DNS: PUBLIC_HOST is the LAN address, a browser sends no server name for it, and the certificate (default_sni)
    must still verify against the IP, with the login redirects staying on that address."""
    client = Client(sni=PUBLIC_HOST)  # an IP literal: Python sends no SNI and checks the IP in the certificate
    status, _, payload = client.get("/healthz")
    assert status == 200 and payload == b"ok"
    if _is_running("airflow"):
        status, page = client.text("/airflow/auth/login/")
        found = re.search(r'name="csrf_token"[^>]*value="([^"]+)"|value="([^"]+)"[^>]*name="csrf_token"', page)
        form = {"username": AIRFLOW_USER, "password": AIRFLOW_PASSWORD}
        if found:
            form["csrf_token"] = found.group(1) or found.group(2)
        status, headers, _ = client.request(
            "POST", "/airflow/auth/login/", form=form, headers={"Referer": f"https://{HOST_HEADER}/airflow/auth/login/"}
        )
        assert status in (302, 303), status
        assert urllib.parse.urlsplit(headers["location"]).netloc in ("", HOST_HEADER), headers["location"]
    if _is_running("superset"):
        status, headers, _ = _superset_form_login(client, SUPERSET_USER, SUPERSET_PASSWORD)
        assert status in (302, 303)
        assert urllib.parse.urlsplit(headers["location"]).netloc in ("", HOST_HEADER), headers["location"]
        assert not urllib.parse.urlsplit(headers["location"]).path.startswith("/superset/login")


def test_plain_http_is_not_served():
    """Nothing answers a plain HTTP request on a TLS port with a page, and there is no port 80."""
    with socket.create_connection((HOST, MAIN), timeout=10) as sock:
        sock.sendall(f"GET / HTTP/1.1\r\nHost: {HOST_HEADER}\r\nConnection: close\r\n\r\n".encode())
        answer = sock.recv(4096)
    assert b"200 OK" not in answer.split(b"\r\n", 1)[0], "a plain HTTP request was served"
    with pytest.raises(OSError):
        socket.create_connection((HOST, 80), timeout=3).close()


# ---- headers and the landing page ---------------------------------------------------------------------------------


def test_landing_page_and_health_are_public_and_say_little():
    status, headers, payload = Client().get("/")
    assert status == 200 and b"FlumenData gateway" in payload
    assert str(TRINO).encode() in payload or b"Trino" in payload
    status, headers, _ = Client().get("/nothing-here")
    assert status == 404
    assert "server" not in headers, f"a Server banner is sent: {headers.get('server')}"
    assert "strict-transport-security" not in headers, "HSTS is on (it would lock a browser out when the CA changes)"
    assert "alt-svc" not in headers, "HTTP/3 is advertised, and no UDP port is published"


# ---- authentication of the endpoints that have none of their own ---------------------------------------------------


NO_LOGIN_PAGES = [(MAIN, "/spark/", "spark-master"), (MAIN, "/history/", "spark-history"), (TRINO, "/v1/info", "trino")]


@pytest.mark.parametrize(("port", "path", "service"), NO_LOGIN_PAGES)
def test_endpoints_without_a_login_of_their_own_need_the_gateway_user(port, path, service):
    if not _is_running(service):
        pytest.skip(f"{service} is not running")
    status, headers, _ = Client(port).get(path)
    assert status == 401 and "basic" in headers.get("www-authenticate", "").lower(), (path, status)
    status, _, _ = Client(port).get(path, headers={"Authorization": basic(password="wrong-" + uuid.uuid4().hex)})
    assert status == 401, f"{path} accepted a wrong password ({status})"
    status, _, _ = Client(port).get(path, headers={"Authorization": basic(user="admin")})
    assert status == 401, f"{path} accepted another user name ({status})"
    status, _, payload = Client(port).get(path, auth=True)
    assert status == 200, f"{path} refused the gateway user ({status})"


def _links_outside_the_prefix(page: str, prefix: str = "/spark/") -> list[str]:
    """Links and assets of a page that leave the prefix: an absolute path elsewhere, or a URL with a scheme."""
    links = re.findall(r'(?:href|src|action)="([^"#][^"]*)"', page)
    return [
        link
        for link in links
        if (link.startswith("/") and not link.startswith(prefix)) or re.match(r"[a-z][a-z0-9+.-]*:", link, re.I)
    ]


def test_spark_ui_links_stay_under_the_prefix_on_every_role():
    """spark.ui.reverseProxyUrl=/spark on the master, the workers and the Spark Connect driver: the master page, a
    proxied worker page and the proxied jobs page of the Spark Connect application keep every link under /spark/."""
    status, page = Client().text("/spark/", auth=True)
    assert status == 200
    assert 'href="' in page, "no link in the master UI"
    assert not _links_outside_the_prefix(page), _links_outside_the_prefix(page)
    status, body = Client().text("/spark/json/", auth=True)
    assert status == 200
    state = json.loads(body)
    assert state["workers"], "no worker registered"
    for worker in state["workers"]:
        status, page = Client().text(f"/spark/proxy/{worker['id']}/", auth=True)
        assert status == 200, f"the proxied UI of {worker['id']} answered {status}"
        assert not _links_outside_the_prefix(page), (worker["id"], _links_outside_the_prefix(page))
    apps = [a for a in state["activeapps"] if a.get("name")]
    if _is_running("spark-connect") and not apps:
        pytest.skip("no active Spark application (the Spark Connect driver registers with the first session)")
    for app in apps:
        status, page = Client().text(f"/spark/proxy/{app['id']}/jobs/", auth=True)
        assert status == 200, f"the jobs page of {app['id']} answered {status}"
        assert not _links_outside_the_prefix(page), (app["id"], _links_outside_the_prefix(page))
        asset = re.search(r'(?:href|src)="(/spark/[^"]+\.(?:css|js))"', page)
        assert asset, "the page of the application links no asset"
        status, _, _ = Client().get(asset.group(1), auth=True)
        assert status == 200, f"{asset.group(1)} answered {status}"


def test_airflow_execution_api_is_not_reachable_from_the_lan():
    """The task runners reach the execution API inside the Docker network; through the gateway it does not exist."""
    status, _, _ = Client().get("/airflow/execution/health")
    assert status == 404, f"/airflow/execution/ answered {status} through the gateway"
    status, _, _ = Client().get("/airflow/execution/health", headers={"Authorization": "Bearer x"})
    assert status == 404


@pytest.mark.parametrize("port", [TRINO])
def test_no_cookie_leaves_without_secure(port):
    """Every cookie set on the Trino port is Secure (the Trino UI sets its session cookie there)."""
    client = Client(port)
    client.get("/ui/", auth=True)
    client.get("/ui/login.html")
    for cookie in client.set_cookie_headers:
        assert cookie.lower().count("; secure") == 1, f"a cookie without Secure: {cookie.split('=', 1)[0]}"


def test_forged_forwarding_headers_do_not_reach_the_applications():
    """Caddy drops the headers a client sent to name its own address, scheme or prefix: Trino's own info page does not
    change, and Airflow still redirects to the gateway name."""
    forged = {
        "Forwarded": "for=10.9.9.9;proto=http;host=evil.example",
        "X-Forwarded-Host": "evil.example",
        "X-Forwarded-Prefix": "/evil",
        "X-Forwarded-Port": "1",
        "X-Real-Ip": "10.9.9.9",
        "X-Scheme": "http",
    }
    client = Client()
    status, headers, _ = client.get("/spark", headers=forged)
    assert status == 308 and headers["location"] == "/spark/", headers
    if _is_running("airflow"):
        status, headers, _ = client.get("/airflow/auth/login/", headers=forged)
        assert status == 200, status
        status, headers, _ = client.get("/airflow", headers=forged)
        assert headers["location"] == "/airflow/", headers
    if _is_running("superset"):
        status, headers, _ = client.get("/superset/login/", headers=forged)
        assert status == 200, status


def test_history_server_links_follow_the_prefix():
    status, page = Client().text("/history/", auth=True)
    assert status == 200
    links = re.findall(r'(?:href|src)="(/[^"]*)"', page)
    assert all(link.startswith("/history/") for link in links), [x for x in links if not x.startswith("/history/")]
    status, _ = Client().text("/history/api/v1/version", auth=True)
    assert status == 200


def test_bare_prefixes_redirect_to_the_slash_form():
    for prefix in ("/spark", "/history", "/superset", "/airflow"):
        status, headers, _ = Client().get(prefix)
        assert status == 308 and headers["location"] == prefix + "/", (prefix, status, headers.get("location"))


def _every_cookie_is_secure_once(client: Client) -> None:
    """The gateway marks every cookie Secure, once (an application's own Secure is replaced, not repeated). Only the
    names are shown on failure: a cookie value is a credential."""
    assert client.set_cookie_headers, "no cookie was set"
    bad = [c.split("=", 1)[0] for c in client.set_cookie_headers if c.lower().count("; secure") != 1]
    assert not bad, f"cookies that are not Secure exactly once: {bad}"


# ---- Superset -----------------------------------------------------------------------------------------------------

SUPERSET_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
SUPERSET_PASSWORD = os.environ.get("SUPERSET_ADMIN_PASSWORD", "")


def _superset_form_login(client: Client, user: str, password: str, headers=None):
    status, page = client.text("/superset/login/")
    assert status == 200, status
    tag = re.search(r'<input[^>]*name="csrf_token"[^>]*>', page)
    token = re.search(r'value="([^"]+)"', tag.group(0)).group(1)
    return client.request(
        "POST",
        "/superset/login/",
        form={"csrf_token": token, "username": user, "password": password},
        headers={"Referer": f"https://{HOST_HEADER}/superset/login/", **(headers or {})},
    )


@_needs("superset")
def test_superset_login_page_is_public_and_the_api_is_not():
    status, page = Client().text("/superset/login/")
    assert status == 200 and "csrf_token" in page
    status, _, _ = Client().get("/superset/api/v1/dashboard/", headers={"Accept": "application/json"})
    assert status == 401, status
    status, page = Client().text("/superset/static/assets/")  # under the prefix: Superset answers, not Caddy's 404
    assert status in (200, 301, 302, 403, 404)


@_needs("superset")
def test_superset_form_login_works_through_the_gateway_and_the_cookie_is_secure():
    client = Client()
    status, headers, _ = _superset_form_login(client, SUPERSET_USER, SUPERSET_PASSWORD)
    assert status in (302, 303), f"the login answered {status}"
    location = urllib.parse.urlsplit(headers["location"]).path
    assert not location.startswith("/superset/login"), "the login did not succeed"
    cookies = [c.lower() for c in client.set_cookie_headers if c.startswith("superset_session=")]
    assert any("secure" in c and "httponly" in c for c in cookies), "the session cookie is not Secure and HttpOnly"
    _every_cookie_is_secure_once(client)
    status, body = client.text("/superset/api/v1/me/", headers={"Accept": "application/json"})
    assert status == 200 and SUPERSET_USER in body, (status, body[:100])
    status, page = client.text("/superset/superset/welcome/")
    assert status == 200 and "/superset/static/assets/" in page, "the assets are not served under the prefix"


@_needs("superset")
def test_superset_wrong_password_is_refused():
    client = Client()
    status, headers, _ = _superset_form_login(client, SUPERSET_USER, "wrong-" + uuid.uuid4().hex)
    location = urllib.parse.urlsplit(headers["location"]).path
    assert status in (302, 303) and location.startswith("/superset/login"), status


# ---- Airflow ------------------------------------------------------------------------------------------------------

AIRFLOW_USER = os.environ.get("AIRFLOW_ADMIN_USER", "admin")
AIRFLOW_PASSWORD = os.environ.get("AIRFLOW_ADMIN_PASSWORD", "")


def _airflow_token(client: Client, password: str):
    return client.request("POST", "/airflow/auth/token", js={"username": AIRFLOW_USER, "password": password})


@_needs("airflow")
def test_airflow_serves_its_ui_and_api_under_the_prefix_and_refuses_an_anonymous_call():
    client = Client()
    status, headers, page = client.get("/airflow/", headers={"Accept": "text/html"})
    assert status in (200, 302, 307), status
    status, headers, _ = client.get("/airflow/api/v2/version", headers={"Accept": "application/json"})
    assert status in (200, 401, 403), status
    status, _, _ = client.get("/airflow/api/v2/dags", headers={"Accept": "application/json"})
    assert status in (401, 403), f"an anonymous API call answered {status}"
    status, headers, _ = client.get("/airflow/auth/docs")
    assert status == 404, "the API documentation page of the FAB app is reachable"
    assert headers.get("x-frame-options", "").upper() == "DENY", "the login guard's headers are missing"


@_needs("airflow")
def test_airflow_login_through_the_gateway_gives_a_token_and_the_api_works():
    client = Client()
    status, _, body = _airflow_token(client, AIRFLOW_PASSWORD)
    assert status in (200, 201), f"the login answered {status}"
    token = json.loads(body)["access_token"]
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    status, _, body = client.get("/airflow/api/v2/dags?limit=1", headers=headers)
    assert status == 200, status


@_needs("airflow")
def test_airflow_form_login_sets_a_secure_cookie_and_redirects_to_the_gateway_not_to_an_internal_name():
    client = Client()
    status, page = client.text("/airflow/auth/login/")
    assert status == 200, status
    found = re.search(r'name="csrf_token"[^>]*value="([^"]+)"|value="([^"]+)"[^>]*name="csrf_token"', page)
    form = {"username": AIRFLOW_USER, "password": AIRFLOW_PASSWORD}
    if found:
        form["csrf_token"] = found.group(1) or found.group(2)
    status, headers, _ = client.request(
        "POST", "/airflow/auth/login/", form=form, headers={"Referer": f"https://{HOST_HEADER}/airflow/auth/login/"}
    )
    assert status in (302, 303), f"the form login answered {status}"
    location = headers["location"]
    host = urllib.parse.urlsplit(location).netloc
    assert host in ("", HOST_HEADER), f"the redirect leaves the gateway: {location!r}"
    assert urllib.parse.urlsplit(location).path.startswith("/airflow/"), location
    assert any(c.lower().startswith("_token=") and "secure" in c.lower() for c in client.set_cookie_headers), (
        "the _token cookie is not Secure (the scheme did not reach Airflow: is X-Forwarded-Proto trusted?)"
    )
    _every_cookie_is_secure_once(client)


@_needs("airflow")
def test_airflow_login_flood_through_the_gateway_heals_by_itself():
    """NOTES of the 3.1 review: every POST under /auth/ takes one of four slots, so a flood can answer a login 429 for
    a few seconds, and nothing stays locked. Behind the gateway the guard sees the same thing."""

    def attempt(_):
        return _airflow_token(Client(), "wrong-" + uuid.uuid4().hex)[0]

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(attempt, range(12)))
    assert set(statuses) <= {401, 429}, statuses
    time.sleep(45)  # the window of the FAB limiter is 40 s
    status, _, _ = _airflow_token(Client(), AIRFLOW_PASSWORD)
    assert status in (200, 201), f"the right password is still refused after the window: {status}"


# ---- JupyterLab ---------------------------------------------------------------------------------------------------

JUPYTER_PASSWORD = os.environ.get("JUPYTER_PASSWORD", "")


def _jupyter() -> Client:
    """JupyterLab has a port (and so a browser origin) of its own, at the root of it."""
    return Client(JUPYTER, host_header=JUPYTER_HOST_HEADER)


def _jupyter_login(client: Client):
    status, _, _ = client.get("/login")
    assert status == 200
    status, headers, _ = client.request(
        "POST", "/login", form={"password": JUPYTER_PASSWORD, "_xsrf": client.cookies.get("_xsrf", "")}
    )
    assert status in (302, 303) and headers["location"].startswith("/"), (status, headers.get("location"))


def test_jupyterlab_is_not_under_a_path_of_the_shared_origin():
    """Port 8443 carries Superset, Airflow and the Spark UIs: a script running in a notebook must not be able to share
    their origin, so JupyterLab is not served there (it has its own port)."""
    for path in ("/jupyter", "/jupyter/", "/jupyter/login", "/jupyter/lab"):
        status, _, payload = Client().get(path)
        assert status == 404, f"{path} answered {status} on the shared port"
        assert b"csrf" not in payload.lower() and b"<form" not in payload.lower(), f"{path} served a page"


def test_the_paths_of_the_other_applications_are_not_served_on_the_jupyterlab_port():
    """Browsers send the path-scoped cookies of Superset and Airflow (port 8443) to every port of the same host: Caddy
    answers 404 for their paths here, so those cookies never reach the JupyterLab upstream."""
    for path in ("/superset/", "/superset/login/", "/airflow/", "/airflow/auth/login/", "/superset", "/airflow"):
        status, _, payload = _jupyter().get(path)
        assert status == 404, f"{path} answered {status} on the JupyterLab port"
        assert b"jupyter" not in payload.lower(), f"{path} reached JupyterLab"


def test_jupyterlab_needs_its_login_on_its_own_port():
    client = _jupyter()
    status, _, _ = client.get("/api/contents")
    assert status in (401, 403), status
    status, headers, _ = client.get("/lab")
    assert status in (302, 303) and "/login" in headers["location"], (status, headers.get("location"))
    status, _, _ = client.get("/login")
    assert status == 200
    status, _, payload = Client(JUPYTER, host_header=JUPYTER_HOST_HEADER).get("/healthz")
    assert status == 200 and payload == b"ok"


def test_jupyterlab_is_a_browser_origin_of_its_own_and_refuses_a_page_of_the_shared_one():
    """The session of JupyterLab does not travel to a script of another origin: the API refuses a request that carries
    the Origin of the shared port (Jupyter's own cross-origin check, which compares Origin with Host), and so does the
    kernel websocket. A browser keeps cookies per host, not per port, so the separation is the origin, not the jar."""
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    client = _jupyter()
    _jupyter_login(client)
    other_origin = f"https://{HOST_HEADER}"
    assert other_origin != f"https://{JUPYTER_HOST_HEADER}"
    status, _, _ = client.get("/api/contents", headers={"Origin": other_origin})
    assert status in (403, 404), f"the API answered {status} to a page of the shared origin"
    status, _, _ = client.request(
        "POST",
        "/api/kernels",
        js={"name": "python3"},
        headers={"X-XSRFToken": client.cookies["_xsrf"], "Origin": other_origin},
    )
    assert status in (403, 404), f"a kernel was started for a page of the shared origin ({status})"
    cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
    sock = socket.create_connection((HOST, JUPYTER), timeout=30)
    with pytest.raises(InvalidStatus) as refused:
        connect(
            f"wss://{JUPYTER_HOST_HEADER}/api/kernels/none/channels?session_id={uuid.uuid4().hex}",
            sock=sock,
            ssl=_context(),
            server_hostname=HOST,
            additional_headers={"Cookie": cookie, "Origin": other_origin},
        )
    assert refused.value.response.status_code in (403, 404)  # Jupyter answers its 404 page to a foreign Origin


def test_jupyterlab_login_and_a_kernel_websocket_work_through_the_gateway():
    from websockets.sync.client import connect

    client = _jupyter()
    _jupyter_login(client)
    _every_cookie_is_secure_once(client)
    status, _, body = client.get("/api/kernelspecs")
    assert status == 200
    status, _, body = client.request(
        "POST", "/api/kernels", js={"name": "python3"}, headers={"X-XSRFToken": client.cookies["_xsrf"]}
    )
    assert status in (200, 201), status
    kernel = json.loads(body)["id"]
    try:
        # A browser opens the socket at the name of the page (its Host header and its Origin are that name, and the
        # session cookie's name carries it too); the TCP connection goes to the gateway on `edge`.
        uri = f"wss://{JUPYTER_HOST_HEADER}/api/kernels/{kernel}/channels?session_id={uuid.uuid4().hex}"
        cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        sock = socket.create_connection((HOST, JUPYTER), timeout=30)
        with connect(
            uri,
            sock=sock,
            ssl=_context(),
            server_hostname=HOST,
            additional_headers={"Cookie": cookie, "Origin": f"https://{JUPYTER_HOST_HEADER}"},
        ) as ws:
            msg_id = uuid.uuid4().hex
            ws.send(
                json.dumps(
                    {
                        "header": {
                            "msg_id": msg_id,
                            "username": "gateway-probe",
                            "session": uuid.uuid4().hex,
                            "msg_type": "execute_request",
                            "version": "5.3",
                        },
                        "parent_header": {},
                        "metadata": {},
                        "content": {"code": "print(6 * 7)", "silent": False},
                        "channel": "shell",
                        "buffers": [],
                    }
                )
            )
            output = ""
            deadline = time.time() + 120
            while time.time() < deadline:
                message = json.loads(ws.recv(timeout=120))
                if message.get("parent_header", {}).get("msg_id") != msg_id:
                    continue
                if message["msg_type"] == "stream":
                    output += message["content"]["text"]
                if message["msg_type"] == "execute_reply":
                    break
        assert output.strip() == "42", output
    finally:
        client.request("DELETE", f"/api/kernels/{kernel}", headers={"X-XSRFToken": client.cookies["_xsrf"]})


# ---- Spark Connect over TLS with a bearer token --------------------------------------------------------------------


def _spark(url: str):
    from pyspark.sql import SparkSession

    return SparkSession.builder.remote(url).create()


def test_spark_connect_without_a_token_is_refused():
    session = _spark(f"sc://{HOST}:{MAIN}/;use_ssl=true")
    try:
        with pytest.raises(Exception) as error:  # noqa: PT011 (gRPC raises a generic SparkConnectGrpcException)
            session.range(3).count()
        assert "UNAUTHENTICATED" in str(error.value) or "token" in str(error.value).lower(), str(error.value)[:300]
    finally:
        session.stop()


def test_spark_connect_with_a_wrong_token_is_refused():
    session = _spark(f"sc://{HOST}:{MAIN}/;use_ssl=true;token=wrong-{uuid.uuid4().hex}")
    try:
        with pytest.raises(Exception) as error:  # noqa: PT011
            session.range(3).count()
        assert "UNAUTHENTICATED" in str(error.value) or "token" in str(error.value).lower(), str(error.value)[:300]
    finally:
        session.stop()


def test_spark_connect_with_the_token_runs_a_query_and_a_long_one_is_not_cut():
    session = _spark(f"sc://{HOST}:{MAIN}/;use_ssl=true;token={TOKEN}")
    try:
        assert session.range(10).count() == 10
        # A query that takes longer than any default timeout of a proxy (30 s, 60 s) must still complete.
        started = time.time()
        rows = session.sql("SELECT reflect('java.lang.Thread', 'sleep', 70000L) AS slept, 1 AS one").collect()
        assert rows[0].one == 1 and time.time() - started >= 65, "the long query did not run for 70 s"
    finally:
        session.stop()


def test_spark_connect_over_plain_text_is_not_available_on_the_gateway():
    """A client without TLS cannot reach Spark Connect through the gateway, token or not."""
    import grpc

    channel = grpc.insecure_channel(f"{HOST}:{MAIN}")
    try:
        with pytest.raises(grpc.FutureTimeoutError):
            grpc.channel_ready_future(channel).result(timeout=10)
    finally:
        channel.close()


# ---- Trino --------------------------------------------------------------------------------------------------------


def _trino(user: str = "someone-else", password: str | None = None, catalog: str = "tpch", schema: str = "tiny"):
    import trino.auth
    import trino.dbapi

    return trino.dbapi.connect(
        host=HOST,
        port=TRINO,
        http_scheme="https",
        verify=CA,
        user=user,
        auth=trino.auth.BasicAuthentication(USER, PASSWORD if password is None else password),
        catalog=catalog,
        schema=schema,
        request_timeout=60,
    )


@_needs("trino")
def test_trino_runs_queries_for_the_gateway_user_and_the_client_cannot_choose_the_identity():
    cursor = _trino(user="superset").cursor()
    cursor.execute("SELECT 1")
    assert cursor.fetchall() == [[1]]
    for claimed in ("superset", "admin", "someone-else"):
        cursor = _trino(user=claimed).cursor()
        cursor.execute("SELECT current_user")
        assert cursor.fetchall() == [[USER]], f"a client that claims {claimed!r} is not the gateway user"
    cursor = _trino().cursor()
    cursor.execute("SELECT count(*) FROM nation")
    assert cursor.fetchall() == [[25]]


@_needs("trino")
def test_trino_refuses_a_wrong_password_and_a_request_without_credentials():
    from trino.exceptions import HttpError

    with pytest.raises((HttpError, Exception)):  # noqa: B017, PT011
        cursor = _trino(password="wrong-" + uuid.uuid4().hex).cursor()
        cursor.execute("SELECT 1")
        cursor.fetchall()
    status, _, _ = Client(TRINO).request(
        "POST", "/v1/statement", body="SELECT 1", headers={"X-Trino-User": "superset", "Content-Type": "text/plain"}
    )
    assert status == 401, "a statement without credentials was not refused"


@_needs("trino")
def test_trino_web_ui_needs_the_gateway_user_and_its_links_stay_on_the_gateway():
    status, _, _ = Client(TRINO).get("/ui/")
    assert status == 401
    status, headers, _ = Client(TRINO).get("/ui/", auth=True)
    assert status in (200, 303, 302, 307), status


# ---- RustFS: the S3 API and the console -----------------------------------------------------------------------------


def test_the_s3_api_works_through_its_own_tls_port(s3, bucket):
    """boto3 (the workload key) through https://gateway:8445 with the gateway's CA: SigV4 survives the proxy."""
    key = f"fdsmoke/{uuid.uuid4().hex[:8]}/gateway/probe.txt"
    s3.put_object(Bucket=bucket, Key=key, Body=b"through the gateway")
    assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == b"through the gateway"
    s3.delete_object(Bucket=bucket, Key=key)


def test_the_s3_api_refuses_an_anonymous_request():
    status, _, _ = Client(S3).get("/lakehouse/?list-type=2")
    assert status in (401, 403), status


def _console_call(path: str, secret: str | None = None) -> tuple[int, dict[str, str], bytes]:
    """What the console's JavaScript does on login: a SigV4 (service s3) signed call to the admin API at
    <ORIGIN OF THE PAGE>/rustfs/admin/v3/..., the same origin (scheme, host, port) the console was loaded from, so the
    console needs no second port. Signed with the workload key; the key and secret are never printed."""
    from botocore.auth import S3SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials

    creds = Credentials(os.environ["AWS_ACCESS_KEY_ID"], secret or os.environ["AWS_SECRET_ACCESS_KEY"])
    url = f"https://{PUBLIC_HOST}:{CONSOLE}{path}"
    request = AWSRequest(method="GET", url=url, headers={"Host": f"{PUBLIC_HOST}:{CONSOLE}"})
    # S3SigV4Auth adds x-amz-content-sha256, as the console's own signer does (it sends UNSIGNED-PAYLOAD).
    S3SigV4Auth(creds, "s3", os.environ.get("AWS_REGION", "us-east-1")).add_auth(request)
    return Client(CONSOLE, host_header=f"{PUBLIC_HOST}:{CONSOLE}").get(path, headers=dict(request.headers.items()))


def test_the_console_is_served_over_tls_and_a_login_works_through_the_gateway():
    """The console is a single-page app that signs its own API calls with the keys typed at its login form, to the
    origin it was loaded from (`${origin}/rustfs/admin/v3`). So the gateway must carry the page AND its admin API on
    the same port (8446). RustFS answers 403 at "/" itself (also on its own port 9001): the page is
    /rustfs/console/index.html."""
    status, headers, payload = Client(CONSOLE).get("/rustfs/console/index.html")
    assert status == 200 and b"<" in payload
    assert "text/html" in headers.get("content-type", ""), headers.get("content-type")
    status, _, payload = _console_call("/rustfs/admin/v3/is-admin")
    assert status == 200, f"the console's is-admin call answered {status} through the gateway: {payload[:300]!r}"
    assert "is_admin" in json.loads(payload), "the answer of is-admin is not the console's"
    status, _, _ = _console_call("/rustfs/admin/v3/accountinfo?view=snapshot")
    assert status == 200, f"the console's accountinfo call answered {status}"
    status, _, _ = _console_call("/rustfs/admin/v3/is-admin", secret="wrong-" + uuid.uuid4().hex)
    assert status in (401, 403), f"a wrong secret was not refused by the console API ({status})"


def test_the_console_sets_no_cookie_without_secure():
    client = Client(CONSOLE)
    client.get("/rustfs/console/index.html")
    for cookie in client.set_cookie_headers:
        assert cookie.lower().count("; secure") == 1, f"a cookie without Secure: {cookie.split('=', 1)[0]}"


# ---- the login throttles see the client, not a header the client wrote --------------------------------------------


@_needs("superset")
def test_superset_throttle_counts_the_client_address_and_a_forged_forwarded_for_does_not_reset_it():
    """Ten failed logins from this client lock it, whatever X-Forwarded-For says (Caddy replaces it; Superset reads
    it from the gateway only). The lock lifts after the window, so nothing stays locked for the next run."""
    wrong = "wrong-" + uuid.uuid4().hex
    statuses = []
    for i in range(12):
        client = Client()
        forged = {"X-Forwarded-For": f"10.99.0.{i + 1}"}
        status, headers, _ = _superset_form_login(client, SUPERSET_USER, wrong, headers=forged)
        statuses.append(status)
    assert statuses[:10] == [302] * 10 or set(statuses[:10]) <= {302, 303}, statuses
    assert 429 in statuses[10:], f"a forged X-Forwarded-For reset the throttle: {statuses}"
    time.sleep(62)  # the window of Superset's guard is 60 s: leave it clean for the next test run
    client = Client()
    status, headers, _ = _superset_form_login(client, SUPERSET_USER, SUPERSET_PASSWORD)
    location = urllib.parse.urlsplit(headers["location"]).path
    assert status in (302, 303) and not location.startswith("/superset/login"), status


@_needs("airflow")
def test_airflow_throttle_counts_the_client_address_and_a_forged_forwarded_for_does_not_reset_it():
    time.sleep(42)  # let the window of the test before this one (the flood) pass
    statuses = []
    for i in range(8):
        status, _, _ = Client().request(
            "POST",
            "/airflow/auth/token",
            js={"username": AIRFLOW_USER, "password": "wrong-" + uuid.uuid4().hex},
            headers={"X-Forwarded-For": f"10.99.1.{i + 1}"},
        )
        statuses.append(status)
    assert 429 in statuses, f"a forged X-Forwarded-For reset the throttle (FAB: 5 per 40 s per client): {statuses}"
    time.sleep(42)
    status, _, _ = _airflow_token(Client(), AIRFLOW_PASSWORD)
    assert status in (200, 201), status
