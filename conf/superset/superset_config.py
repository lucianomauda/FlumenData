"""Superset configuration of FlumenData (profile `bi`), mounted read-only at
/app/pythonpath/superset_config.py (Superset imports `superset_config` from PYTHONPATH on top of its
own defaults). Static: every secret comes from the environment (compose/bi.yaml, from .env), nothing
is written here. Only settings that differ from Superset's defaults are set, each with its reason.
"""

import hashlib
import hmac
import ipaddress
import os
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from urllib.parse import quote_plus, urlsplit

# ---- secrets and the metadata database -----------------------------------------------------------

# Signs the session cookies and encrypts the passwords of database connections stored in Superset.
# From .env (`just init` generates 32 random bytes). Superset refuses to start with its well-known
# default key in production, and a missing variable stops this file with a KeyError, on purpose.
SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]

# Superset's own metadata (users, dashboards, charts, datasets, connections) lives in the `superset`
# database of the stack's PostgreSQL, created with its own role by postgres-init. The password is
# percent-encoded, so any generated value is safe inside the URL. gssencmode=disable: the libpq
# bundled in psycopg2-binary has a Kerberos (GSSAPI) path that this connection never uses.
# require_auth=scram-sha-256: the client refuses any other authentication method (trust, md5,
# password in clear, GSSAPI), so a server that asks for one cannot make the client use it.
SQLALCHEMY_DATABASE_URI = (
    "postgresql+psycopg2://superset:{password}@postgres:5432/superset"
    "?gssencmode=disable&require_auth=scram-sha-256"
).format(password=quote_plus(os.environ["SUPERSET_DB_PASSWORD"]))
# A small pool per process (2 gunicorn workers + the init one-shot): PostgreSQL allows 100
# connections for the whole stack. pre_ping drops a connection that PostgreSQL closed.
SQLALCHEMY_ENGINE_OPTIONS = {"pool_size": 3, "max_overflow": 3, "pool_pre_ping": True}

# ---- no telemetry, no external services, no examples ---------------------------------------------

# Superset 6.1 has no server-side switch for its Scarf usage statistics (the SCARF_ANALYTICS
# environment variable of older versions is not read by this version's Python code: the pixel
# is part of the web application, which loads it in the BROWSER from scarf.sh). So the browser is
# kept from reaching any third party by Superset's own Content-Security-Policy (Flask-Talisman),
# which by default allows Scarf, Mapbox, OpenStreetMap, Carto tiles and a CDN for images. The
# policy below allows only the Superset server itself: no telemetry pixel, no external map tiles,
# no external fonts or scripts. (Maps that need tiles from those services therefore show no
# background: FlumenData runs offline-capable.) The server itself never calls out: nothing is
# downloaded at run time and `superset load-examples`, which fetches from GitHub, is never run;
# the sample data of the stack is Trino's generated `tpch` catalog (provisioned by superset-init).
# `script-src` has no 'unsafe-eval', as in Superset's own default policy: the result table of SQL Lab
# evaluates a string for its row numbers, so that one column stays empty. The data is not affected.
TALISMAN_ENABLED = True
TALISMAN_CONFIG = {
    "content_security_policy": {
        "base-uri": ["'self'"],
        "default-src": ["'self'"],
        "img-src": ["'self'", "blob:", "data:"],
        "worker-src": ["'self'", "blob:"],
        "connect-src": ["'self'"],
        "object-src": "'none'",
        "style-src": ["'self'", "'unsafe-inline'"],
        "font-src": ["'self'"],
        "script-src": ["'self'", "'strict-dynamic'"],
    },
    "content_security_policy_nonce_in": ["script-src"],
    # Plain HTTP on the host (see SESSION_COOKIE_SECURE below): redirecting to HTTPS would lock
    # everybody out. Turn both on together when TLS is in front.
    "force_https": False,
    "session_cookie_secure": False,
}

# ---- web security --------------------------------------------------------------------------------

# CSRF protection for the UI and the API (Superset's default is on; written out so it is visible and
# a later edit has to remove it on purpose). The API's JWT login is exempt, as Superset ships it.
WTF_CSRF_ENABLED = True
# Session cookie: not readable by scripts, not sent on cross-site sub-requests. `Secure` stays off
# because the stack serves plain HTTP on the host; turn it on when TLS is in front (the gateway,
# phase 5), otherwise the browser would not send the cookie back and nobody could log in.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = False
# Cookies belong to a host, not to a port: a distinct name keeps this session from clashing with the
# `session` cookie of another Flask app on the same host (Airflow's login, phase 3).
SESSION_COOKIE_NAME = "superset_session"
# A login lasts one working day instead of Superset's default of 31 days; the API's refresh token
# (flask-jwt-extended, 30 days by default) follows. Only changing SUPERSET_SECRET_KEY ends every
# session and token at once.
PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
JWT_REFRESH_TOKEN_EXPIRES = timedelta(hours=12)
# Superset's default allows cross-origin requests from a list of map-tile sites; nothing here needs it.
ENABLE_CORS = False
# Signs guest tokens of embedded dashboards (EMBEDDED_SUPERSET, off). Superset ships a public default;
# derive a private one from the secret key instead, so it is never the upstream value.
GUEST_TOKEN_JWT_SECRET = hmac.new(
    SECRET_KEY.encode(), b"flumendata/superset/guest-token-jwt-secret", hashlib.sha256
).hexdigest()
# No anonymous access: nothing is public until an admin grants a role to the Public role (none is).
PUBLIC_ROLE_LIKE = None
# Users cannot register themselves; the admin creates them.
AUTH_USER_REGISTRATION = False

