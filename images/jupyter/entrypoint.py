#!/opt/venv/bin/python
"""Entrypoint of the JupyterLab image (images/jupyter).

Reads the login password from the environment (JUPYTER_PASSWORD, from .env through
compose), hashes it with argon2 (jupyter_server.auth.passwd), writes ONLY the hash to a
file that only this user can read, on the /tmp tmpfs, removes the plain password from the
environment and replaces itself with the server. Result: the password is never a command
line argument, and neither the server nor the notebook kernels it starts have it in their
environment (protection against accidents such as an environment dump or a child process).
It does not hide it from code running in a kernel or terminal: they run as the same uid as
the container's init (pid 1), so they can read /proc/1/environ and the hash file, and
`docker compose exec` processes get the variable. conf/jupyter/jupyter_server_config.py
reads the hash file.
"""

import os
import sys

from jupyter_server.auth import passwd

AUTH_DIR = "/tmp/jupyter-auth"
HASH_FILE = f"{AUTH_DIR}/password.hash"

password = os.environ.pop("JUPYTER_PASSWORD", "")
# A floor, so a hand-edited .env cannot hold less. `just jupyter-password` asks for 16 or more (JupyterLab has no login
# throttle and the gateway serves it to the LAN); the floor stays at 12 so existing installs with 12-15 keep starting.
if len(password) < 12:
    sys.exit("JUPYTER_PASSWORD is missing or shorter than 12 characters: run 'just init' or 'just jupyter-password'")

hashed = passwd(password, algorithm="argon2")
del password

os.makedirs(AUTH_DIR, mode=0o700, exist_ok=True)
if os.path.exists(HASH_FILE):
    os.unlink(HASH_FILE)
fd = os.open(HASH_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
with os.fdopen(fd, "w", encoding="ascii") as f:
    f.write(hashed + "\n")

args = sys.argv[1:] or ["lab"]
os.execvpe("jupyter", ["jupyter", *args], os.environ)
