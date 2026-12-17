"""Set the password of the Airflow admin user (used by `just airflow-password`).

Reads ONE line from standard input (the password never appears on a command line or in a process
listing) and sets it through the FAB security manager, which stores a salted scrypt hash. Prints
nothing about the password. Exit status 0 on success.
"""

from __future__ import annotations

import os
import sys

from airflow.providers.fab.auth_manager.cli_commands.utils import get_application_builder

USER = os.environ.get("AIRFLOW_ADMIN_USER", "admin")


def main() -> int:
    password = sys.stdin.readline().rstrip("\n")
    if len(password) < 12:
        print("set-password: the password must have at least 12 characters", file=sys.stderr)
        return 1
    with get_application_builder() as appbuilder:
        security_manager = appbuilder.sm
        user = security_manager.find_user(username=USER)
        if user is None:
            print(f"set-password: user '{USER}' does not exist (run `just up orchestration` first)", file=sys.stderr)
            return 1
        if not security_manager.reset_password(user.id, password):
            print(f"set-password: could not change the password of '{USER}'", file=sys.stderr)
            return 1
    print(f"set-password: password of '{USER}' changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