# ---- colours of the engine-lab dashboard -----------------------------------------------------------
# The palette of notebooks/examples/05_engine_lab.ipynb, so that the dashboard and the notebook agree: three categorical
# slots (never cycled: a chart has at most three series; the engine itself is always on an axis, never a colour) and
# one sequential blue ramp for the heatmaps. images/superset/provision_bench.py names these two schemes.
EXTRA_CATEGORICAL_COLOR_SCHEMES = [
    {
        "id": "flumendata_categorical",
        "description": "FlumenData: blue, orange, aqua (4x4 and cold are blue, 4x8 and warm orange)",
        "label": "FlumenData categorical",
        "isDefault": False,
        "colors": ["#257de0", "#f47230", "#00b894"],
    }
]
EXTRA_SEQUENTIAL_COLOR_SCHEMES = [
    {
        "id": "flumendata_blue",
        "description": "FlumenData: one blue hue, light (low) to dark (high)",
        "label": "FlumenData blue",
        "isDiverging": False,
        "colors": ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0", "#2370cd",
                   "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"],
    }
]

# ---- footprint (1 GiB container) -----------------------------------------------------------------

# Query results and chart data are cached in the memory of each gunicorn worker (no Redis, no
# Celery: the homelab case). SimpleCache is per process and bounded by its threshold, so the
# memory use stays small; a repeated chart is served from it for 5 minutes.
CACHE_CONFIG = {"CACHE_TYPE": "SimpleCache", "CACHE_DEFAULT_TIMEOUT": 300, "CACHE_THRESHOLD": 100}
DATA_CACHE_CONFIG = {"CACHE_TYPE": "SimpleCache", "CACHE_DEFAULT_TIMEOUT": 300, "CACHE_THRESHOLD": 100}
# Cap on the rows a SQL Lab query may return to the web server: the whole result sits in the memory
# of one worker (Superset's default is 100000).
SQL_MAX_ROW = 20000
# Rows a chart asks for when the chart sets no limit (Superset's default is 50000).
ROW_LIMIT = 10000
# Timeouts, both below gunicorn's --timeout 120 (images/superset/serve.sh), so that Superset gives a
# clear error before gunicorn kills the worker: a SQL Lab query may run 90 s, a web request 100 s
# (Superset's defaults are 30 and 60 s).
SQLLAB_TIMEOUT = 90
SUPERSET_WEBSERVER_TIMEOUT = 100

# ---- Host check and login throttling (FLASK_APP_MUTATOR) -----------------------------------------
# Flask 2.3 cannot validate the Host header (TRUSTED_HOSTS arrived in Flask 3.1), and AUTH_RATE_LIMIT
# covers no login here: Superset 6.1 attaches it to its own GET-only login view, not to the view that
# handles POST /login/, and never to the JSON login. So guard 2 is the only throttle on password
# guessing. Two small guards, in memory per gunicorn worker (so the limits below are per worker; the
# real ceiling is twice that):
# 1. DNS rebinding: a web page can make a victim's browser send requests to http://localhost:8088
#    under the attacker's own host name. Requests whose Host is neither an IP address nor one of
#    localhost, superset (the Compose name) or PUBLIC_HOST (the .env name of this server) get 400.
#    IP addresses are always allowed (they cannot be rebound), so http://<server-ip>:8088 works.
# 2. Password guessing: LOGIN_MAX_FAILURES failed logins from one client address within LOGIN_WINDOW
#    seconds get 429 until the window passes. Only a real failure counts: a login POST that got past
#    the Host check, the lock and the CSRF check (Flask-WTF's own before_request runs before this
#    one, so a post it rejects never gets here) and was answered with 401 (API) or a redirect back
#    to /login (form). The guard's own 429 answers and successful logins do not count, so
#    retrying while locked does not extend the lock. Behind Docker's port mapping every host client
#    may share one address: a failed-login storm from one locks the others out for a minute, which
#    is the intended trade-off for a single-user homelab.
# The client address is the TCP peer (request.remote_addr); X-Forwarded-For is deliberately not
# read. Do NOT turn on ENABLE_PROXY_FIX to "fix" the shared address while port 8088 is published:
# any client could then forge X-Forwarded-For and X-Forwarded-Host and walk around both guards.
# Only the gateway (phase 5) may be that proxy, and only when it is the sole path to Superset.
#
# Gateway mode (compose/gateway-mode.yaml, `just gateway-on`; task 5.1): port 8088 is then not published, and
# SUPERSET_PROXY_TRUSTED_ADDR names the one address the gateway connects from (a fixed address on a network that only
# Caddy, Superset and Airflow share). From that peer, and from nobody else, X-Forwarded-For and X-Forwarded-Proto are
# read, so the throttle counts the CLIENT's address and the scheme is https. This is werkzeug's ProxyFix behind a
# peer check instead of Superset's ENABLE_PROXY_FIX, which would trust the header from every container that can reach
# the port (JupyterLab, the tests). X-Forwarded-Host stays unread: the gateway passes the client's Host unchanged
# (Flask-WTF compares it with the Referer of the login form). SUPERSET_APP_ROOT=/superset is read by Superset itself
# (superset/app.py); the failed-login test below follows the prefix of the redirect.
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW = 60
LOGIN_PATHS = ("/api/v1/security/login", "/login/")
_APP_ROOT = os.environ.get("SUPERSET_APP_ROOT", "").strip().rstrip("/")  # "" or "/superset"
_PROXY_TRUSTED_ADDR = os.environ.get("SUPERSET_PROXY_TRUSTED_ADDR", "").strip()
_ALLOWED_HOSTS = {"localhost", "superset"}
if os.environ.get("PUBLIC_HOST", "").strip():
    _ALLOWED_HOSTS.add(os.environ["PUBLIC_HOST"].strip().lower())
