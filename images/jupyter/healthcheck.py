#!/opt/venv/bin/python
"""Container healthcheck of JupyterLab (images/jupyter): readiness of the HTTP server.

GET /login (public, it is the login page) must answer 200: the server is up and its
handlers are loaded. It needs no credentials, so none is ever on a command line. Exit 0
when ready, 1 otherwise (and says why on stderr).
"""

import sys
import urllib.error
import urllib.request

try:
    with urllib.request.urlopen("http://127.0.0.1:8888/login", timeout=5) as response:  # fixed loopback URL
        if response.status != 200:
            sys.exit(f"healthcheck: /login answered {response.status}")
except (urllib.error.URLError, OSError) as error:
    sys.exit(f"healthcheck: {error}")
