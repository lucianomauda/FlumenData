"""Provisioning of Superset, run by superset-init on every `just up bi` (idempotent).

Runs inside the Superset application context, after `superset db upgrade` and `superset init`:

1. The admin user, created ONLY if it does not exist. An existing user is never touched, so a
   password changed in the UI or with `just superset-password` survives every start.
2. The Trino database connection, with "allow DML" off. It is converged on every run (URI and the
   safety switches), so a switch turned on by hand does not outlive the next `just up bi`.
3. The sample datasets: virtual datasets over Trino's generated `tpch` catalog (no data to load,
   nothing downloaded), and, when the Spark Declarative Pipelines example has run
   (`just pipeline-run`), a dataset on `medallion_gold.daily_sales`. The gold dataset appears at the
   first `just up bi` after the pipeline ran.
4. The engine-lab datasets, charts and dashboard (provision_bench.py), which do not need `bench.results` to exist.

Nothing here reads the Internet; `superset load-examples` (which downloads from GitHub) is never run.
The admin password comes from the environment and is never printed.
"""

from __future__ import annotations

import json
import os
import sys

from sqlalchemy import create_engine, text
from superset.app import create_app

CONNECTION_NAME = "FlumenData Trino"
# Trino has no authentication here; the user name only says who is asking. `delta_ro` is the read-only
# twin of the `delta` catalog (conf/trino/catalog/delta_ro.properties: the connector refuses every write
# and table procedure), and conf/trino/rules.json gives this user no writable catalog. A Superset admin
# can edit the connection, so this is a guard against mistakes and non-admin users, not a boundary.
TRINO_URI = "trino://superset@trino:8080/delta_ro"

ADMIN_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
ADMIN_EMAIL = "admin@flumendata.local"

# name -> SQL. Virtual datasets: the query is stored in Superset and run on Trino at every chart.
VIRTUAL_DATASETS = {
    "tpch_orders": (
        "SELECT orderkey, custkey, orderstatus, totalprice, orderdate, orderpriority "
        "FROM tpch.tiny.orders"
    ),
    "tpch_revenue_by_nation": (
        "SELECT n.name AS nation, r.name AS region, count(*) AS orders, sum(o.totalprice) AS revenue "
        "FROM tpch.tiny.orders o "
        "JOIN tpch.tiny.customer c ON o.custkey = c.custkey "
        "JOIN tpch.tiny.nation n ON c.nationkey = n.nationkey "
        "JOIN tpch.tiny.region r ON n.regionkey = r.regionkey "
        "GROUP BY n.name, r.name"
    ),
}
# (schema, table) physical datasets on the `delta_ro` catalog, created only if the table exists. They
# are optional: a table that cannot be read only logs a warning (the admin, the connection and the
# tpch datasets above are mandatory).
PHYSICAL_DATASETS = [("medallion_gold", "daily_sales")]


def log(message: str) -> None:
    print(f"superset-init: {message}", flush=True)


def ensure_admin(app) -> object:
    from superset import security_manager as sm

    user = sm.find_user(username=ADMIN_USER)
    if user is not None:
        log(f"admin user '{ADMIN_USER}' exists; its password is left as it is")
        return user
    password = os.environ.get("SUPERSET_ADMIN_PASSWORD", "")
    if len(password) < 12:
        sys.exit("superset-init: SUPERSET_ADMIN_PASSWORD is missing or shorter than 12 characters")
    role = sm.find_role("Admin")
    if role is None:
        sys.exit("superset-init: the Admin role does not exist (did `superset init` run?)")
    user = sm.add_user(
        username=ADMIN_USER,
        first_name="Admin",
        last_name="FlumenData",
        email=ADMIN_EMAIL,
        role=role,
        password=password,
    )
    if not user:
        sys.exit("superset-init: could not create the admin user")
    log(f"admin user '{ADMIN_USER}' created with the initial password of .env")
    return user


