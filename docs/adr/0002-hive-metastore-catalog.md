# ADR-002: Hive Metastore as the catalog

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-11 (the transformer decision was added on 2026-12-13, task 1.7) |
| Tasks | 1.4 (image), 1.6 (service), 1.7 (catalog tests and transformer fix), 5.3 (Unity Catalog proof of concept) |

## Context

Spark, Trino (phase 2) and Superset (through Trino) must see the same tables. That needs a shared catalog service with a stable protocol. Two facts drove the choice:

- Open-source Trino removed its Unity Catalog integration in version 473, so a catalog that only Spark understands would leave Trino without Delta tables.
- The Hive Metastore (HMS) is the catalog both engines support for Delta tables, and it needs nothing but PostgreSQL, which the stack already runs.

## Decision

1. **Hive Metastore, standalone, is the catalog of phases 1 to 4.** It runs as its own service on the `cluster` network, stores its schema in PostgreSQL (database `metastore`, its own user) and keeps table data in the `lakehouse` bucket (`spark.sql.warehouse.dir`). Port 9083 is never published.
2. **Unity Catalog OSS is evaluated in phase 5** as an isolated proof of concept (profile `uc`) before it can become the default.
3. **Spark reaches the metastore through a pinned Hive 4 client behind the 4.1 shim.** Spark's built-in Hive client (2.3.x) cannot read tables from a Hive 4 metastore: `get_table` fails with `Invalid method name: 'get_table'`, because the 4.x server dropped the legacy Thrift calls. The Spark image therefore bakes the Hive client jars of the pinned metastore image into `/opt/hive-metastore-client` and uses `spark.sql.hive.metastore.version 4.1` with `spark.sql.hive.metastore.jars path`. `jars=maven` is forbidden by the reproducibility rules and `builtin` does not work.
4. **The Iceberg REST catalog of the official image is disabled** and its jars are pruned. The metastore speaks binary Thrift only.
5. **Hive 4's metadata transformer is disabled** (see the next section).

### The disabled metadata transformer

Hive 4 ships a metadata transformer in the metastore, `MetastoreDefaultTransformer`. It rewrites the tables of clients that do not declare Hive's ACID capabilities. Spark is such a client. With the default transformer, every managed table Spark creates is stored as `EXTERNAL` with `TRANSLATED_TO_EXTERNAL=TRUE` and `external.table.purge=TRUE`.

That breaks two operations, measured on 2026-12-12:

