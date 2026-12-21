"""JupyterLab (task 2.1): authentication, and the flow of a non-browser client.

The server is reached from the client network, the way another container or the VS Code
Jupyter extension ("existing Jupyter server") reaches it: JUPYTER_URL, default
http://jupyterlab:8888. The module fails (it does not skip) when the server does not answer:
JupyterLab is part of the core stack.

* No password, no access: the login page is public, everything else needs the session cookie
  that a password login sets; there is no token login; a wrong password does not log in.
* The VS Code flow, step by step: log in (GET /login for the `_xsrf` cookie, POST the
  password), list the kernelspecs, start a kernel, run code over the kernel websocket (the
  client has no Origin header, as VS Code has none), read the output, shut the kernel down.
  A browser page of another origin must be refused on the same websocket.
* The kernel has what a notebook needs (Python and pyspark-client of the client versions, a
  Spark Connect session that answers) and does not have the login password in its environment.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pyspark
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

BASE = os.environ.get("JUPYTER_URL", "http://jupyterlab:8888").rstrip("/")
PASSWORD = os.environ.get("JUPYTER_PASSWORD", "")


def _reachable() -> bool:
    parsed = urllib.parse.urlparse(BASE)
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 80), timeout=3):
            return True
    except OSError:
        return False


@pytest.fixture(autouse=True, scope="module")
def jupyterlab_is_up():
    """Fail, never skip: a stack without JupyterLab is a broken stack (run `just up` first)."""
    assert _reachable(), f"JupyterLab does not answer at {BASE} (is it up? is JUPYTER_URL right?)"


class Client:
    """A minimal HTTP client with a cookie jar, like the one inside the VS Code extension."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def cookie(self, name: str) -> str:
        return next((c.value for c in self.jar if c.name == name), "")

    def cookie_header(self) -> str:
        return "; ".join(f"{c.name}={c.value}" for c in self.jar)

    def request(self, method, path, *, data=None, headers=None):
        """(status, final url, body bytes); HTTP errors are returned, not raised."""
        headers = dict(headers or {})
        body = None
        if isinstance(data, dict) and headers.get("Content-Type") == "application/json":
            body = json.dumps(data).encode()
        elif isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode()
        req = urllib.request.Request(BASE + path, data=body, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=30) as response:
                return response.status, response.url, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.url, error.read()

    def login(self, password: str):
        self.request("GET", "/login")  # sets the _xsrf cookie
        return self.request("POST", "/login", data={"password": password, "_xsrf": self.cookie("_xsrf")})

    def api(self, method, path, data=None):
        headers = {"X-XSRFToken": self.cookie("_xsrf")}
        if data is not None:
            headers["Content-Type"] = "application/json"
        status, _, body = self.request(method, path, data=data, headers=headers)
        return status, (json.loads(body) if body else None)


@pytest.fixture(scope="module")
def password():
    assert PASSWORD, "JUPYTER_PASSWORD is not set in the tests container (compose/tests.yaml passes it)"
    return PASSWORD


@pytest.fixture
def session(password):
    client = Client()
    status, url, _ = client.login(password)
    assert status == 200 and "/login" not in url, f"the password login failed (status {status}, ended at {url})"
    return client


# ---- no password, no access ------------------------------------------------------------


def test_login_page_is_public_and_the_lab_redirects_to_it():
    status, _, body = Client().request("GET", "/login")
    assert status == 200 and b"password" in body.lower()
    status, url, _ = Client().request("GET", "/lab")  # the redirect is followed
    assert status == 200 and "/login" in url, f"/lab without a session ended at {url}"


API_PATHS = ["/api/status", "/api/contents", "/api/kernelspecs", "/api/sessions", "/api/terminals"]


@pytest.mark.parametrize("path", API_PATHS)
def test_api_needs_a_session(path):
    status, _, _ = Client().request("GET", path)
    assert status in (401, 403), f"{path} answered {status} without credentials"


# Handlers that the server extensions add (jupyterlab-git, nbdime): they must sit behind the
# same login as the core API, not open (`allow_unauthenticated_access = False`).
EXTENSION_PATHS = [
    "/git/config",  # jupyterlab-git: GitConfigHandler
    "/git/settings",  # jupyterlab-git: GitSettingsHandler
    "/nbdime/api/isgit",  # nbdime: IsGitHandler
]
# The three nbdime pages redirect an anonymous browser to the login page (like /lab).
NBDIME_PAGES = ["/nbdime/difftool", "/nbdime/git-difftool", "/nbdime/checkpoint-difftool"]


@pytest.mark.parametrize("path", EXTENSION_PATHS)
def test_extension_handlers_need_a_session(path):
    status, _, _ = Client().request("GET", path)
    assert status in (401, 403), f"{path} answered {status} without credentials"


def test_extension_handlers_exist_for_a_logged_in_user(session):
    """The paths above are real: with a session they are not 404 (else the probes prove nothing)."""
    missing = [p for p in EXTENSION_PATHS if session.request("GET", p)[0] == 404]
    assert not missing, f"{missing} do not exist in the installed extensions; fix EXTENSION_PATHS"


