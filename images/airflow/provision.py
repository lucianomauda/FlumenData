"""Create the Airflow admin user (airflow-init, compose/orchestration.yaml).

The user is created ONLY when it does not exist, with the password of AIRFLOW_ADMIN_PASSWORD (the
initial password of .env). An existing user is left alone, so a password chosen with
`just airflow-password` survives every `just up orchestration`. The password is read from the
environment, never from a command line, and is never printed. Exit status 0 on success.
"""

from __future__ import annotations

import os
import sys

from airflow.providers.fab.auth_manager.cli_commands.utils import get_application_builder

USER = os.environ.get("AIRFLOW_ADMIN_USER", "admin")


def main() -> int:
    password = os.environ.get("AIRFLOW_ADMIN_PASSWORD", "")
    if len(password) < 12:
        print("provision: AIRFLOW_ADMIN_PASSWORD must have at least 12 characters (run `just init`)", file=sys.stderr)
        return 1
    with get_application_builder() as appbuilder:
        security_manager = appbuilder.sm
        if security_manager.find_user(username=USER) is not None:
            print(f"provision: user '{USER}' exists; its password is not touched")
            return 0
        role = security_manager.find_role("Admin")
        if role is None:
            print("provision: the Admin role does not exist (the FAB tables were not initialised)", file=sys.stderr)
            return 1
        created = security_manager.add_user(USER, "Admin", "FlumenData", f"{USER}@localhost", role, password)
        if not created:
            print(f"provision: could not create user '{USER}'", file=sys.stderr)
            return 1
    print(f"provision: user '{USER}' created with the Admin role")
    return 0


if __name__ == "__main__":
    sys.exit(main())