def ensure_connection(db):
    from superset.models.core import Database

    database = db.session.query(Database).filter_by(database_name=CONNECTION_NAME).one_or_none()
    created = database is None
    if created:
        database = Database(database_name=CONNECTION_NAME)
        db.session.add(database)
    database.set_sqlalchemy_uri(TRINO_URI)
    database.expose_in_sqllab = True
    # DML off on this side; Trino refuses it too (read-only catalogs). No CREATE TABLE AS, no uploads.
    database.allow_dml = False
    database.allow_ctas = False
    database.allow_cvas = False
    database.allow_file_upload = False
    database.allow_run_async = False
    database.impersonate_user = False
    database.extra = json.dumps(
        {
            # Shows up as the "source" of the queries in Trino's own UI and logs.
            "engine_params": {"connect_args": {"source": "superset"}},
            "metadata_params": {},
            "schemas_allowed_for_file_upload": [],
        }
    )
    db.session.commit()
    log(f"connection '{CONNECTION_NAME}' {'created' if created else 'converged'} (DML off)")
    return database


def trino_tables(schema: str) -> set[str] | None:
    """Tables of `delta_ro.<schema>`: an empty set when the schema does not exist, None when the
    listing failed for another reason (the warning says which)."""
    engine = create_engine(TRINO_URI)
    try:
        with engine.connect() as conn:
            return {row[0] for row in conn.execute(text(f"SHOW TABLES FROM delta_ro.{schema}"))}
    except Exception as exc:
        # Only a missing schema means "does not exist yet" (the table is created later by a notebook).
        # Any other error (Trino down, a refused user, a changed rule) is a warning with its type and
        # message; no credential is in either (the connection has none).
        text_of_error = str(exc)
        missing_schema = "SCHEMA_NOT_FOUND" in text_of_error or (
            "Schema" in text_of_error and "does not exist" in text_of_error
        )
        if missing_schema:
            return set()
        log(f"WARNING: cannot list the tables of delta_ro.{schema}: {type(exc).__name__}: {str(exc)[:300]}")
        return None
    finally:
        engine.dispose()


def ensure_dataset(db, database, owner, name, *, sql=None, schema=None):
    from superset.connectors.sqla.models import SqlaTable

    query = db.session.query(SqlaTable).filter_by(database_id=database.id, table_name=name, schema=schema)
    table = query.one_or_none()
    created = table is None
    if created:
        table = SqlaTable(table_name=name, schema=schema, database=database)
        db.session.add(table)
    if sql is not None:
        table.sql = sql
    if owner is not None and owner not in table.owners:
        table.owners = [*table.owners, owner]
    db.session.commit()
    # Reads the columns from Trino (a dry query for a virtual dataset).
    table.fetch_metadata()
    db.session.commit()
    log(f"dataset '{(schema + '.') if schema else ''}{name}' {'created' if created else 'refreshed'}")


def main() -> None:
    app = create_app()
    with app.app_context():
        from superset import db

        owner = ensure_admin(app)
        database = ensure_connection(db)
        for name, sql in VIRTUAL_DATASETS.items():
            ensure_dataset(db, database, owner, name, sql=sql)
        for schema, table in PHYSICAL_DATASETS:
            tables = trino_tables(schema)
            if tables is None:  # the warning is already in the log
                log(f"dataset {schema}.{table} skipped: its schema could not be listed")
            elif table in tables:
                try:
                    ensure_dataset(db, database, owner, table, schema=schema)
                except Exception as exc:  # optional dataset: Superset must still start
                    db.session.rollback()
                    log(f"WARNING: dataset {schema}.{table} skipped: {type(exc).__name__}: {exc}")
            else:
                log(f"{schema}.{table} does not exist yet (`just pipeline-run`, then `just up bi`): no dataset")
        # The engine-lab dashboard (task 4.4). It does not need bench.results to exist: see provision_bench.py.
        try:
            import provision_bench

            provision_bench.provision(db, database, owner)
        except Exception as exc:  # optional: Superset must still start; the smoke test of the dashboard fails instead
            db.session.rollback()
            log(f"WARNING: the engine-lab dashboard was not provisioned: {type(exc).__name__}: {str(exc)[:500]}")
    log("done")


if __name__ == "__main__":
    main()
