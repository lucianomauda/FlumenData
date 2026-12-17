"""Flask-AppBuilder (FAB) settings of the Airflow UI login (mounted read-only at /opt/airflow/webserver_config.py).

Airflow 3 mounts the FAB application under /auth; this file is read by the FAB auth manager
([fab] config_file in airflow.cfg). Only security settings are here; no secret (the session signing key is
[api] secret_key, from the environment).
"""

from __future__ import annotations

from flask_appbuilder.const import AUTH_DB

# Database authentication: the users are rows of the metadata database with salted scrypt password hashes.
# No LDAP/OAuth, no anonymous role (AUTH_ROLE_PUBLIC is not set: an anonymous visitor has no access) and
# no self-registration.
AUTH_TYPE = AUTH_DB
AUTH_USER_REGISTRATION = False

# The login form refuses more than 5 POSTs per 40 seconds from one address, correct logins included
# (Flask-Limiter, in the memory of the single API-server worker). This is FAB's default, stated here so it
# cannot be switched off by a change of the provider's default. Since providers-fab 3.12 every route that takes
# a password has such a limit of its own (/auth/token and /auth/token/cli share one counter). The API routes
# count failures only, when the answer is sent, so simultaneous requests all pass the limit together: the login
# guard of conf/airflow/flumendata_auth.py allows four password checks at once (condition H10 of
# docs/reference/compatibility.md).
AUTH_RATE_LIMITED = True
AUTH_RATE_LIMIT = "5 per 40 second"
RATELIMIT_STORAGE_URI = "memory://"

# Session cookie: not readable by scripts, not sent on cross-site sub-requests. `Secure` stays off because the
# service speaks plain HTTP on the LAN address (the gateway adds TLS when it is used).
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
WTF_CSRF_ENABLED = True
