# Unity Catalog (experimental)

!!! warning "Experimental, off by default, not part of the lakehouse path"
    The `uc` profile is a proof of concept. The Hive Metastore is, and stays, the catalog of Spark, Trino, Superset, Airflow and the tests. Trino and Superset cannot read Unity Catalog, its grants are not enforced where the data is, and its authorization is not set up. The go/no-go and the evidence are in [ADR-012](../adr/0012-unity-catalog.md): the recommendation is **no-go as the default catalog of 2.0**. Use the profile to try the catalog from Spark, not to hold data you need elsewhere.

Unity Catalog OSS is a catalog with three-level names (`catalog.schema.table`) and its own REST API. In FlumenData it runs as one extra server next to the core stack and is used from Spark Connect only. The Hive Metastore ([Hive Metastore](hive.md)) keeps working next to it, in the same session. Versions are on the [compatibility page](../reference/compatibility.md).

## Start it

```bash
just up uc
just up uc sql
```

`just up uc` starts the core plus the server and builds its image the first time (`flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, from `images/unitycatalog`). It returns when the server is healthy, which means the API answers and the catalog `uc` exists. `just up uc sql` adds Trino, which still cannot read Unity Catalog (see [Limits](#limits)). `just init` generates the two secrets the profile needs, and `just down` stops it; its data stays in PostgreSQL and RustFS.

## How it runs {#how-it-runs}

| Aspect | Value |
|---|---|
| Image | `flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, built by `just build` from `images/unitycatalog` (`pull_policy: never`); the jars of the upstream server on the Temurin 21 runtime of the Hive image; non-root user `uc` (uid 10005) |
| Port | 8080 (REST API), **never published** to the host and **not routed by the gateway** |
| Network | `cluster` only: Spark Connect, the driver and the executors reach it as `unity-catalog:8080`; a client container (JupyterLab, the tests, Airflow) has no route to it and goes through Spark Connect |
| Metadata | The `unitycatalog` database and role in PostgreSQL, created by `postgres-init`; the schema is created and upgraded by the server's own `--upgrade-schema` step at every start |
| Storage | Managed tables under `s3://lakehouse/uc/`, external tables under `s3://lakehouse/uc-external/`, on RustFS, with the workload S3 key (`S3_ACCESS_KEY`, `S3_SECRET_KEY`), never the root keys |
| Bootstrap | An idempotent `uc-bootstrap` that Compose runs as a `post_start` hook of the container each time `up` starts or recreates it: the storage credential `rustfs`, the external locations `lakehouse` and `lakehouse-external`, and the catalog `uc` (storage root `s3://lakehouse/uc`) |
| Classpath | `images/unitycatalog/classpath-amd64.txt` and `classpath-arm64.txt` (sha256 and name of every jar, in the order of the upstream classpath; one list per architecture because one native jar differs), the one of the platform being built installed as `/opt/unitycatalog/classpath.txt`; the build fails when the extracted jars differ from it, and the server starts with that order |
| Healthcheck | A real API call: the list of catalogs answers 200 and contains `uc` (`FD_UC_CATALOG`) |
| Hardening | `cap_drop: ALL`, `no-new-privileges`, read-only root filesystem, a 64 MB `/tmp` tmpfs |
| Memory | 1 GiB limit, heap 512 MB; see [Memory](#memory) |

The bootstrap is not a one-shot service, which departs from the convention of ADR-005: it needs the server's API, so nothing could depend on it, and `up --wait` reports an exited one-shot that nobody consumes as an error ([ADR-012](../adr/0012-unity-catalog.md), "Deviation from ADR-005"). As a hook it has three consequences.

- If it fails, `just up` fails and the error line is in the output of `up` (not in `just logs unity-catalog`; the output of a hook that succeeds is not shown). After the first successful start the container does not show as unhealthy, because the catalog persists in PostgreSQL. On the very first start, with no catalog yet, the healthcheck cannot pass either.
- It runs only when `up` starts or recreates the container. A second `up` that finds the container running and healthy does not run it again, so a repeated `just up uc` does not retry a failed bootstrap (tested: after a failing hook, the same `up` again returned 0 in seconds and did not run the hook). To retry, force the restart: `docker compose --profile uc up -d --wait --force-recreate unity-catalog`. It recreates the server and starts the idempotent `postgres-init` and `storage-init` again; add `--no-deps` to recreate only the server. A change to the hook's environment, for example a rotated S3 key, changes the service's configuration, so `just up uc` recreates the container and the hook runs.
- It does not run again when Docker restarts the container by itself.

The S3 workload key is in the environment of the hook only, not in the container's configuration or in the server process; the server stores the secret encrypted in PostgreSQL.

The image takes the jars of the upstream server at build time, in a build stage with no network. After a change of `UNITYCATALOG_IMAGE` in `versions.env`, regenerate both lists with `scripts/uc-classpath.sh`, review the diff (it shows which jars changed) and rebuild with `just build unitycatalog`. The script is a maintainer (version-researcher) tool, like the helpers in `scripts/ci/`: it has no `just` recipe, it creates containers of the pinned image for each platform without starting them (`docker create --platform`, `docker cp`), and it needs no emulation, so it gives the same result on any machine. On arm64 the build selects the arm64 list; that list was checked against the arm64 manifest of the pinned image, but an arm64 build has not been run yet (it needs an arm64 host or an emulator), so only `linux/amd64` is tested.

## What protects it

Authorization is off (`server.authorization=disable` in `conf/unitycatalog/server.properties`): the API has no login. What protects it is the network. Only containers on the `cluster` network can reach port 8080, nothing is published on the host, and the gateway does not route it. Anyone who gets a process onto that network, or a Spark Connect session, can read and change the catalog. Spark Connect itself has no authentication, so reaching it already means that ([Remote access](../getting-started/remote-access.md)). The same holds on a WSL2 host, a bare-metal Linux machine and a headless server on the LAN: the server is never reachable from another machine, except through a Spark Connect session, which LAN clients with the gateway token also get ([H13](../reference/compatibility.md)). On the Docker host itself, any local process can reach the container's bridge address, as with the Hive Metastore: loopback and bridge networks protect against other computers, not against other users ([Remote access](../getting-started/remote-access.md)).

Turning authorization on is not a configuration switch here: it needs a stable signing key, a token for the healthcheck, the bootstrap and the Spark catalog, and an external OAuth identity provider for per-user tokens. The details are in the authentication section of [ADR-012](../adr/0012-unity-catalog.md).

## Use it from Spark Connect

The cluster configuration does not mention Unity Catalog, so the default catalog stays `spark_catalog` (Hive Metastore and Delta). A session declares the catalog itself:

```python
spark.conf.set("spark.sql.catalog.uc", "io.unitycatalog.spark.UCSingleCatalog")
spark.conf.set("spark.sql.catalog.uc.uri", "http://unity-catalog:8080")
spark.conf.set("spark.sql.catalog.uc.token", "")

spark.sql("CREATE SCHEMA IF NOT EXISTS uc.demo")
spark.sql("CREATE TABLE uc.demo.t (id BIGINT, v STRING) USING delta")
spark.sql("INSERT INTO uc.demo.t VALUES (1, 'a'), (2, 'b')")
spark.sql("SELECT * FROM uc.demo.t").show()
```

The connector jar (`unitycatalog-spark_4.3_2.13`, pinned in `versions.env`) is always in the Spark image and does nothing until a session registers a catalog. The `token` is empty because authorization is off. The session is a normal Spark Connect session ([Apache Spark](spark.md)), for example from a notebook in JupyterLab.

- **Names.** Use three levels: `uc.<schema>.<table>`. `spark_catalog` stays the default, and `SHOW CATALOGS` lists `uc` only after the session has used it. One query can join `uc.demo.t` with a Hive Metastore table.
- **Managed tables.** `CREATE TABLE uc.<schema>.<t> (...) USING delta` with **no `LOCATION`**: the server chooses the path under `s3://lakehouse/uc/__unitystorage/`. Do not give `LOCATION` to a managed table.
- **External tables.** Create them only under `s3://lakehouse/uc-external/`, the external location made for them. A location outside any external location is refused (`S3 bucket configuration not found`). The server wrongly accepts one under the managed root `s3://lakehouse/uc/`: do not use that path.
- **Schemas.** The catalog `uc` has no `default` schema. `DROP SCHEMA` needs `CASCADE` when the schema has tables.
- **Operations.** `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `OPTIMIZE`, `RESTORE`, `VACUUM`, `ALTER TABLE ... ADD COLUMNS` and `saveAsTable` work. As with the rest of the stack, writes to Delta tables go through Spark Connect ([ADR-003](../adr/0003-spark-delta-connect.md)).
- **State.** The credential, the locations and the catalog survive `just down` and `just up`.

## Variables {#variables}

| Variable | Where | Notes |
|---|---|---|
| `UC_DB_PASSWORD` | `.env` | Password of the `unitycatalog` role; generated by `just init` (`scripts/gen-secrets.sh`), never a default value |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | `.env` | 32 random bytes in base64; encrypts the S3 secret that the server stores in PostgreSQL. Generated by `just init`. Compose passes it to the server as `UC_SERVER_CREDENTIAL_ENCRYPTION_KEY`. Changing it makes the stored secret unreadable until the next `just up uc` stores it again (the re-run of the bootstrap was tested; a key change end to end was not), and credentials you created by hand in the catalog, for example an STS one, must be created again ([Environment variables](../configuration/environment.md#rotating-secrets)) |
| `FD_UC_CATALOG` | `compose/uc.yaml`, service block (the hook inherits it) | Name of the catalog, `uc`; the healthcheck requires it and the bootstrap creates it |
| `FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT` | `compose/uc.yaml`, hook block | Managed root `s3://lakehouse/uc` and external root `s3://lakehouse/uc-external` |
| `FD_UC_HOST`, `FD_UC_PORT` | service block (the healthcheck and the hook read them) | Where they reach the API; default `127.0.0.1` and `8080` |
| `FD_UC_JAVA_OPTS` | server container | JVM options; default `-Xms256m -Xmx512m` plus caps on metaspace (192m), code cache (64m) and direct memory (128m) |
| `FD_UC_SKIP_SCHEMA_UPGRADE` | server container | `true` skips the schema step; for debugging only |

Only the two `UC_*` secrets belong in `.env`. The server reads every environment variable named `UC_<KEY>` as one of its settings, so FlumenData's own variables use the prefix `FD_UC_` and the entrypoint removes them from the environment before it starts the JVM. The `FD_UC_*` names are set in `compose/uc.yaml`; a value in `.env` has no effect, because `.env` is only used for interpolation. In the `environment:` of the `unity-catalog` service go `FD_UC_JAVA_OPTS`, `FD_UC_SKIP_SCHEMA_UPGRADE`, `FD_UC_HOST`, `FD_UC_PORT` and `FD_UC_CATALOG` (the hook inherits the service's environment, as `docker exec` does); in the `environment:` of the `post_start` hook go the bootstrap roots (`FD_UC_STORAGE_ROOT`, `FD_UC_EXTERNAL_ROOT`) and the S3 settings. The image reads `FD_UC_JAVA_OPTS`, `FD_UC_SKIP_SCHEMA_UPGRADE`, `FD_UC_HOST` and `FD_UC_PORT`, but `compose/uc.yaml` does not set them. The STS variant of the credential (a role ARN and an STS endpoint) is not offered by the bootstrap; the recipe of the probe is in [ADR-012](../adr/0012-unity-catalog.md).

The server reads its settings from `conf/unitycatalog/` (`server.properties`, `hibernate.properties`, `server.log4j2.properties`), mounted read-only; an edit applies on `docker compose restart unity-catalog`. The ones that matter: `server.managed-table.enabled=true`, `server.iceberg-table.enabled=false`, `server.storage-cleanup.initial-delay=PT1M` and `server.s3-compatible-storage.static-key-vending=endpoint-only`.

## Memory {#memory}

Measured on the development host with `docker stats` and the cgroup `memory.peak`:

| Measurement | Idle | After use | Limit |
|---|---|---|---|
| Exploration runs | 328 to 358 MiB | 357 to 408 MiB; cgroup peak about 500 MiB (page cache included) | 1 GiB |
| QA run (`just up uc sql`, `just test -m "not large"`) | 360 MiB | 364 MiB after the suite; cgroup peak 387100672 bytes (369 MiB) | 1 GiB |

The profile adds 1 GiB to the limits of the default set, about 0.4 GiB in use. Memory is not the reason for the no-go. In the sum of limits against 16 GiB: core + `uc` is 13 GiB (15 GiB with the tests container) and fits a 16 GB host; core + `uc` + `sql` is 16 GiB; core + `uc` + `orchestration` is about 14.6 GiB (16.6 GiB with the tests container); core + `uc` + `bi` is 17 GiB, over 16 GiB ([plan, section 4.1](../roadmap/v2-plan.md)).

## Limits {#limits}

The full list, with the reasons, is in [Known limitations](../reference/known-limitations.md#unity-catalog). In short:

- Trino and Superset do not see Unity Catalog: `uc` is not a Trino catalog.
- A managed table is a catalog-managed Delta table (reader version 3). It is read only through the catalog, never by path, so it cannot be registered in the Hive Metastore for Trino.
- Dropping a managed table frees its files about three minutes later, when the server's cleanup worker runs.
- Unity Catalog grants are not enforced in storage: Spark keeps its own S3 key, so anyone holding the key reads every object.
- Authorization is not set up (see above).

## Check it

`just test` runs `tests/test_16_unity_catalog.py` when `unity-catalog` is running and skips it otherwise, so the core alone stays green. To run only that module: `just up uc`, then `just test -k unity_catalog`. The tests create schemas named `fdsmoke_<run id>` in the catalog `uc` and drop them afterwards ([Testing and CI](../development/testing.md)).
