# ADR-012: Unity Catalog OSS 0.8 proof of concept and the go/no-go

| | |
|---|---|
| Status | Accepted (2026-12-20, owner confirmed the no-go): no-go as the default catalog of 2.0; the `uc` profile stays as an experiment |
| Date | 2026-12-20 |
| Tasks | 5.3 (proof of concept); 2.6 (Spark 4.3, Delta 4.5, the connector jars) |

## Context

[ADR-002](0002-hive-metastore-catalog.md) chose the Hive Metastore for phases 1 to 4 and left Unity Catalog (UC) as a proof of concept in phase 5, because open-source Trino removed its UC integration in version 473 and UC has to be evaluated in isolation before it can become the default. Task 5.3 is that evaluation. The question it answers: should UC replace the Hive Metastore as the catalog of FlumenData, be offered next to it, or stay out?

The versions that were tested: Unity Catalog OSS 0.8.0 (server and the Spark connector `unitycatalog-spark_4.3_2.13`), Spark 4.3.0, Delta Lake 4.5.0, Trino 484, PostgreSQL 18.7, RustFS as the object storage.

## What was tested

The `uc` profile runs the UC server (1 GB limit) next to the core stack. The server keeps its metadata in the stack's PostgreSQL (its own database and role, schema created by the server's own `--upgrade-schema` step), stores managed tables on RustFS, and is reachable only on the engine network: it publishes no port and the gateway does not route it. A Spark Connect session registers the catalog itself (`spark.sql.catalog.uc = io.unitycatalog.spark.UCSingleCatalog`); the cluster configuration does not mention UC, so `spark_catalog` (Hive Metastore and Delta) is untouched. The QA run (`just up uc sql`, `just test -m "not large"`, log `5.3-qa-2-20261220-125947.log`) gave 167 passed, 3 xfailed (the known explicit-`LOCATION` limitation) and 0 failed; the `large` module was not run with `uc`.