_failures: dict[str, deque] = defaultdict(deque)  # only addresses that failed within LOGIN_WINDOW
_failures_lock = threading.Lock()  # 4 request threads per worker


def _host_allowed(host_header: str) -> bool:
    host = host_header.strip().lower()
    if host.startswith("["):  # [::1]:8088
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:  # name:port or a.b.c.d:port
        host = host.split(":", 1)[0]
    if host in _ALLOWED_HOSTS:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


class _TrustedProxyFix:
    """ProxyFix (X-Forwarded-For and -Proto, one proxy) for requests whose TCP peer is the gateway, nobody else."""

    def __init__(self, wsgi_app, trusted_addr: str):
        from werkzeug.middleware.proxy_fix import ProxyFix

        self._plain = wsgi_app
        self._fixed = ProxyFix(wsgi_app, x_for=1, x_proto=1, x_host=0, x_port=0, x_prefix=0)
        self._trusted_addr = trusted_addr

    def __call__(self, environ, start_response):
        if environ.get("REMOTE_ADDR") == self._trusted_addr:
            return self._fixed(environ, start_response)
        return self._plain(environ, start_response)


def FLASK_APP_MUTATOR(app):  # noqa: N802  (the name Superset looks for)
    from flask import g, request

    if _PROXY_TRUSTED_ADDR:
        app.wsgi_app = _TrustedProxyFix(app.wsgi_app, _PROXY_TRUSTED_ADDR)

    @app.before_request
    def _guard():
        if request.path == "/health":
            return None
        if not _host_allowed(request.host):
            # What to do, without echoing the Host value back.
            return (
                "Bad Request: unknown Host header. Set PUBLIC_HOST in .env to the name you use "
                "to reach Superset and run `just up bi`, or open Superset by its IP address.\n",
                400,
            )
        if request.method == "POST" and request.path in LOGIN_PATHS:
            now = time.monotonic()
            with _failures_lock:
                recent = sum(now - t <= LOGIN_WINDOW for t in _failures.get(request.remote_addr, ()))
            if recent >= LOGIN_MAX_FAILURES:
                return ("Too Many Requests: wait a minute before trying again\n", 429)
            # Last statement: only a login attempt that passed every check above (and the CSRF
            # check that ran before this function) is a candidate for counting.
            g.login_attempt = True
        return None

    @app.after_request
    def _count_failed_logins(response):
        if not g.get("login_attempt", False):
            return response
        # The API answers a wrong password with 401. The form answers a wrong one with a redirect
        # back to /login/ and a right one with a redirect elsewhere.
        location = urlsplit(response.headers.get("Location", "")).path
        # Under SUPERSET_APP_ROOT the redirect carries the prefix (/superset/login/).
        failed = response.status_code == 401 or (
            response.status_code in (301, 302, 303, 307, 308)
            and (location.startswith("/login") or (_APP_ROOT != "" and location.startswith(_APP_ROOT + "/login")))
        )
        if failed:
            now = time.monotonic()
            with _failures_lock:
                for address in list(_failures):
                    while _failures[address] and now - _failures[address][0] > LOGIN_WINDOW:
                        _failures[address].popleft()
                    if not _failures[address]:
                        del _failures[address]
                _failures[request.remote_addr].append(now)
        return response