| Operation | Effect with the default transformer |
|---|---|
| `ALTER TABLE ... RENAME TO` | The metastore moves the directory and updates its own location, but Spark keeps the old `path` serde property ([SPARK-31751](https://issues.apache.org/jira/browse/SPARK-31751)). A Parquet table then reads as empty and a Delta table fails with `DELTA_TABLE_NOT_FOUND` or `DELTA_PATH_DOES_NOT_EXIST` |
| `TRUNCATE TABLE` | Refused with `CANNOT_TRUNCATE_EXTERNAL_TABLE` |

The setting `metastore.metadata.transformer.translated.to.external.follows.renames` cannot fix it: it only decides whether the metastore moves the directory, not what Spark stores in `path`.

The fix is `metastore.metadata.transformer.class` in `conf/hive/metastore-site.xml`. The metastore handler trims the class name and creates **no transformer** when the result is empty. The value is **a single space, on purpose**. An empty `<value></value>` does not work: the key is then treated as unset and the metastore falls back to `MetastoreDefaultTransformer` (tested: the table was still translated; a single space was not). A comment in the file marks the space as load-bearing, so nobody "cleans it up".

With the transformer off, a Spark managed table stays `MANAGED_TABLE`, as with Hive 2 and 3: a rename keeps the data, `TRUNCATE` works, and `DROP` of a managed table deletes its data. The metastore accepts such tables because strict managed tables and create-as-ACID are off in the current settings.

Tables created **before** the change (before task 1.7) stay as stored: `EXTERNAL`, translated. Reading, writing and `DROP` (which still purges the data) work as before, `TRUNCATE` stays refused, and a rename is refused by the metastore with `New location for this table ... already exists`; nothing changes and the data stays readable. To rename or convert one, run `CREATE TABLE ... AS SELECT` into a new table and drop the old one. See [Known limitations](../reference/known-limitations.md#pre-1-7-tables).

### What still does not work: databases with an explicit LOCATION

A database created with an explicit `LOCATION` does not get working managed tables. This is a Hive 4.2 limitation, not something a setting can change.

- For a managed data source table, Spark records only the `path` serde property, `<database location>/<table>`, and leaves the table location to the metastore.
- The metastore computes the managed path from the database's *managed* location, and falls back to `<warehouse>/<db>.db`. No metastore setting makes managed tables follow the database `LOCATION`, and Spark's `CREATE DATABASE` cannot set a managed location.
- So the directory the metastore manages and the one Spark writes to differ. `DROP TABLE` leaves the data in place; `ALTER TABLE ... RENAME` makes the table read as empty; and `DROP` followed by `CREATE` with the same name **fails**, because the old directory `<database location>/<table>/` is still there. Delta refuses with `DELTA_CREATE_TABLE_WITH_NON_EMPTY_LOCATION` and Parquet with `LOCATION_ALREADY_EXISTS`.

Three strict `xfail` tests in `tests/test_04_catalog.py` pin this behaviour: *drop removes the data*, *rename keeps the data* and *re-create after drop*. They are strict on purpose: if a future metastore fixes the problem, the suite fails and tells us to remove the limitation.

Workarounds: create databases **without** `LOCATION` (they use the warehouse and everything above works), or give the tables an explicit `LOCATION` (they are `EXTERNAL`: `DROP` keeps the data and rename keeps the location). The recovery for a blocked name is to delete `<database location>/<table>/` with an S3 client using the workload key; the exact steps are in [Known limitations](../reference/known-limitations.md#explicit-location). The notebooks and pipelines of later phases never create databases with an explicit `LOCATION`.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Unity Catalog from phase 1 | Trino no longer integrates with it, so Trino and Superset would lose the Delta tables. It stays a phase 5 proof of concept |
| Iceberg with Lakekeeper or Polaris | Changes the table format of the whole lakehouse. Delta with HMS keeps Trino fully functional for Delta read and write |
| Spark's built-in Hive client against the Hive 4 server | Does not work (`Invalid method name: 'get_table'`) |
| Leaving the default transformer on and avoiding rename and truncate | Users expect rename and truncate to work on managed tables, and a rename that silently empties a table is a data-visibility trap |

## Consequences

Positive:

- One catalog for Spark and Trino, with a standard protocol and an ordinary PostgreSQL backend.
- Managed tables behave as with Hive 2 and 3: rename, truncate and drop work in databases without `LOCATION`.
- The Iceberg REST servlet does not run, so the metastore exposes no HTTP surface.

Negative:

- The 4.1 shim runs against a 4.2 server and 4.2 client jars. It works (the smoke tests cover it), but it is a pinned value that must move with the Spark and Hive groups, and the Spark image build asserts it.
- Databases with an explicit `LOCATION` keep the limitation above. The user has to know it.
- Tables created before task 1.7 cannot be renamed or truncated.
- A `HIVE_*` version bump upgrades the metastore schema automatically and irreversibly on the next `just up`, because the entrypoint runs `schematool -initOrUpgradeSchema` on every start. Take a `pg_dump` first.
- The transformer setting depends on an implementation detail (a single space). A change of the key or of the trimming in a new Hive version would silently re-enable the default transformer; the rename, drop and truncate tests catch it.

## Implementation

- `conf/hive/metastore-site.xml`: the single-space transformer class and the Iceberg switches (`metastore.catalog.servlet.port`, the servlet factory, the compactor optimizer and the housekeeping task list).
- `conf/hive/core-site.xml`: the S3A settings.
- `images/hive/`: the metastore image (non-root user, pruned jars, `schematool -initOrUpgradeSchema` on every start, TCP health check on 9083).
- `compose/catalog.yaml`: the `hive-metastore` service on the `cluster` network, gated on `postgres-init` and `storage-init`.
- `conf/spark/spark-defaults.conf` and `images/spark/`: the Hive client jars and the shim.
- `tests/test_04_catalog.py`: partitioned tables, create, describe and drop cycles, rename and truncate, and the three strict `xfail` tests.
- `scripts/ci/check-hms-log.sh`: fails if the metastore log has a missing class after the suite.
- Versions, the Hive 4 client and the hard conditions H1 to H7 are in the [compatibility matrix](../reference/compatibility.md).

## References

- Hive configuration reference: <https://hive.apache.org/> and the `MetastoreConf` class of the pinned release.
- Spark documentation on Hive tables and the supported metastore versions: <https://spark.apache.org/docs/latest/sql-data-sources-hive-tables.html>
- SPARK-31751: <https://issues.apache.org/jira/browse/SPARK-31751>
- [Plan, section 3 and tasks 1.4, 1.6, 1.7](../roadmap/v2-plan.md)
- [Compatibility matrix](../reference/compatibility.md)
- [Service page: Hive Metastore](../services/hive.md)