| Question | Result |
|---|---|
| Three-level names through Spark Connect, next to the Hive Metastore in one session | Works. `SELECT ... FROM uc.schema.t JOIN spark_catalog.db.t`, `CREATE TABLE ... AS SELECT` in both directions and `USE uc` all work. `spark_catalog` stays the default catalog |
| Managed Delta tables on RustFS | Works, with no `LOCATION`: the table lives under `s3://lakehouse/uc/__unitystorage/catalogs/<id>/tables/<id>`. UC makes it a *catalog-managed* table (Delta reader version 3 with the features `catalogManaged`, `rowTracking`, `deletionVectors`, `columnMapping` by name, `v2Checkpoint`, `inCommitTimestamp`). Commits go through the catalog (`_delta_log/_staged_commits/`) |
| DML and table operations | `INSERT`, `UPDATE` (deletion vectors), `DELETE`, `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `OPTIMIZE`, `RESTORE`, `VACUUM`, `ALTER TABLE ADD COLUMNS` and `DataFrame.saveAsTable` work |
| External tables | Work under an external location (`s3://lakehouse/uc-external/`). UC accepted one created under the *managed* root, which its documentation says it refuses; one outside any external location is refused with `S3 bucket configuration not found` |
| Dropping tables | A managed table's files are deleted by the server's cleanup worker about three minutes after the drop (`server.storage-cleanup.initial-delay` plus the worker interval); an external table's files are never touched. `DROP SCHEMA` without `CASCADE` refuses while tables exist |
| State | The credential, external locations and catalog survive `down` and `up` (they live in PostgreSQL) |
| Trino 484 | **Does not see UC.** No Trino catalog for UC exists (open-source Trino removed the integration in 473), so `SHOW CATALOGS` has no `uc` and `uc.schema.t` fails with `Catalog 'uc' not found`; this is true by construction, not a measured limit. What was tested: (1) **Spark** registering the path of a managed UC table in the Hive Metastore (`CREATE TABLE ... LOCATION`) fails with Delta's `DELTA_PATH_BASED_ACCESS_TO_CATALOG_MANAGED_TABLE_BLOCKED` (the error is Spark's Delta, not Trino's). (2) **Trino's own Delta connector** (`delta` catalog, schema `fdsmoke_uctrino`) pointed at the path of a managed UC table and at the path of an external UC table: `system.register_table` answers `register_table procedure is disabled` (the stack's Trino keeps it off), and `CREATE TABLE ... WITH (location = ...)` over each path answers `Using CREATE [OR REPLACE] TABLE with an existing table content is disallowed, instead use the system.register_table() procedure`. So neither path was read by Trino; what Trino would do with the procedure enabled was not tested. (3) The location of an external UC table registered in the Hive Metastore **from Spark** (`CREATE TABLE spark_catalog... USING DELTA LOCATION`) is read by Trino (a plain Delta table), and a copy made with `CREATE TABLE spark_catalog... AS SELECT` is readable too. The Iceberg REST route that UC exposes was not tried |
| Superset | Reads only through Trino, so it sees exactly what Trino sees: nothing of UC |
| Credentials | See below |
| Memory | See below |

### Credential vending and least privilege

The server can hand temporary credentials to clients (`temporary-table-credentials`, `temporary-path-credentials`). With the default `server.s3-compatible-storage.static-key-vending=endpoint-only` it sends only the endpoint and the path-style flag: `aws_temp_credentials` is `null` and the client brings its own S3 key. FlumenData keeps that default, so Spark keeps using the workload key from its environment, and **UC grants are not enforced in storage**: any client that holds the S3 key reads every object, whatever UC says. The alternative `static-key` would hand out the same unscoped key pair to every caller.

With an STS credential (`role_arn` and `sts_endpoint` pointing to RustFS) the server returned temporary credentials with an access key, a secret and a session token, valid for one hour. A `ucsts` catalog on that credential created, wrote and read a managed table through Spark. What was **not** verified: that RustFS applies a session policy to narrow those credentials to one table path, and that Spark used the vended token and not its own environment key. Without both, STS vending changes the lifetime of the credentials but not who can read what.

The recipe of the STS probe (REST calls from inside the cluster network, with the workload key, then removed): `POST /credentials` with `purpose: STORAGE` and `s3_compatible_access_key` holding the key pair plus `role_arn: arn:aws:iam:::role/uc-tables` and `sts_endpoint: http://rustfs:9000`; `POST /external-locations` over `s3://lakehouse/uc-sts` with that credential, the endpoint and `path_style_access: true`; `POST /catalogs` with that `storage_root`; then `POST /temporary-path-credentials` for a path under it. The bootstrap does not offer this variant: it was not verified end to end.

The server stores the S3 secret encrypted in PostgreSQL (the key is `UC_CREDENTIAL_ENCRYPTION_KEY`, generated by `scripts/gen-secrets.sh`). The bootstrap that creates the credential runs as a Compose `post_start` hook (see "Deviation from ADR-005" below) and receives the S3 key in the environment of that hook only: it is in neither the container's configured environment nor the server process's environment (checked on the running container).

### Variables

The server reads every environment variable `UC_<KEY>` as one of its settings. Two are meant for it and keep that form: `UC_DB_PASSWORD` and `UC_CREDENTIAL_ENCRYPTION_KEY` in `.env` (generated by `scripts/gen-secrets.sh`; Compose passes them as `UC_HIBERNATE_CONNECTION_PASSWORD` and `UC_SERVER_CREDENTIAL_ENCRYPTION_KEY`, which the server reads). FlumenData's own variables use the prefix `FD_UC_` so that a future server setting cannot pick them up: `FD_UC_CATALOG`, `FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT` (the catalog name and the managed and external storage roots), `FD_UC_HOST` and `FD_UC_PORT` (where the healthcheck and the bootstrap reach the API, default `127.0.0.1:8080`), `FD_UC_JAVA_OPTS` and `FD_UC_SKIP_SCHEMA_UPGRADE`. The entrypoint removes them from the environment before it starts the JVM.

### Deviation from ADR-005 decision 4

[ADR-005](0005-compose-include-profiles.md) decision 4 makes init work a one-shot service that a long-running service consumes with `depends_on: condition: service_completed_successfully`. The catalog bootstrap does not follow it, for this reason: it needs the server's API, so the one-shot has to run after the server, and no service of the profile can depend on it. As a separate service it ended in `container flumendata-unity-catalog-init-1 exited (0)` and `just up` failed with `error: recipe up failed with exit code 1` (logs `5.3-explore-a-20261220-110148.log` lines 30 and 31 and `5.3-explore-b-20261220-111058.log` lines 16 and 17, Compose 5.8.1): `up --wait` treats an exited container that nobody depends on as an error.

The bootstrap is therefore a `post_start` hook of the `unity-catalog` container, which runs `uc-bootstrap` (idempotent) after every start by `up`. A first version ran it as a background process of the entrypoint; the hook replaced it because both conditions that were set for it hold in Compose 5.8.1, tested in a throw-away session (`5.3-fix-2`): `up --wait` fails when the hook exits non-zero (`unity-catalog hook exited with status 3`, exit code 1), and the hook's `environment` is separate from the container's, so the S3 key is not in the container's configuration. The alternative that was not taken is a `pre_start` init container, which would run before the API exists.

The hook runs when `up` starts or recreates the container, not when `up` finds it running, so it is not a retry loop. Tested with a hook that fails (a storage root that the bootstrap rejects, in a throw-away override file; logs `5.3-fix-7` and `5.3-fix-8`): the first `up` recreated the container and returned 1 with the line `unity-catalog hook exited with status 1: uc-bootstrap: a value has a character that needs JSON escaping`; the same `up` again, with nothing changed, returned 0 within seconds and did not run the hook, because the container was running and healthy (the catalog `uc` persists in PostgreSQL after the first successful start). The retry after a failure is `docker compose --profile uc up -d --wait --force-recreate unity-catalog`, which runs the hook again even with an unchanged configuration (it also starts the idempotent `postgres-init` and `storage-init` again; `--no-deps` recreates only the server). A hook that succeeds prints nothing in the output of `up`. A change to the hook's `environment` (for example a rotated S3 key) changes the service's configuration hash (`docker compose config --hash` gives a different value), so the next `just up uc` recreates the container and the hook stores the new key. The hook inherits the container's environment, so `FD_UC_CATALOG` is defined once, in the service block (a hook that printed it showed its value, `5.3-fix-8`).

The consequence: after the first successful start, a bootstrap that fails (for example after the S3 key or the encryption key changed) fails `just up` and shows in its output; it does not appear as an unhealthy container, because the healthcheck only requires that the catalog exists, and that persists in PostgreSQL. On the very first start there is no catalog yet, so the container is not healthy either. The hook does not run again when Docker restarts the container by itself; the catalog is then already there.

### Authentication and authorization

The profile runs with `server.authorization=disable`: the API has no login, and what protects it is the network (engine network only, no published port, not routed by the gateway). Anyone who can reach port 8080 from that network can read and change the catalog, including the stored credential definitions (the secret itself is never returned).

Authorization was probed with `UC_SERVER_AUTHORIZATION=enable` and no identity provider. UC 0.8.0 starts, answers `401 UNAUTHENTICATED` to a request without a token and to a wrong token, and accepts the admin token that the server's `AdminTokenCommand` (the `bin/uc-admin-token` of the upstream tree) signs with its own key, so the mechanism is usable. It is not plumbed in FlumenData, for four reasons:

- The signing key is generated at start into the in-memory `etc/conf`, so the admin token dies with every restart. A stable key (`server.token-signing-private-key-file`, a generated secret) is needed first.
- The healthcheck, the bootstrap and the Spark catalog (`spark.sql.catalog.uc.token`) would each need a token, and the Spark Connect server has no place to keep one per user: the token is a session setting, so every client would put it in its own session.
- Per-user tokens come from an external OAuth identity provider; UC has no password login.
- Authorization on would protect the API and the grants inside it, not the files on RustFS (see the credential section above).

This is why the gateway does not route UC and why the decision treats authorization as unfinished.

### Memory

| Measurement | Idle | After use | Limit |
|---|---|---|---|
| Exploration runs (developer host, the tables and queries of this task) | 328 to 358 MiB | 357 to 408 MiB; 500 MiB cgroup peak (524189696 bytes, with page cache) | 1 GiB |
| QA run (`just up uc sql`, `-m "not large"`) | 360 MiB | 364 MiB after the suite; cgroup peak 387100672 bytes (369 MiB) | 1 GiB |

The 1 GB row of the plan (section 4.1) holds: the JVM options bound the heap to 512 MB and the off-heap areas, and the working set stays under half of the limit.

Which profiles can run beside `uc`, in the plan's own frame (sum of limits against 16 GiB): the core with `uc` is 13 GiB (15 GiB with the tests container) and fits; the core with `uc` and `sql` is 16 GiB, the same as the core with `bi`; the core with `uc` and `orchestration` is about 14.6 GiB (12 + 1 + 1.5 + 0.06 for the socket proxy; 16.6 GiB with the tests container); the core with `uc` and `bi` is 17 GiB (12 + 1 + 3 for Trino + 1 for Superset), over 16 GiB. QA ran the `sql` combination on a 24 GiB host and did not capture the whole-VM figure.

### Operational findings

- The upstream image (Alpine 3.20, whose support ended in April 2026, Java 17, a 1.1 GB source tree with a Coursier cache) is not used. The FlumenData image takes the 281 jars of the server's classpath from it at build time (in a build stage with no network), flattened, onto the pinned Temurin 21 JRE of the Hive image. The server runs on Java 21 without problems. The image is 837 MB. `images/unitycatalog/classpath-amd64.txt` and `classpath-arm64.txt` list the sha256 and the name of every jar in the order of the upstream classpath, one list per architecture because the two manifests of the pinned index differ in one jar (the brotli4j native library of the platform; the other 280 are identical). The build picks the list by `TARGETARCH` and fails when the extracted jars differ from it (a bump of `UNITYCATALOG_IMAGE` shows which jars changed in the diff of these files, regenerated for both architectures by `scripts/uc-classpath.sh`, which creates containers without starting them and needs no emulation), and the server starts with that order (two class sets exist in two jars, `commons-logging` and `spring-jcl`, so the order is part of the behaviour). The arm64 list was checked against the arm64 manifest of the pinned index, but no arm64 build was run (the test host has no arm64 emulation): only `linux/amd64` is tested.
- The server cannot start on a read-only `etc/conf`: without a signing key file it writes a key pair there. The container mounts a small tmpfs for it, so the pair is regenerated at every start (it signs tokens, which authorization-off never issues).
- No new jar was needed for Spark: the connector (`unitycatalog-spark_4.3_2.13-0.8.0.jar`) needs only classes that Spark and the Delta jars already ship. Its declared Maven dependencies (`jackson-dataformat-xml`, the ANTLR tool, `woodstox`, `jackson-databind-nullable`) are not referenced by its classes, and its client and hadoop jars are the same files (same sha256) as the two UC jars Delta 4.5.0 already needs.
- The server logs a `403` when it asks RustFS for the bucket region (the workload key cannot call `GetBucketLocation`) and uses `us-east-1`; and a warning from the Iceberg `S3FileIO` classes it ships. Both are harmless.
- The healthcheck is a real API call and also requires the catalog `uc`, and the bootstrap is a hook that `up` waits for, so `up --wait` returns only once the bootstrap (credential, two external locations, catalog) has finished.
- Trivy on the image: no CRITICAL and no OS-package finding; 8 HIGH findings, all in jars of the server's own classpath (Jackson 2.18.10, guava 33.6.0-jre, snappy-java 1.1.10.4). They have the IDs that the accepted-findings table already holds for Spark and Hive, and are accepted under a new condition, H13 (internal network only, no published port, not routed by the gateway), in [the compatibility page](../reference/compatibility.md#accepted-trivy-findings-in-the-built-images). Replacing the jars would need new pins.

## Decision

1. **No-go as the default catalog of 2.0.** The Hive Metastore stays the catalog of Spark, Trino, Superset, Airflow and the tests.
2. **The `uc` profile stays in the repository as an experiment**, off by default, documented as experimental, and tested by `tests/test_16_unity_catalog.py` when it runs.
3. **Reasons:**
   - Trino, and therefore Superset, cannot see UC. FlumenData's SQL and BI path is Trino; a catalog that only Spark reads would split the lakehouse in two.
   - Catalog-managed tables are readable only through the catalog and only by engines that implement the UC commit protocol. In this stack that is Spark alone.
   - UC grants are not enforced where the data is. With one S3 key for the whole workload the catalog is a naming and metadata layer, not an access control layer.
   - Authorization needs plumbing that FlumenData does not have (see above), and the server is a young project: 0.8.0, with a server image that still ships on an end-of-life base.

## What would change the answer {#what-would-change-the-answer}

- Trino (open source) reading UC, either through a UC connector or through the Iceberg REST endpoint that UC exposes, with Delta tables readable that way.
- UC vending credentials scoped to a table path on an S3-compatible store, with RustFS enforcing the scope (a session policy test that passes).
- A documented way to run the server with authorization on, a stable signing key and service credentials for the Spark, healthcheck and bootstrap roles, without an external identity provider.
- A UC release that the project calls stable, and an official server image on a supported base.

## Migration path if the answer becomes go

1. Keep the Hive Metastore running. Create the catalog with the `uc` profile and register the existing Delta tables in it as *external* tables at their current location (an external location over `s3://lakehouse/warehouse/`), so no data moves. Managed tables of UC are for new data: moving an existing table means `CREATE TABLE uc... AS SELECT`.
2. Move the writers (notebooks, Declarative Pipelines, Airflow tasks) to three-level names, one schema at a time, and set `spark.sql.defaultCatalog` last.
3. Point Trino at UC (see the first item above) and move the Superset datasets with it.
4. Turn the server's authorization on and give each role its token (Spark Connect, the gateway, the healthcheck).
5. Retire the Hive Metastore only when nothing reads it. Until then both catalogs describe the same files, and only one engine writes each table.

## What stays in the repository if the answer is no-go (now)

`images/unitycatalog/`, `conf/unitycatalog/`, `compose/uc.yaml`, the UC connector jar in the Spark image (inert until a session declares a catalog), the `unitycatalog` bake target, the `unitycatalog` database and role in PostgreSQL's init, the two secrets in `scripts/gen-secrets.sh`, `scripts/uc-classpath.sh`, the `uc` entry of the scheduled CI, check 4b of the Spark `verify-build.sh`, and `tests/test_16_unity_catalog.py`. None of them is part of the default stack.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Unity Catalog as the default now | Trino and Superset cannot read it; grants are not enforced in storage; authorization is not plumbed |
| Run the upstream server image | Alpine 3.20 is out of support, a 1.1 GB source tree with a build cache, Java 17 |
| `static-key` vending | It would hand the unscoped workload key to every caller of the API |
| Polaris or Lakekeeper (Iceberg REST) | Out of scope: it would change the table format (Delta to Iceberg) and ADR-003 |

## Consequences

Positive:

- The lakehouse stays on one catalog that every engine reads, and the measured cost of UC is known (1 GB limit, about 0.4 GB in use).
- The experiment is reproducible: one profile, one test module, a pinned and scanned image.
- The connector needs no jar beyond what Spark and Delta already ship.

Negative:

- The `uc` profile is a maintenance cost with no default user: the jar pins, the image and the test module have to be kept current.
- Spark registers the catalog in the session, not in the cluster configuration; any client has to declare it.
- Managed UC tables cannot be read by Trino, so enabling the profile does not make them part of the SQL path.
- The experiment gates core upgrades: check 4b of `images/spark/verify-build.sh` fails the build of the core Spark image when a Delta upgrade changes the version of its UC client jars and the connector pins (`UNITYCATALOG_*`) are not bumped in the same change. The connector jar is part of every Spark image, and the UC jars are scanned and accepted with it.
- The bootstrap departs from the one-shot convention of ADR-005 (see "Deviation from ADR-005 decision 4").

Sunset trigger: if keeping `uc` current blocks a Spark or Delta upgrade, or needs a Trivy acceptance for which no fix exists, remove the profile with the list in "What stays in the repository if the answer is no-go (now)" instead of carrying it.

## Implementation

- `images/unitycatalog/` (Dockerfile, flatten, entrypoint, healthcheck, bootstrap, build check, `classpath-amd64.txt`, `classpath-arm64.txt`), `scripts/uc-classpath.sh` (a maintainer tool, no `just` recipe), `conf/unitycatalog/`, `compose/uc.yaml`.
- `docker-bake.hcl` (target `unitycatalog`), `images/spark/` (connector jar, `verify-build.sh` check 4b), `conf/postgres/init-databases.sql`, `scripts/gen-secrets.sh`, `scripts/check-pins.sh`.
- `tests/test_16_unity_catalog.py`.
- [Compatibility matrix](../reference/compatibility.md) for the versions and the accepted findings.

## References

- Unity Catalog 0.8.0: <https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0> and its documentation (configuration, authentication, Delta tables)
- Delta Lake 4.5.0: <https://github.com/delta-io/delta/releases/tag/v4.5.0>
- [ADR-002](0002-hive-metastore-catalog.md), [ADR-003](0003-spark-delta-connect.md), [ADR-008](0008-remote-access.md)
- [Plan, section 3](../roadmap/v2-plan.md)
