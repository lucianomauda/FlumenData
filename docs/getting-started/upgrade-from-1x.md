# Upgrading from 1.x

FlumenData 2.0 replaces the whole stack of 1.x: MinIO becomes RustFS, the metastore database gets its own role, and the `flumen` CLI and the Makefile become [`just`](https://github.com/casey/just) recipes. There is no in-place upgrade. You install 2.0 next to 1.x, bring over the two things that hold your data (the metastore database and the objects in the bucket), check that your tables read, and only then retire 1.x. Until that moment 1.x stays untouched, so you can go back; the last step, [Retire 1.x](#retire-1x), removes its MinIO data, database volume and checkout, and lists what it leaves on purpose.

## What changes {#what-changes}

| | 1.x | 2.0 |
|---|---|---|
| Command line | `flumen` / `make`, tiers 0 to 3 | `just` recipes, one `compose.yaml` with profiles |
| Compose project name | `flumendata` | `flumendata` (the same: see the warning below) |
| Containers | `flumen_postgres`, `flumen_minio`, `flumen_hive_metastore`, ... | `<project>-<service>-1`, no fixed names |
| Networks | `flumendata_default` | `flumendata_net` (client) and `flumendata_cluster` (engine) |
| Object storage | MinIO on 9000 (API) and 9001 (console) | RustFS on 9000 (API) and 9001 (console) |
| MinIO data | `$DATA_DIR/minio/<bucket>` | RustFS: `$DATA_DIR/rustfs` |
| PostgreSQL | published on 5432; one database `POSTGRES_DB` (default `flumendata`) holds the metastore, plus `superset` | not published; databases and roles `metastore`, `superset`, `airflow`, `unitycatalog` |
| Notebooks, SQL, BI | JupyterLab, Trino and Superset in the higher tiers | JupyterLab starts with the core ([JupyterLab](../services/jupyterlab.md)); Trino with `just up sql` ([Trino](../services/trino.md)); Superset with `just up bi` ([Superset](../services/superset.md)) |
| Credentials | fixed defaults in `.env.example` | random secrets generated into `.env` by `just init` |
| Buckets | `lakehouse` (tables) and `storage` (staging) | `lakehouse`, `storage`, `spark-events`, `bench` |
| Warehouse | `s3a://lakehouse/warehouse` | `s3a://lakehouse/warehouse` (the same) |

Because the bucket and the warehouse path are the same, the table locations stored in the metastore stay valid and nothing has to be rewritten, unless you changed `MINIO_BUCKET` in 1.x (see [Table locations](#table-locations)).

!!! warning "Same project name and same ports"
    1.x and 2.0 both use the Compose project name `flumendata` and both publish ports 9000, 9001 and 8080 by default. Never run them at the same time. Stop 1.x first, and do not run `just down` or `just clean` of 2.0 while 1.x is still running: with the same project name, Compose treats the 1.x containers as orphans and removes them.

The steps below are the same on WSL2, on bare-metal Linux and on a headless server (over SSH). Everything is run from a shell on the host that runs Docker. Keep the 1.x checkout where it is and install 2.0 in a **new directory**: the 1.x `.env` has other variable names and weak default passwords, and `just init` never overwrites an existing `.env`.

In the commands, `~/FlumenData-1x` is your 1.x checkout and `~/flumendata-1x-backup` is where the backups go. Use your own paths.

## 1. Stop 1.x {#stop-1x}

From the 1.x checkout:

```bash
cd ~/FlumenData-1x
make down
docker ps --filter name=flumen_
```

`make down` is the same as `python3 flumen down`. The second command must list no container. `down` removes containers and networks and keeps the volumes and `$DATA_DIR`, which is what you want. Do not run any `clean` or `cleanup` command of 1.x from now on.

## 2. Back up 1.x {#back-up}

You need the metastore database (it knows every database and table) and the objects of the `lakehouse` bucket (the data). The objects are copied in [step 5](#copy-objects); here you dump PostgreSQL. Start only the 1.x PostgreSQL, dump, and remove its container again (the data volume stays):

```bash
(umask 077; mkdir -p ~/flumendata-1x-backup)
cd ~/FlumenData-1x
POSTGRES_PORT=127.0.0.1:5432 docker compose -f docker-compose.tier0.yml up -d --wait --pull never postgres
(umask 077; docker exec flumen_postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > ~/flumendata-1x-backup/metastore.dump)
(umask 077; docker exec flumen_postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc superset' > ~/flumendata-1x-backup/superset.dump)
docker exec -i flumen_postgres pg_restore -l < ~/flumendata-1x-backup/metastore.dump | head -n 5
docker compose -f docker-compose.tier0.yml down
```

The dump is made by the 1.x container itself, so its `pg_dump` matches the 1.x server. The variables `POSTGRES_USER` and `POSTGRES_DB` are read inside the container (in 1.x the database is `flumendata` unless you changed `POSTGRES_DB`). The `pg_restore -l` line lists the start of the dump to prove it is readable.

Two details protect the 1.x database while it is up. 1.x publishes PostgreSQL on every interface with the public default credentials, so `POSTGRES_PORT=127.0.0.1:5432` publishes it on the loopback of this host only (any local account can still reach it, and its container is removed again at the end; the volume stays). `--pull never` makes Compose use the image 1.x already pulled instead of downloading a tag again. The `umask 077` keeps the dumps readable by your user only.

The `superset` database holds Superset's dashboards and users. Superset is back in 2.0 (`just up bi`, see [Superset](../services/superset.md)), but it starts with its own new, empty `superset` database and does not read this dump: your 1.x dashboards are not carried over, and this guide has no procedure for it. Keep the file only if you want to look at your old dashboards. `superset.dump` contains password hashes and the connection passwords of your data sources, encrypted with the 1.x default Superset key, which is public: treat it as a secret, and delete it or move it to protected storage once the migration is done (see [Retire 1.x](#retire-1x)). Any other database you created by hand in the 1.x PostgreSQL is not part of 2.0: dump it the same way (`pg_dump -Fc <name>`) and keep it.

## 3. Install 2.0 {#install}

Follow [Installation](installation.md) in a new directory, but stop after `just init` and the build: do not run `just up` yet. In short:

```bash
cd ~/FlumenData
just init
just build stack
```

`just init` writes a new `.env` with random secrets. `just build stack` builds the images of the stack, so that the first `just up` does not have to. If port 9000 or 9001 is used by something else on this host, change `RUSTFS_API_PORT` and `RUSTFS_CONSOLE_PORT` in `.env` (see [Environment variables](../configuration/environment.md)).

If 2.0 uses the same data directory as 1.x and `just init` fails at `chmod 700` on its `notebooks` directory, 1.x left that directory owned by root: run the `chown` block of [Retire 1.x](#retire-1x) first, then `just init` again.

## 4. Restore the metastore {#restore-metastore}

Start only PostgreSQL, let the one-shot `postgres-init` create the `metastore` role and database, and restore the 1.x dump into that empty database before the Hive Metastore has ever started:

```bash
docker compose up -d --wait postgres
docker compose run --rm --no-deps postgres-init
docker compose exec -T postgres pg_restore -U metastore -d metastore --no-owner --exit-on-error < ~/flumendata-1x-backup/metastore.dump
docker compose exec -T postgres psql -U metastore -d metastore -Atc 'SELECT "SCHEMA_VERSION" FROM "VERSION"'
```

The restore runs as the `metastore` role itself, and `--no-owner` makes every restored table belong to that role, as the service expects. The last command prints the schema version of 1.x. It is older than the one 2.0 needs, and that is fine: the Hive Metastore entrypoint runs `schematool -initOrUpgradeSchema` on every start, which upgrades an older schema and does nothing when the schema is current. It never recreates a schema that exists.

!!! warning "Restore before the first start"
    The restore must come before the first `just up`. Once the Hive Metastore has created its own schema in the `metastore` database, restoring a 1.x dump over it fails: the old upgrade script then stops with `relation "CATALOG_PARAMS" already exists`, and the metastore does not start. The `--clean` option of `pg_restore` does not fix that. If you already ran `just up`, empty the database first (this deletes only the metastore, which you are replacing):

    ```bash
    docker compose stop hive-metastore
    just psql -c 'DROP DATABASE metastore WITH (FORCE)'
    docker compose run --rm --no-deps postgres-init
    ```

    Then run the restore command above again.

## 5. Start 2.0 and copy the objects {#copy-objects}

Start the stack. The metastore upgrades the restored schema while it starts:

```bash
just up
docker compose logs hive-metastore | grep -E 'Upgrading from|Metastore schema is ready' | tail -n 2
docker compose exec -T postgres psql -U metastore -d metastore -Atc 'SELECT "SCHEMA_VERSION" FROM "VERSION"'
```

The log shows the upgrade steps and the last query prints the new schema version. The tables are registered now, but the bucket is still empty. The objects are copied with `rclone`, from the same pinned image (`S3_CLI_IMAGE` in `versions.env`) that [Known limitations](../reference/known-limitations.md#explicit-location) uses. The credentials travel in environment variables, not in a config file, and are never written on a command line.

MinIO's data directory is not plain files: it must be served by a MinIO. Start your old MinIO **alone**, from the image 1.x itself uses, on the 2.0 client network and without publishing any port, so that it cannot clash with RustFS on 9000. Its image is no longer available from Docker Hub, so check that you have it before you go on, and do not remove it until the migration is verified. The image is read from the configuration of your 1.x checkout (the one that was running), not guessed from the local tags, and a newer MinIO must not touch this data: a newer release can migrate the on-disk format and make the rollback impossible.

Paste the block below in a shell you can keep open, and read the output of each check. Nothing in it ends the shell: if a check fails, stop and fix it before you run the next block.

```bash
cd ~/FlumenData
OLD_ENV="$HOME/FlumenData-1x/.env"
d="$(cd ~/FlumenData-1x && sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
OLD_DATA="$(cd ~/FlumenData-1x && realpath -m -- "$d")"
OLD_MINIO_IMAGE="$(cd ~/FlumenData-1x && docker compose -f docker-compose.tier0.yml config --images | grep minio)"
echo "1.x data:  $OLD_DATA/minio"
echo "1.x image: $OLD_MINIO_IMAGE"
ls "$OLD_DATA/minio"
docker image inspect --format '{{.Id}}' "$OLD_MINIO_IMAGE"
```

`ls` must list the bucket directories of 1.x (`lakehouse`, `storage`, ...), and `docker image inspect` must print an image ID. If either fails or prints nothing, **stop here**: the path or the image is wrong (an empty `DATA_DIR` in the 1.x `.env`, a `DATA_DIR` that is relative to another directory, or an image that was removed). Do not run the next block until both work. Then start MinIO:

```bash
export MINIO_ROOT_USER="$(sed -n 's/^MINIO_ROOT_USER=//p' "$OLD_ENV")"
export MINIO_ROOT_PASSWORD="$(sed -n 's/^MINIO_ROOT_PASSWORD=//p' "$OLD_ENV")"
docker run -d --pull never --name flumendata-minio-1x --network flumendata_net \
  -e MINIO_ROOT_USER -e MINIO_ROOT_PASSWORD \
  --mount type=bind,src="$OLD_DATA/minio",dst=/data "$OLD_MINIO_IMAGE" server /data
```

`--mount` is used instead of `-v` because it fails when the source path does not exist, where `-v` would silently create an empty directory owned by root. `--pull never` makes Docker use the local image only.

MinIO writes its own bookkeeping files inside the data directory while it runs, so the directory is not byte for byte the same afterwards; the objects are not changed. Now define a helper that runs `rclone` with two remotes, `old` (MinIO) and `new` (RustFS, with the workload key of the new `.env`, which has write access to the buckets in `S3_BUCKETS`), and copy:

```bash
export RCLONE_CONFIG_OLD_ACCESS_KEY_ID="$MINIO_ROOT_USER"
export RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY="$MINIO_ROOT_PASSWORD"
export RCLONE_CONFIG_NEW_ACCESS_KEY_ID="$(sed -n 's/^S3_ACCESS_KEY=//p' .env)"
export RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY="$(sed -n 's/^S3_SECRET_KEY=//p' .env)"
fd_rclone() {
  docker run --rm --user 65534:65534 --network flumendata_net \
    -e RCLONE_CONFIG_OLD_TYPE=s3 -e RCLONE_CONFIG_OLD_PROVIDER=Minio \
    -e RCLONE_CONFIG_OLD_ENDPOINT=http://flumendata-minio-1x:9000 \
    -e RCLONE_CONFIG_OLD_ACCESS_KEY_ID -e RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY \
    -e RCLONE_CONFIG_NEW_TYPE=s3 -e RCLONE_CONFIG_NEW_PROVIDER=Other \
    -e RCLONE_CONFIG_NEW_ENDPOINT=http://rustfs:9000 -e RCLONE_CONFIG_NEW_NO_CHECK_BUCKET=true \
    -e RCLONE_CONFIG_NEW_ACCESS_KEY_ID -e RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY \
    "$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)" "$@"
}
fd_rclone lsd old:
for b in lakehouse storage; do
  fd_rclone copy "old:$b" "new:$b" --stats-one-line -v
  fd_rclone check "old:$b" "new:$b"
done
```

`lsd` lists the buckets of the old MinIO. `copy` does not delete anything on either side, so you can run it again; `check` compares the two sides and must end with `0 differences found`. The `NO_CHECK_BUCKET` setting stops rclone from trying to create buckets, which the workload key may not do: the buckets are created by `just up`. If your 1.x had other buckets, add their names to `S3_BUCKETS` in `.env`, run `just up` again (the one-shot `storage-init` creates them and extends the workload policy) and copy them the same way.

When every copy is checked, remove the temporary MinIO and wipe the credentials and the helper from your shell:

```bash
docker rm -f flumendata-minio-1x
unset MINIO_ROOT_USER MINIO_ROOT_PASSWORD
unset RCLONE_CONFIG_OLD_ACCESS_KEY_ID RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY
unset RCLONE_CONFIG_NEW_ACCESS_KEY_ID RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY
unset -f fd_rclone
```

Run the same block if any command above fails, before you try again: a temporary MinIO that is left on `flumendata_net` blocks `just down`. After that, paste the earlier blocks again to restart from a clean state.

## 6. Table locations {#table-locations}

List where the metastore thinks the data is. The Hive image has no `metatool` script, so the command runs its class directly:

```bash
fd_metatool() {
  docker compose run --rm --no-deps -T --entrypoint /bin/bash hive-metastore -c \
    'export HADOOP_CLASSPATH="/opt/hive/conf:/opt/hive/lib/*"; exec /opt/hadoop/bin/hadoop jar /opt/hive/lib/hive-standalone-metastore-server-*.jar org.apache.hadoop.hive.metastore.tools.metatool.HiveMetaTool "$@"' metatool "$@"
}
fd_metatool -listFSRoot 2>&1 | grep -A5 'Listing FS Roots'
```

With the default 1.x setup you see locations such as `s3a://lakehouse/warehouse/<database>.db`. They already match 2.0 and you can go to the next step.

If the bucket or the warehouse path of 1.x was different (for example you had set `MINIO_BUCKET=mydata`), copy that bucket into `lakehouse` (`fd_rclone copy old:mydata new:lakehouse`, in [step 5](#copy-objects) before the cleanup block, while the old MinIO and `fd_rclone` still exist) and rewrite the locations. The `-dryRun` flag only prints what would change; `-serdePropKey path` also rewrites the `path` property that Spark stores for each table:

```bash
fd_metatool -updateLocation s3a://lakehouse s3a://mydata -serdePropKey path -dryRun 2>&1 | grep -E '^(old|Found)'
fd_metatool -updateLocation s3a://lakehouse s3a://mydata -serdePropKey path 2>&1 | grep -E '^Updated'
docker compose restart hive-metastore
```

The metastore reads the new locations from its database on the next start. Delta logs use relative paths, so the files themselves need no change.

## 7. What changes for tables created by 1.x {#old-tables}

Reading, inserting, updating, time travel and `OPTIMIZE` work as before. Two limitations from the 2.0 metastore apply to what 1.x created; both are described in [Known limitations](../reference/known-limitations.md):

- **Managed tables of 1.x cannot be renamed or truncated.** The 1.x metastore stored the tables that Spark created as `EXTERNAL`. They keep that type, so `ALTER TABLE ... RENAME TO` is refused with `New location ... already exists` and nothing changes, and `TRUNCATE TABLE` is refused. See [Known limitations](../reference/known-limitations.md#pre-1-7-tables). To rename or convert a table, copy it with `CREATE TABLE new USING DELTA AS SELECT * FROM old` into a database without `LOCATION` and drop the old one.
- **Databases created with an explicit `LOCATION`** (the 1.x documentation did this: `CREATE DATABASE x LOCATION 's3a://lakehouse/warehouse/x.db'`) keep the behaviour described in [Databases with an explicit LOCATION](../reference/known-limitations.md#explicit-location): `DROP` of a managed table leaves its files, a rename reads empty, and creating a dropped name again is blocked until you delete the leftover files. Reading and writing work. Create new databases without `LOCATION`.

## 8. Verify {#verify}

Open a Spark session through Spark Connect as in the [Quick start](quickstart.md) and run:

```python
spark.sql("SHOW DATABASES").show()
spark.sql("SHOW TABLES IN quickstart").show()
spark.sql("SELECT count(*) FROM quickstart.customers").show()
spark.sql("DESCRIBE HISTORY quickstart.customers").show()
```

Replace `quickstart` and `customers` with one of your own databases and tables. `SHOW DATABASES` must list every database of 1.x, the count must match what you had, and `DESCRIBE HISTORY` (or `VERSION AS OF 1`) shows that the Delta history came across. Then run the smoke tests on the idle stack:

```bash
just test
```

The tests write only under `fdsmoke/` and in databases named `fdsmoke_*`, so they leave your tables alone. Do not delete anything of 1.x before all of this passes.

## 9. Roll back {#roll-back}

!!! warning "1.x is exposed on the network"
    1.x publishes its services on every interface of the host with its default, public passwords. Roll back only on a host whose network you trust, and stop 1.x again (`make down`) as soon as you do not need it.

Nothing in the steps above changes the 1.x PostgreSQL volume (`flumen_postgres_data`) or the bucket files under `$DATA_DIR/minio`. To go back:

```bash
cd ~/FlumenData
just down
cd ~/FlumenData-1x
make up
```

`just down` removes the 2.0 containers and keeps its data. `make up` (or `python3 flumen up`) starts 1.x as before. 2.0 keeps its own data (`$DATA_DIR/rustfs` and the `postgres-data` volume), so you can try again later: `just clean --data` deletes it (and every other named volume of 2.0) when you want a clean start, **including your notebooks** in `$DATA_DIR/notebooks`.

## 10. Retire 1.x {#retire-1x}

Do this only after 2.0 is verified ([step 8](#verify)) and you have decided not to go back. It cannot be undone. The old MinIO is an old release with known vulnerabilities and runs as root, and the 1.x checkout holds default passwords, so keep none of it longer than you need.

```bash
cd ~/FlumenData-1x
OLD_MINIO_IMAGE="$(docker compose -f docker-compose.tier0.yml config --images | grep minio)"
d="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
OLD_DATA="$(realpath -m -- "$d")"
echo "$OLD_MINIO_IMAGE" "$OLD_DATA/minio"
ls -ld "$OLD_DATA/minio"
```

The lines above print what is about to be removed: read them before you go on. If `OLD_DATA` is empty or `ls` finds no directory, stop here and fix the values. Run the next block in the same shell, only if the output above is what you expect:

```bash
docker image rm "$OLD_MINIO_IMAGE"
docker volume rm flumen_postgres_data
[ -n "$OLD_DATA" ] && [ -d "$OLD_DATA/minio" ] && sudo rm -rf "$OLD_DATA/minio"
```

`docker volume rm` fails while a container still uses the volume, which is the safe outcome. The MinIO files are owned by root, so removing them needs `sudo`; the guard skips the `rm` when the path is empty or missing.

Step 10 leaves some things on purpose. Keep `$OLD_DATA/notebooks`: your 1.x notebooks live there, and 2.0 JupyterLab reads `DATA_DIR/notebooks`. If the 2.0 `DATA_DIR` is the same directory, they are already in place; otherwise copy them into the 2.0 `DATA_DIR/notebooks`. JupyterLab runs as `HOST_UID`, so files written by 1.x as another user (for example root) must be handed over to you first: see the block below, which resolves the path the way this step does. If the 2.0 `DATA_DIR` is the same directory as the 1.x one and 1.x left `notebooks` owned by root, `just init` (step 3) fails at `chmod 700`: run the block below **before** `just init` in that case. `just clean --data` deletes that directory, so copy anything you want to keep elsewhere before you use it. The 1.x volumes `flumen_spark_conf`, `flumen_spark_ivy`, `flumen_spark_work`, `flumen_spark_logs` and `flumen_superset_home`, and the 1.x images (`flumendata/hive`, `flumendata/spark`, `flumendata/jupyterlab`, `flumendata/superset`, `trinodb/trino`, `postgres`), hold caches, logs and configuration that 2.0 does not use, and the Superset data is in the backup from [step 2](#back-up). `docker volume ls --filter name=flumen_` and `docker image ls` show them; remove them by name with `docker volume rm` and `docker image rm` when you want the disk space back.

```bash
cd ~/FlumenData-1x
d="$(sed -n 's/^DATA_DIR=//p' .env | head -n 1)"
d="${d/#\~/$HOME}"
NB="$(realpath -m -- "$d")/notebooks"
ls -ld "$NB"
[ -d "$NB" ] && sudo chown -R "$(id -u):$(id -g)" "$NB"
```

Read the `ls` line first: it must be the notebooks directory you mean to keep. If 2.0 uses another `DATA_DIR`, copy the files into its `notebooks` directory and run the same `chown` on that path.

Then delete the backups when you no longer need them (`superset.dump` holds secrets, so do not keep it longer than the Superset data it protects) and, last, the 1.x checkout together with its `.env`. **If `DATA_DIR` in the 1.x `.env` points inside the checkout** (for example `./data`), move `notebooks` and anything else you want to keep out of it first: `rm -rf ~/FlumenData-1x` deletes everything under it.

```bash
rm -rf ~/flumendata-1x-backup
cd ~
rm -rf ~/FlumenData-1x
```

If you used another path for the backups or the checkout, use yours.

## Next steps {#next-steps}

- [Quick start](quickstart.md): a first session on 2.0.
- [JupyterLab](../services/jupyterlab.md), [Trino](../services/trino.md) and [Superset](../services/superset.md): the notebook, SQL and BI tools of 2.0, which replace those of 1.x.
- [Architecture](architecture.md): what runs where in 2.0.
- [Known limitations](../reference/known-limitations.md): the two limitations that apply to old tables.
