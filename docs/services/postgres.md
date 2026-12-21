# PostgreSQL

PostgreSQL is the relational database of the platform. One server hosts one database and one role per service: the Hive Metastore, Superset (profile `bi`), Airflow (profile `orchestration`) and Unity Catalog (profile `uc`, experimental). The image is pinned as `POSTGRES_IMAGE` in `versions.env` (version on the [compatibility page](../reference/compatibility.md)).

## Access

PostgreSQL is **never published** to the host. Other containers reach it as `postgres:5432` on the stack networks, each logging in as its own role with a scram-sha-256 password. People use `just psql`:

```bash
just psql
just psql -d metastore
just psql -d metastore -c '\dt'
```

`just psql` runs `psql` inside the container as the superuser `POSTGRES_USER`. Inside the container the image trusts local socket connections, which is why no password is asked; every other client needs one.

## Databases and roles

| Database | Owner role | Password variable | Used by |
|---|---|---|---|
| `metastore` | `metastore` | `METASTORE_DB_PASSWORD` | Hive Metastore |
| `superset` | `superset` | `SUPERSET_DB_PASSWORD` | [Superset](superset.md) (profile `bi`) |
| `airflow` | `airflow` | `AIRFLOW_DB_PASSWORD` | [Airflow](airflow.md) (profile `orchestration`) |
| `unitycatalog` | `unitycatalog` | `UC_DB_PASSWORD` | [Unity Catalog](unity-catalog.md) (profile `uc`, experimental); created on every `just up`, empty while the profile is off |

The one-shot `postgres-init` creates them and keeps them in line with `.env`. It runs on **every** `just up`, as the superuser, with the script `conf/postgres/init-databases.sql`, and is idempotent. It creates missing roles and databases, resets each role's password to the value in `.env`, makes each role the owner of its own database and revokes access to it from everyone else. A password change in `.env` therefore needs only `just up` (`just up bi` for `SUPERSET_DB_PASSWORD` and `just up orchestration` for `AIRFLOW_DB_PASSWORD` and `just up uc` for `UC_DB_PASSWORD`, because a plain `just up` does not recreate Superset, Airflow or the Unity Catalog server; see [Environment variables](../configuration/environment.md) for the superuser's password, which is different). The service passwords are visible only to `postgres-init`, never to the `postgres` container. The services that need a database wait for the one-shot with `condition: service_completed_successfully`.

## Storage

The data lives in the named volume `postgres-data`, mounted at `/var/lib/postgresql`. It is a volume, not a folder under `DATA_DIR`, because the files belong to the image's `postgres` user and a bind mount would leave files in `DATA_DIR` that your user cannot delete. `just down` keeps it; `just clean --data` deletes it, together with the metastore.

The container has a 512 MiB limit and the server is tuned to it (`shared_buffers=128MB`, `max_connections=100`). The root filesystem is read-only. The healthcheck connects over TCP on purpose: during its first-start initialization the entrypoint runs a temporary server that listens on the socket only, and that must not count as healthy.

## Backup and restore {#backup}

The metastore database holds every table definition, so it is the one to back up. A custom-format dump from the running stack:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc metastore' > ~/flumendata-backup/metastore.dump)
```

The dump goes outside the repository, readable only by you (`umask 077`), because it holds your catalog. It contains no passwords of roles, which `postgres-init` recreates. To restore into a stack that is up, stop the services that use the database first, restore as the owner role and start them again:

```bash
docker compose stop hive-metastore
docker compose exec -T postgres sh -c 'exec pg_restore -U metastore -d metastore --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/metastore.dump
just up
```

This restores a dump taken from the same FlumenData release, whose schema version matches the running metastore. It does not work for a dump of an older metastore schema: `--clean` cannot remove the tables the newer schema added, and the metastore then refuses to start. A 1.x metastore must be restored into an empty `metastore` database before the metastore first starts, as [Upgrading from 1.x](../getting-started/upgrade-from-1x.md) describes.

Back up the object data (`$DATA_DIR/rustfs`) together with the dump: a table needs both.

If you use Superset, its `superset` database holds your users, connections, datasets, charts and dashboards, and a dashboard cannot be rebuilt from the tables. Dump it the same way, with `superset` in place of `metastore`:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc superset' > ~/flumendata-backup/superset.dump)
```

The dump holds password hashes and the passwords of the database connections you added, encrypted with `SUPERSET_SECRET_KEY`, so keep it as private as `.env`. `superset db upgrade` runs at every `just up bi` and cannot be undone: take this dump before you move to a newer FlumenData release.

To restore it, stop Superset, the only service that uses this database, load the dump as the owner role and start it again:

```bash
docker compose --profile bi stop superset
docker compose exec -T postgres sh -c 'exec pg_restore -U superset -d superset --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/superset.dump
just up bi
```

`--clean` replaces every table of the database, so what you changed in Superset after the dump is lost. Use a dump taken from the same FlumenData release, for the reason given for the metastore above.

If you use Airflow, its `airflow` database holds the users, the connections, the variables and the history of every run. DAG files are in `dags/` and are not part of it. Dump it the same way, with `airflow` in place of `metastore`:

```bash
(umask 077; mkdir -p ~/flumendata-backup
 docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc airflow' > ~/flumendata-backup/airflow.dump)
```

The dump holds password hashes and the passwords of connections and the variables, encrypted with `AIRFLOW_FERNET_KEY`, so keep it as private as `.env` (and keep the key: without it the encrypted values cannot be read). `airflow db migrate` runs at every `just up orchestration` and cannot be undone: take this dump before you move to a newer FlumenData release ([Airflow](airflow.md#upgrade)).

To restore it, stop Airflow, the only service that uses this database, load the dump as the owner role and start it again:

```bash
docker compose --profile orchestration stop airflow
docker compose exec -T postgres sh -c 'exec pg_restore -U airflow -d airflow --clean --if-exists --no-owner --exit-on-error' < ~/flumendata-backup/airflow.dump
just up orchestration
```

`--clean` replaces every table of the database, so what you changed in Airflow after the dump is lost. Use a dump taken from the same FlumenData release, for the reason given for the metastore above.
