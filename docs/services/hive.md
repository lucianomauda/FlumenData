# Hive Metastore

The Hive Metastore (HMS) is the table catalog of the lakehouse: it stores the databases, tables, columns, partitions and locations that Spark SQL shows in `SHOW DATABASES` and `SHOW TABLES`. The data itself stays in RustFS. The choice of HMS is explained in [ADR-002](../adr/0002-hive-metastore-catalog.md); versions are on the [compatibility page](../reference/compatibility.md).

## How it runs

| Aspect | Value |
|---|---|
| Image | `flumendata.local/hive:<HIVE_VERSION>`, built by `just build` from `images/hive` (`pull_policy: never`); runs as the non-root user `hive` |
| Port | 9083 (Thrift), **never published** to the host |
| Network | `cluster` only: a client container has no route to it, and its name does not even resolve from the client network |
| Database | The `metastore` database and role in PostgreSQL, created by `postgres-init` |
| Storage access | The workload S3 key (`S3_ACCESS_KEY`, `S3_SECRET_KEY`), never the root keys |
| Healthcheck | TCP connection to 9083, which opens only after the schema step finished and the server is up |
| Memory | 1 GiB limit, heap 512 MB (`HADOOP_HEAPSIZE`) |

Only the query engines talk to it: Spark, and Trino when the `sql` or `bi` profile is up (through its `delta` and `hive` catalogs, see [Trino](trino.md#catalogs)); both are on the `cluster` network for that. To look at what it stores, query its database: `just psql -d metastore -c 'SELECT "NAME", "DB_LOCATION_URI" FROM "DBS"'`.

## How Spark connects

Spark's built-in Hive client is too old for this metastore (it fails with `Invalid method name: 'get_table'`). The Spark image therefore carries the Hive jars of the pinned Hive image in `/opt/hive-metastore-client` and drives them through the newest Hive client shim that Spark supports (`SPARK_HIVE_METASTORE_SHIM` in `versions.env`). The configuration is `spark.sql.hive.metastore.jars=path`; the jars are never downloaded at runtime. The driver is the only Spark process that calls the metastore.

## Schema and startup

At every start the image entrypoint runs `schematool -initOrUpgradeSchema` before it starts the server. On an empty `metastore` database it creates the schema; on an older schema it upgrades it; at the current version it does nothing, so restarting never recreates the schema or touches your tables. Nothing else creates tables: DataNucleus auto-creation is off and schema verification is on, so the metastore refuses to start on a missing or different schema. The same entrypoint is why a restored 1.x dump is upgraded rather than re-initialized (see [Upgrading from 1.x](../getting-started/upgrade-from-1x.md)).

New databases and managed tables go under the warehouse, `s3a://lakehouse/warehouse` (a database `sales` gets `warehouse/sales.db`).

## The metadata transformer is disabled

Hive 4 ships a metadata transformer that, by default, rewrites every managed table created by a client without Hive's ACID capabilities, which is what Spark is, into an `EXTERNAL` table with `external.table.purge=TRUE`. Spark then keeps the old path after `ALTER TABLE ... RENAME` and the table reads as empty (or, for Delta, fails), and `TRUNCATE` is refused. FlumenData switches the transformer off in `conf/hive/metastore-site.xml`, so a Spark managed table stays managed, as it did with earlier Hive releases, and rename, drop and truncate work. The reasoning and the alternatives are in [ADR-002](../adr/0002-hive-metastore-catalog.md).

!!! warning "The value is a single space, on purpose"
    `metastore.metadata.transformer.class` is set to one space character. The metastore trims it to the empty string and creates no transformer. Do not "clean it up" to an empty `<value></value>`: an empty value falls back to the default transformer, and the problems above return.

One limitation remains: databases created with an explicit `LOCATION` still cannot rename or drop their managed tables correctly. It comes from how Hive 4 chooses a managed table's directory, and it has workarounds and a recovery procedure in [Known limitations](../reference/known-limitations.md#explicit-location). Tables created before the transformer was switched off also refuse to be renamed ([details](../reference/known-limitations.md#pre-1-7-tables)).

## Configuration and restart

`conf/hive/` (`metastore-site.xml`, `core-site.xml`) is mounted read-only over the copy baked into the image, so an edit applies on restart:

```bash
docker compose restart hive-metastore
```

Passwords never appear in a file: the XML reads `${env.NAME}` from the container's environment, and the service gets only `METASTORE_DB_PASSWORD` and the workload S3 key. The entrypoint also reads `METASTORE_DB_HOST`, `METASTORE_DB_PORT`, `METASTORE_DB_NAME` and `METASTORE_DB_USER` (defaults `postgres`, `5432`, `metastore`, `metastore`). `MALLOC_ARENA_MAX=2` is set on every JVM role: glibc's default of eight malloc arenas per core let the native memory of these JVMs grow run after run on hosts with many CPUs, and two arenas keep it flat.

The image removes the Hadoop and Iceberg jars the metastore does not need, and the Iceberg catalog and property servlets are switched off. The service runs with `cap_drop: ALL`, `no-new-privileges` and a read-only root filesystem.