@pytest.mark.parametrize("path", NBDIME_PAGES)
def test_nbdime_pages_need_a_session(path):
    """An anonymous request ends at the login page (the redirect is followed), never at nbdime."""
    status, url, _ = Client().request("GET", path)
    assert status == 200 and urllib.parse.urlparse(url).path == "/login", f"{path} without a session ended at {url}"
    post_status = Client().request("POST", "/nbdime/api/diff", data={}, headers={"Content-Type": "application/json"})[0]
    assert post_status in (401, 403)


def test_login_and_static_files_stay_public():
    assert Client().request("GET", "/login")[0] == 200
    assert Client().request("GET", "/static/favicons/favicon.ico")[0] not in (401, 403)


def test_there_is_no_token_login():
    for headers, query in (({"Authorization": "token abc"}, ""), ({}, "?token=abc"), ({}, "?token=")):
        status, _, _ = Client().request("GET", "/api/status" + query, headers=headers)
        assert status in (401, 403), f"a token ({headers or query}) was accepted: {status}"


def test_a_wrong_password_does_not_log_in(password):
    client = Client()
    status, url, _ = client.login(password + "-wrong")
    assert "/login" in url or status in (401, 403)
    assert client.request("GET", "/api/status")[0] in (401, 403)


def test_password_login_gives_access(session):
    status, info = session.api("GET", "/api/status")
    assert status == 200 and "started" in info


# ---- the VS Code flow ---------------------------------------------------------------------


def channels_url(kernel_id: str) -> str:
    return BASE.replace("http://", "ws://", 1) + f"/api/kernels/{kernel_id}/channels?session_id={uuid.uuid4().hex}"


def execute(ws, code: str, timeout: float = 240.0) -> tuple[str, str]:
    """Send an execute_request on the shell channel; return (stdout, status) of the reply."""
    msg_id = uuid.uuid4().hex
    ws.send(
        json.dumps(
            {
                "header": {
                    "msg_id": msg_id,
                    "username": "flumendata-test",
                    "session": uuid.uuid4().hex,
                    "msg_type": "execute_request",
                    "version": "5.3",
                },
                "parent_header": {},
                "metadata": {},
                "content": {"code": code, "silent": False, "store_history": False, "allow_stdin": False},
                "channel": "shell",
                "buffers": [],
            }
        )
    )
    out, errors, status = [], [], None
    idle = False
    while not (idle and status):
        message = json.loads(ws.recv(timeout=timeout))
        if message.get("parent_header", {}).get("msg_id") != msg_id:
            continue
        kind = message["header"]["msg_type"]
        if kind == "stream" and message["content"]["name"] == "stdout":
            out.append(message["content"]["text"])
        elif kind == "error":
            errors.append("\n".join(message["content"]["traceback"]))
        elif kind == "execute_reply":
            status = message["content"]["status"]
        elif kind == "status" and message["content"]["execution_state"] == "idle":
            idle = True
    assert not errors, "\n".join(errors)
    return "".join(out), status


def test_vscode_flow_runs_code_on_the_kernel(session):
    # 1. the kernelspecs the extension lists
    status, specs = session.api("GET", "/api/kernelspecs")
    assert status == 200 and "python3" in specs["kernelspecs"], specs
    # 2. start a kernel
    status, kernel = session.api("POST", "/api/kernels", {"name": "python3"})
    assert status == 201, kernel
    kernel_id = kernel["id"]
    try:
        # 3. run code over the websocket: no Origin header (VS Code is not a browser), the login cookie
        url = channels_url(kernel_id)
        with connect(url, additional_headers={"Cookie": session.cookie_header()}, open_timeout=30) as ws:
            out, status = execute(
                ws,
                "import os, sys, pyspark\n"
                "from pyspark.sql import SparkSession\n"
                "spark = SparkSession.builder.getOrCreate()\n"
                "total = spark.range(10).selectExpr('sum(id)').collect()[0][0]\n"
                "print(pyspark.__version__, sys.version_info[:2], total, 'JUPYTER_PASSWORD' in os.environ)\n",
            )
        assert status == "ok"
        expected = f"{pyspark.__version__} {sys.version_info[:2]} 45 False"
        assert out.strip() == expected, out
    finally:
        # 4. shut the kernel down
        assert session.api("DELETE", f"/api/kernels/{kernel_id}")[0] == 204
    assert session.api("GET", "/api/kernels")[0] == 200
    assert kernel_id not in [k["id"] for k in session.api("GET", "/api/kernels")[1]]


def test_a_page_from_another_origin_cannot_use_the_websocket(session):
    """A browser tab on another site sends its Origin header: the websocket refuses it, even with the cookie."""
    status, kernel = session.api("POST", "/api/kernels", {"name": "python3"})
    assert status == 201
    try:
        url = channels_url(kernel["id"])
        headers = {"Cookie": session.cookie_header()}
        with pytest.raises(InvalidStatus) as refused:
            connect(url, additional_headers=headers, origin="http://evil.example", open_timeout=30)
        assert refused.value.response.status_code == 403
    finally:
        session.api("DELETE", f"/api/kernels/{kernel['id']}")


def test_post_without_the_xsrf_token_is_refused(session):
    json_header = {"Content-Type": "application/json"}
    status, _, _ = session.request("POST", "/api/kernels", data={"name": "python3"}, headers=json_header)
    assert status == 403
