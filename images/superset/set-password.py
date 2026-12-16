"""Set the password of the Superset admin user (used by `just superset-password`).

Reads ONE line from standard input (the password never appears on a command line or in a
process listing) and sets it through Superset's own security manager, so it is hashed the way
a login expects. Prints nothing about the password. Exit status 0 on success.
"""

from __future__ import annotations

import os
import sys

from superset.app import create_app

USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")


def main() -> int:
    password = sys.stdin.readline().rstrip("\n")
    if len(password) < 12:
        print("set-password: the password must have at least 12 characters", file=sys.stderr)
        return 1
    app = create_app()
    with app.app_context():
        from superset import security_manager as sm

        user = sm.find_user(username=USER)
        if user is None:
            print(f"set-password: user '{USER}' does not exist", file=sys.stderr)
            return 1
        sm.reset_password(user.id, password)
    print(f"set-password: password of '{USER}' changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
