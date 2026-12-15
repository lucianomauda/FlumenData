# JupyterLab server configuration (plan task 2.1). Mounted read-only at /etc/jupyter by
# compose/notebooks.yaml; Jupyter reads it from there (a system config directory).
#
# Authentication is always on and it is a PASSWORD the user chooses (JUPYTER_PASSWORD in
# .env, see `just jupyter-password`). The image's entrypoint (images/jupyter/entrypoint.py)
# hashes it with argon2 at start-up, writes only the hash to a mode-0400 file on the /tmp
# tmpfs and removes the plain value from the environment before it starts this server. That
# keeps the password out of command lines and out of the server's and the kernels' own
# environment (an environment dump, a child process); it does NOT hide it from code that runs
# in a kernel or a terminal: they run as the same uid as the container's init (pid 1), so they
# can read /proc/1/environ and the hash file, and `docker inspect` and `docker compose exec`
# processes still get the variable. Whoever runs code here has logged in with that password.
# This file reads that hash. There is no token login, the server refuses to start without
# a password, XSRF checks stay on and no cross-origin access is allowed (allow_origin is
# left empty, so a browser may only talk to the server from its own origin).
import os

HASH_FILE = "/tmp/jupyter-auth/password.hash"

try:
    with open(HASH_FILE, encoding="ascii") as f:
        hashed_password = f.read().strip()
except OSError:
    hashed_password = ""
if not hashed_password.startswith("argon2:"):
    raise SystemExit(f"no password hash in {HASH_FILE}: start the server through jupyter-entrypoint")

c = get_config()  # noqa: F821  (provided by Jupyter when it loads this file)

c.ServerApp.identity_provider_class = "jupyter_server.auth.identity.PasswordIdentityProvider"
c.PasswordIdentityProvider.hashed_password = hashed_password
c.PasswordIdentityProvider.password_required = True
c.IdentityProvider.token = ""  # no token login
# Every handler must require a login unless it opts out by design (/login, static files): a
# third-party extension handler without an auth decorator (jupyterlab-git, nbdime, ...) is
# refused instead of answering anonymously. tests/test_07_jupyter.py probes some of them.
c.ServerApp.allow_unauthenticated_access = False

# Inside the container the server listens on every interface; the port is published by
# compose on BIND_ADDRESS (127.0.0.1 by default).
c.ServerApp.ip = "0.0.0.0"
c.ServerApp.port = 8888
c.ServerApp.open_browser = False
c.ServerApp.allow_root = False
# Clients other than a browser on the same origin (the VS Code Jupyter extension, "existing
# Jupyter server") log in with the password (GET /login, take the _xsrf cookie, POST the
# password), then use the REST API and the kernel websockets, from the host or from another
# machine through ${BIND_ADDRESS}:${JUPYTER_PORT}. For that the server must accept a Host
# header that is not localhost, which Jupyter allows only with allow_remote_access (it is
# otherwise limited to local host names). It is safe here because every request still needs
# the login cookie. This is the only setting VS Code needs: such a client sends no Origin
# header (not a browser), which Jupyter's websocket origin check accepts, while a browser
# page on another site is still rejected.
c.ServerApp.allow_remote_access = True
# Left at their defaults on purpose (the plan forbids loosening them): XSRF protection on
# (VS Code sends the _xsrf token it got at login), and no CORS: allow_origin stays empty, so
# a page served from another origin cannot call the API with the user's cookie.
c.ServerApp.disable_check_xsrf = False
c.ServerApp.allow_origin = ""

# What must survive a restart (JupyterLab settings, the git identity) lives in the notebooks
# directory (a bind mount); HOME itself is a tmpfs. The directory is created here because
# git cannot create the parent of GIT_CONFIG_GLOBAL.
os.makedirs("/home/jupyter/notebooks/.jupyter-state", mode=0o700, exist_ok=True)
# A git repository started at notebooks/ must not commit that state: ignore everything in it.
with open("/home/jupyter/notebooks/.jupyter-state/.gitignore", "w", encoding="ascii") as ignore:
    ignore.write("*\n")

c.ServerApp.root_dir = "/home/jupyter"
c.ContentsManager.allow_hidden = False  # dotfiles (the .jupyter-state directory) stay out of the file browser
c.ServerApp.terminado_settings = {"shell_command": ["/bin/bash"]}
# No update check, no news feed and no extension manager: the image contains everything it
# needs, and nothing is installed or downloaded at run time apart from DuckDB's on-demand
# extensions (see the backlog); see also labconfig/page_config.json.
c.LabApp.check_for_updates_class = "jupyterlab.NeverCheckForUpdate"
c.LabApp.extension_manager = "readonly"
