# Compatibility matrix

FlumenData pins every image, JAR, binary and host tool in `versions.env` at the repository root, and every Python library in the `uv.lock` of the image or tool that uses it. This page explains which of those versions depend on each other, why, and how to upgrade them without breaking the stack. The values were resolved on 2026-12-11 (plan task 0.3) from primary sources: registry manifests, Maven Central POMs and checksums, release notes, advisory databases and the contents of the pinned images.

## Matrix

### Spark stack

These entries form the Renovate group `spark-stack` and move together, with two exceptions: the Python row belongs to the group `python`, and PostgreSQL JDBC is ungrouped (it is bundled in the Spark image but is not coupled to Spark's version).

| Component | Version (`versions.env` key) | Must match | Why |
|---|---|---|---|
| Apache Spark image | 4.2.1, Scala 2.13, Java 21 (Temurin 21.0.13.1+2), Ubuntu 22.04; Docker Official Image `library/spark`, variant without Python (`SPARK_VERSION`, `SCALA_BINARY_VERSION`, `SPARK_IMAGE`) | Delta and Unity Catalog artifact suffix `_4.2_2.13`; `pyspark-client` | Spark connectors are compiled per Spark minor version and Scala binary version |
| Hadoop (bundled with Spark) | 3.5.0 (`HADOOP_VERSION`) | `hadoop-aws` | Read from the image itself (`/opt/spark/jars/hadoop-client-api-3.5.0.jar`) and from `hadoop.version` in `spark-parent_2.13:4.2.1`. Spark 4.2.0 and 4.3.0 bundle the same 3.5.0 |
| `hadoop-aws` | 3.5.0 (`HADOOP_AWS_*`) | exactly `HADOOP_VERSION` | S3A is built against Hadoop's internal APIs; any other version fails at runtime (`NoSuchMethodError`, `ClassNotFoundException`). The Spark image build must fail if they differ (task 1.5). Its runtime-scope dependency `wildfly-openssl` is intentionally omitted, so `fs.s3a.ssl.channel.mode` must stay `default_jsse`, Hadoop 3.5.0's default (set explicitly in the task 1.5 configuration) |
| AWS SDK v2 `bundle` | 2.35.4 (`AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` of `hadoop-project:3.5.0` | Compile dependency of `hadoop-aws` 3.5.0; S3A is released and tested against this SDK. Spark's own `aws.java.sdk.v2.version` is also 2.35.4 |
| `analyticsaccelerator-s3` | 1.3.1 (`ANALYTICS_ACCELERATOR_S3_*`) | `amazon-s3-analyticsaccelerator-s3.version` of `hadoop-project:3.5.0` | Compile dependency of `hadoop-aws` 3.5.0 (`hadoop-aws` 3.4.1 does not have it); it must be on the classpath next to `hadoop-aws` |
| Delta Lake `delta-spark_4.2_2.13`, `delta-storage`, `delta-kernel-api`, `delta-kernel-defaults`, `delta-kernel-unitycatalog` | 4.4.1 (`DELTA_*`) | Spark minor 4.2 and Scala 2.13 (artifact `delta-spark_4.2_2.13`) | Delta 4.4.1 is built for Spark 4.2.0 (release notes; its POM declares `spark-sql_2.13:4.2.0`, provided). 4.2.1 is a patch release of the same minor. These five jars, plus the jars in the two rows below, are the runtime dependencies of `delta-spark_4.2_2.13` that Spark does not already ship |
| `unitycatalog-client`, `unitycatalog-hadoop` (Delta dependencies) | 0.6.0 (`DELTA_UNITYCATALOG_*`) | `delta-storage` 4.4.1 | Compile dependencies of `delta-storage` 4.4.1. Replaced by the 0.7.0 jars when the Unity Catalog connector is enabled |
| `jackson-datatype-jdk8` | 2.21.2 (`JACKSON_DATATYPE_JDK8_*`) | Spark's bundled Jackson (`jackson-databind-2.21.2.jar`) | Needed by `delta-kernel-api`, absent from Spark. Jackson modules must match `jackson-databind`, so it follows Spark's Jackson instead of the 2.13.5 that `delta-kernel-api` declares |
| PostgreSQL JDBC (ungrouped) | 42.7.15 (`POSTGRES_JDBC_*`) | — | Latest stable 42.7.x; bundled in the Spark and Hive Metastore images |
| Python in the Spark image, the only one (group `python`) | CPython 3.13.18 from python-build-standalone 20261210 (`PYTHON_VERSION`, `PYTHON_STANDALONE_*`) | `PYTHON_VERSION` minor | See [Python version alignment](#python-version-alignment) |
| `pyspark-client` (Python, in each `uv.lock`) | 4.2.1 | exactly `SPARK_VERSION` | Spark Connect client and server must be the same Spark version; checked at image build time |
| `delta-spark` (Python) | not adopted | — | `delta-spark` 4.4.1 on PyPI requires the full `pyspark>=4.0.1,<=4.2.0` distribution, which installs the same `pyspark` import package as `pyspark-client` (and excludes 4.2.1), so the two cannot be locked together. Until tasks 1.5 and 2.1 decide on Delta Connect, Python clients use SQL for Delta. If the `DeltaTable` API is adopted, the lock must override that requirement (uv `override-dependencies`) and the build must fail if the full `pyspark` distribution gets installed |
| Unity Catalog connector `unitycatalog-spark_4.2_2.13` (+ `unitycatalog-client`, `unitycatalog-hadoop`) | 0.7.0 (`UNITYCATALOG_*`) | Spark minor 4.2; replaces Delta's UC client 0.6.0 | Only for the phase 5 proof of concept. The UC 0.7.0 Spark guide pairs this connector with `delta-spark_4.2_2.13` 4.4.0. The same guide recommends `hadoop-aws` 3.4.2 for Spark 4.2.x, which does not apply here: Spark 4.2.1 bundles Hadoop 3.5.0 |

### Other services

| Component | Version (`versions.env` key) | Must match | Why |
|---|---|---|---|
| Hive Metastore | 4.2.1; `HIVE_IMAGE` (`standalone-metastore-4.2.1`) is used only as a build stage (`HIVE_VERSION`, `HIVE_IMAGE`) | its own Hadoop 3.4.1, not Spark's | Task 1.4 builds FROM `HIVE_RUNTIME_BASE_IMAGE` and copies `/opt/hive` and `/opt/hadoop` (Hadoop 3.4.1) from `HIVE_IMAGE`. The official image's own runtime is stale: UBI 9 minimal base layer 9.4 (2024-06-06), updated by `microdnf update` at build time (2026-08-21) to RHEL 9.8, but with Temurin JRE 21.0.3 and old bundled jars (see [Security notes](#security-notes-and-accepted-risks)) |
| Hive Metastore runtime base | Eclipse Temurin JRE 21.0.13.1+2 on Ubuntu 24.04 (`HIVE_RUNTIME_BASE_IMAGE`) | Java 21, like the image it replaces | Current Java 21 runtime; see [Selection notes](#selection-notes) |
| `hadoop-aws` for the metastore | 3.4.1 (`HIVE_HADOOP_AWS_*`) | exactly `HIVE_HADOOP_VERSION` | Already in `HIVE_IMAGE` under `/opt/hadoop/share/hadoop/tools/lib/` (byte-identical to Maven Central); it is not on the default classpath |
| AWS SDK v2 `bundle` for the metastore | 2.24.6 (`HIVE_AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` of `hadoop-project:3.4.1` | `HIVE_IMAGE` does not ship the SDK bundle; S3A needs it to create `s3a://` locations |
| Spark's built-in Hive client | 2.3.10 (inside the Spark image) | Thrift API of HMS 4.2.1 | Spark talks to the metastore with its built-in client; `spark.sql.hive.metastore.jars=maven` is forbidden by rule 2 |
| Trino | 484 (`TRINO_IMAGE`) | HMS Thrift API; Delta tables written by Delta 4.4.1 | Trino reads and writes the same Delta tables through the metastore; its image ships its own Java 25 |
| PostgreSQL | 18.7 on Debian 13 trixie (`POSTGRES_IMAGE`) | keep the Debian release fixed across minor upgrades | Changing the base distribution changes glibc, which can change collation order and requires reindexing text indexes |
| RustFS | 1.0.7 (`RUSTFS_IMAGE`) | S3A path-style access, multipart, rename | ADR-001; to be validated by the S3A test in task 1.2 |
| rclone (`storage-init`) | 1.76.1 (`S3_CLI_IMAGE`) | S3 API of RustFS | One-shot bucket creation; see [Selection notes](#selection-notes) |
| Airflow | 3.4.0, `slim` image (only the `common-compat`, `common-io`, `common-sql`, `smtp` and `standard` providers preinstalled), Python 3.13.18 (`AIRFLOW_VERSION`, `AIRFLOW_IMAGE`) | `PYTHON_VERSION` minor; official constraints `constraints-3.4.0/constraints-3.13.txt` as input to `uv lock` | Airflow DAGs run PySpark code through Spark Connect. The image installs from its hashed `uv.lock`, never from the constraints URL at build time |
| Docker socket proxy | wollomatic/socket-proxy 1.14.0 (`DOCKER_SOCKET_PROXY_IMAGE`) | Docker Engine API paths (`/v1.xx/...`) used by the `DockerOperator` | Lets Airflow start benchmark containers with a minimal allowlist (task 3.2) |
| Superset | 6.1.0, lean build on Python 3.12.14 (`SUPERSET_IMAGE`) | — | Talks to Trino through SQLAlchemy and does not run PySpark, so it is outside the Python rule |
| Caddy | 2.11.9 (`CADDY_IMAGE`) | — | Gateway with authentication (profile `gateway`, task 5.1) |
| Jupyter, bench runner, tests | `python:3.13.18-slim-trixie` (`PYTHON_SLIM_IMAGE`) | `PYTHON_VERSION` | Spark Connect clients |
| `uv` | 0.13.14 (`UV_VERSION`, `UV_IMAGE`) | — | Copied into images with `COPY --from`; the same version outside images |
| Unity Catalog server | 0.7.0 (`UNITYCATALOG_IMAGE`) | connector 0.7.0 | Server and connector are released together |
| Host tools | Docker Engine 29.10.2-1, containerd.io 2.4.3-1, Buildx 0.39.1-1, Compose 5.8.1-1, `just` 1.59.0 (`DOCKER_CE_VERSION`, `CONTAINERD_IO_VERSION`, `DOCKER_BUILDX_PLUGIN_VERSION`, `DOCKER_COMPOSE_PLUGIN_VERSION`, `JUST_*`) | the same apt revision on Ubuntu noble/resolute and Debian bookworm/trixie, amd64 and arm64 | Installed and held by `scripts/bootstrap-host.sh`; see [Host setup](../getting-started/host-setup.md) |

### Selection notes

- **Spark image: `library/spark:4.2.1-scala2.13-java21-ubuntu`**, the Docker Official Image built from the same `apache/spark-docker` Dockerfile as `apache/spark` (`FROM eclipse-temurin:21-jammy`). Official Images are rebuilt when their base updates: `library/spark` was rebuilt on 2026-11-30 with Temurin 21.0.13.1+2, while `apache/spark:4.2.1` still carries 21.0.13+9 from 2026-11-02, which the [OpenJDK 2026-11-17 advisory](https://openjdk.org/groups/vulnerability/advisories/2026-11-17) lists as affected. Both images contain the same 323 Spark jars. This variant has no Python; it keeps the Spark distribution's `/opt/spark/python` (`pyspark` and `lib/py4j-0.10.9.9-src.zip`), so the FlumenData Spark image only has to add an interpreter. The `-python3-` variant would add Ubuntu 22.04's `python3` (3.10.12) and leave two Pythons in the image.
- **Hive Metastore runtime base: `eclipse-temurin:21.0.13.1_2-jre-noble`** rather than the `ubi9-minimal` flavour of the same JRE: same OS family as the Spark image (Ubuntu, apt) and smaller (102 MB against 121.5 MB compressed, amd64). It has `bash` but neither `envsubst` (used by the Hive `entrypoint.sh`) nor `ps`; the official Hive image installs `gettext` and `procps` for them, so task 1.4 installs `gettext-base` and `procps`. The entrypoint also reads `HIVE_VER`, so the runtime image sets it from `HIVE_VERSION`. The base runs as root (uid 0): task 1.4 creates a non-root `hive` user, chowns the data and warehouse directories, sets `USER`, and removes the Hadoop jars the metastore does not need (e.g. `avro-1.9.2`, netty 4.1.100).
- **PostgreSQL** uses the Debian (glibc) variant `18.7-trixie`, which has the same digest as the upstream default `18.7` tag and matches the other Debian-based images. Alpine uses musl, whose locale support is limited, and that affects libc collations.
- **RustFS** uses the default `1.0.7` variant (Alpine/musl, 139 MB compressed), the same digest as upstream `latest`. A `1.0.7-glibc` variant (Ubuntu 26.04 base, 199 MB) exists if the musl build ever shows a problem.
- **Superset** uses `6.1.0-py312`. The plain `6.1.0` and `6.1.0-lean` tags are the same lean build on Python 3.10.21, which reached end of life in October 2026; the `py312` preset builds the same `lean` target on Python 3.12.14.
- **Docker socket proxy: `wollomatic/socket-proxy` 1.14.0** rather than `tecnativa/docker-socket-proxy`. wollomatic allows each HTTP method through its own regex over API paths, restricts which clients may connect (`-allowfrom`) and which host directories may be bind-mounted (`-allowbindmountfrom`), runs as user 65534 in a 6 MB image and has cosign-signed releases (1.13.0 to 1.14.0 between August and November 2026). Tecnativa enables whole API sections, and a single global `POST` switch opens every write operation on them; it cannot restrict bind mounts, its image runs as root, and its latest GitHub release (v0.6.0, 2026-11-17) has no published image (the newest image tag is v0.5.0).
- **S3 CLI for `storage-init`: `rclone/rclone` 1.76.1** rather than `amazon/aws-cli` 2.43.7. rclone is 34 MB compressed against 147 MB, is multi-arch, has an actively maintained S3 backend with a generic `Other` provider for S3-compatible servers and can be configured entirely through `RCLONE_CONFIG_<REMOTE>_*` environment variables, so the one-shot job needs no config file.
- **Unity Catalog** stays on 0.7.0 (ADR-002). **0.8.0** (GA on 2026-12-10) is the candidate to re-evaluate in task 5.3: it is built against Delta 4.4.1 (the 0.7.0 build uses 4.3.1), adds S3-compatible storage (its release notes name MinIO, Vast, Ceph and RustFS) with STS-scoped or static credentials, adds a Spark 4.3 connector, and its server image is 920 MB compressed against 2.76 GB for 0.7.0.
- **`tpchgen-cli`** is a Python wheel, so it is locked (with hashes) in the bench image's `uv.lock`, its single source, and is not in `versions.env`. At resolution time the latest release was 4.0.0 from [`datafusion-contrib/tpcgen-rs`](https://github.com/datafusion-contrib/tpcgen-rs) (a DataFusion community organization, not an Apache project), distributed on crates.io and as binary wheels on PyPI, without GitHub release binaries. Since 4.0.0, `tpcgen-cli tpch` is the new name of the same generator; `tpchgen-cli` remains for backward compatibility.

## Python version alignment

**Rule:** every place that runs PySpark code uses the same Python minor version, `PYTHON_VERSION`: the Spark Python workers (executors and the Spark Connect server), Jupyter, the bench runner, the test container and Airflow. PySpark refuses to run Python UDFs when the client and the workers use different minor versions (`PYTHON_VERSION_MISMATCH`).

Superset is deliberately outside this rule: it never runs PySpark (it queries Trino through SQLAlchemy), so its Python (3.12.14 in `6.1.0-py312`) does not need to match `PYTHON_VERSION`.

**Why the Spark base image has no Python.** The official Spark 4.2.1 `-python3-` images install `python3` from Ubuntu 22.04, which is Python **3.10.12** (`python3.10 3.10.12-1~22.04.18`, read from the dpkg database of `apache/spark:4.2.1-scala2.13-java21-python3-ubuntu`). Python 3.10 reached end of life in October 2026, the last `python:3.10` image is 3.10.22, and Airflow 3.4.0 requires Python >= 3.11 (images only for 3.11 to 3.14). Aligning on 3.10 is therefore impossible. `SPARK_IMAGE` is the variant without Python: no layer contains a `python3` package or binary (checked on amd64 and arm64; none of the 174 packages in its dpkg database is a Python package), while `/opt/spark/python` with `pyspark` and py4j is present.

**What is used instead:** Python **3.13.18** everywhere:

| Where | How |
|---|---|
| Spark image (task 1.5) | CPython 3.13.18 from python-build-standalone release `PYTHON_STANDALONE_RELEASE`, added with `ADD --checksum` (`PYTHON_STANDALONE_SHA256_*`) and set as `PYSPARK_PYTHON`; it is the only Python in the image. These builds need glibc 2.17 or later, so they run on the Ubuntu 22.04 base. Executor libraries (pandas, pyarrow, numpy) are installed into it from a `uv.lock` |
| Jupyter, bench, tests | `PYTHON_SLIM_IMAGE` = `python:3.13.18-slim-trixie` |
| Airflow | `AIRFLOW_IMAGE` = `apache/airflow:slim-3.4.0-python3.13` (Python 3.13.18 inside) |

3.13 is supported by PySpark 4.2.1 (3.10 to 3.14), by Airflow 3.4.0 (its default image uses 3.13) and by the benchmark engines, and receives security fixes until October 2029. Every image that ships `pyspark-client`, and the Spark image, which ships PySpark itself, must check at build time that `sys.version_info[:2]` equals the major.minor of `PYTHON_VERSION`.

## Why not Spark 4.3 yet

Spark 4.3.0 is released, but the rest of the stack is not ready for it (checked on 2026-12-11):

- **Delta Lake:** no stable release supports Spark 4.3. The newest stable release, 4.4.1, is built for Spark 4.2.0, 4.1.0 and 4.0.1. Delta 4.5.0 exists only as the tag `v4.5.0rc1`, and Maven Central has no `delta-spark_4.3_2.13` artifact.
- **Unity Catalog:** the Spark 4.3 connector appeared only in UC 0.8.0 (2026-12-10), whose release notes say to use Delta Lake 4.5.0 for Delta tables on Spark 4.3 "once it is released".

The upgrade will be smaller than it looks: Spark 4.3.0 bundles the same Hadoop 3.5.0 and AWS SDK 2.35.4 (`spark-parent_2.13:4.3.0`), so the S3A jars stay. It is in the backlog: Spark image 4.3.x, `delta-spark_4.3_2.13` 4.5.x, UC connector `_4.3_2.13` (requires UC >= 0.8.0, see task 5.3) and `pyspark-client` 4.3.x, once Delta 4.5 is stable.

## Upgrade procedure

Renovate opens pull requests against `versions.env` and the `uv.lock` files. Related entries are grouped so they never move alone:

| Renovate group | Entries |
|---|---|
| `spark-stack` | `SPARK_*`, `SCALA_BINARY_VERSION`, `HADOOP_VERSION`, `HADOOP_AWS_*`, `AWS_SDK_BUNDLE_*`, `ANALYTICS_ACCELERATOR_S3_*`, `DELTA_*`, `JACKSON_DATATYPE_JDK8_*`, `UNITYCATALOG_*`, plus `pyspark-client` in every `uv.lock` (and `delta-spark`, only if it is adopted) |
| `hive-stack` | `HIVE_*` (`HIVE_IMAGE`, `HIVE_RUNTIME_BASE_IMAGE`, `HIVE_HADOOP_*`, `HIVE_AWS_SDK_BUNDLE_*`) |
| `python` | `PYTHON_VERSION`, `PYTHON_SLIM_IMAGE`, `PYTHON_STANDALONE_*`, the Python suffix of `AIRFLOW_IMAGE` |
| ungrouped | everything else: `POSTGRES_JDBC_*`, host tools, `UV_*` and the other service images |

Requirement for task 1.8: `renovate.json` restricts the `python` group to patch updates within the current suffix (`3.13.x-slim-trixie`, `-python3.13`; e.g. with `allowedVersions` or `matchUpdateTypes`), so a Python minor upgrade (for example 3.13 to 3.14) is a manual change across the whole group, and the build-time checks fail if any image drifts.

The tooling used in the steps below arrives later in the plan: `docker-bake.hcl` with the first images in tasks 1.4–1.5, the smoke tests and `just test` in task 1.7 (the `justfile` and `compose.yaml` skeleton in task 1.1), `renovate.json` and CI in task 1.8.

Steps for a `spark-stack` change:

1. Renovate opens a single pull request for the group. Nothing in it is merged on its own.
2. The `version-researcher` re-derives the chain from primary sources: the Hadoop version from the new Spark image's jars and from `spark-parent`; `hadoop-aws` and its compile dependencies (SDK bundle, analytics accelerator) from `hadoop-project`; the `delta-spark_<spark-minor>_2.13` artifact and the Spark version in its POM; the Delta runtime dependencies against the image's `jars/`; the UC connector; the Python versions. It updates every checksum and digest and this page.
3. `docker buildx bake` rebuilds the images. The Spark image build fails if `hadoop-aws` differs from the bundled Hadoop, and every image that ships `pyspark-client`, and the Spark image, fails if `pyspark-client` differs from `SPARK_VERSION` or the Python minor differs from `PYTHON_VERSION`.
4. CI brings up the core with `docker compose up --wait` and runs the smoke tests (`just test`), with and without the `scale` profile: S3A read and write against RustFS, Delta create, insert, update and time travel, metastore catalog, distributed executors.
5. The pull request is merged only when the smoke tests pass. Patch updates follow the same path; a new Spark minor also needs the matching `delta-spark_<minor>_2.13` and UC connector to exist as stable releases.

## Security notes and accepted risks

Known advisories in the pinned components and what is done about them (advisory data from [OSV](https://osv.dev/) and the GitHub Advisory Database, queried on 2026-12-11).

| Item | Advisories | Decision | Owner |
|---|---|---|---|
| Java runtime of the Spark image | `apache/spark:4.2.1` ships Temurin 21.0.13+9, affected by the [OpenJDK 2026-11-17 advisory](https://openjdk.org/groups/vulnerability/advisories/2026-11-17) (e.g. CVE-2026-114938, hotspot/compiler, CVSS 8.1, Java 17/21/25/27) | Resolved: `SPARK_IMAGE` is `library/spark`, rebuilt with Temurin 21.0.13.1+2, i.e. OpenJDK 21.0.13.1 (2026-11-17) | task 0.3 (done) |
| Spark-bundled Jackson 2.21.2, netty 4.2.13.Final, snappy-java 1.1.10.8 | `jackson-databind` 2.21.2: 16 advisories, 5 high (e.g. [GHSA-j3rv-43j4-c7qm](https://github.com/advisories/GHSA-j3rv-43j4-c7qm), [GHSA-cxp5-3px4-pw24](https://github.com/advisories/GHSA-cxp5-3px4-pw24)); `jackson-core` 2.21.2: 3 high (e.g. [GHSA-p6pp-m3f8-5c89](https://github.com/advisories/GHSA-p6pp-m3f8-5c89)); all fixed in 2.21.7. netty 4.2.13: critical [GHSA-c4c3-7fpv-j4q5](https://github.com/advisories/GHSA-c4c3-7fpv-j4q5) (fixed in 4.2.17) and high ones in `codec-http`, `codec-http2`, `codec-compression`, `handler`. snappy-java 1.1.10.8: [GHSA-gwq9-9ffj-mvrv](https://github.com/advisories/GHSA-gwq9-9ffj-mvrv), [GHSA-q233-g92q-qxp6](https://github.com/advisories/GHSA-q233-g92q-qxp6) (fixed in 1.1.10.9) | Accepted: these are Spark's own jars, and replacing them diverges from the tested distribution. Task 1.5 may evaluate a checksum-pinned Jackson patch override to 2.21.7 (moving `jackson-datatype-jdk8` with it), kept only if the smoke tests pass | task 1.5 |
| netty relocated inside the AWS SDK bundles | SDK 2.35.4 embeds netty 4.1.126.Final and SDK 2.24.6 embeds 4.1.100.Final (`netty.version` of `aws-sdk-java-pom`); e.g. the client-side [GHSA-57rv-r2g8-2cj3](https://github.com/advisories/GHSA-57rv-r2g8-2cj3) (`HttpClientCodec` response desynchronization, high), fixed in 4.1.133.Final | Accepted: S3A only talks to the internal RustFS endpoint | tasks 1.4, 1.5 |
| Hive Metastore jars and runtime | `libthrift` 0.16.0: 4 high (e.g. [GHSA-6h9h-5c4r-fqgf](https://github.com/advisories/GHSA-6h9h-5c4r-fqgf), [GHSA-8wv5-x4w7-5gww](https://github.com/advisories/GHSA-8wv5-x4w7-5gww)); jetty 9.4.57 and 9.4.53: [GHSA-355h-qmc2-wpwf](https://github.com/advisories/GHSA-355h-qmc2-wpwf); `log4j-core` 2.24.3: 5 moderate (e.g. [GHSA-6hg6-v5c8-fphq](https://github.com/advisories/GHSA-6hg6-v5c8-fphq)); netty 4.1.100.Final; `jackson-databind` 2.12.7.1 and 2.16.1; `avro` 1.9.2 in Hadoop's libraries: critical [GHSA-r7pg-v2c8-mfg3](https://github.com/advisories/GHSA-r7pg-v2c8-mfg3) (CVE-2024-47561). JRE 21.0.3 | JRE replaced by `HIVE_RUNTIME_BASE_IMAGE`. Jars accepted, mitigated by never publishing port 9083 and keeping the metastore on an internal-only network | task 1.4 |
| Unity Catalog server images | 0.7.0 and 0.8.0 run on Alpine 3.20.9, whose support [ended on 2026-04-01](https://alpinelinux.org/releases/), with Java 17.0.18 (Corretto 17.0.18.9.1 in 0.7.0, a jlink-built 17.0.18 runtime in 0.8.0), in the range of the OpenJDK 2026-11-17 advisory | Not used before phase 5; the proof of concept rebuilds the server on a pinned Temurin base | task 5.3 |
| RustFS defaults | The image sets `RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS=*` ([Dockerfile](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)); the default build includes FTPS and WebDAV servers ([README](https://github.com/rustfs/rustfs/blob/1.0.7/README.md)) | Set CORS to explicit origins; keep the alternate protocol listeners off; publish only the S3 and console ports | task 1.2 |
| Images that run as root | `caddy` and `rclone` images define no user | Run them with a non-root user | tasks 1.2, 5.1 |
| Docker socket proxy | Past advisory [GHSA-c7vj-4cqh-8cv9](https://github.com/wollomatic/socket-proxy/security/advisories/GHSA-c7vj-4cqh-8cv9) (`-allowbindmountfrom` did not restrict every bind-mount source; 1.8.0 to 1.12.3, fixed in 1.13.0; the pinned 1.14.0 is not affected) | Negative tests: a bind mount outside the allowed path and `Privileged: true` must be rejected; CI verifies the cosign signature | tasks 3.2, 1.8 |
| Superset image age | `6.1.0-py312` was last rebuilt on 2026-09-21; 7.0 is still a release candidate (`7.0.0rc3`) | Scan the image; track 7.0 GA | task 2.4 |
| Image scanning | — | Vulnerability scanning of every pinned and built image in CI | task 1.8 |

## Verification status

### A. Verified with Docker (closed task 0.3)

All verified on 2026-12-11 with Docker Engine 29.10.2, Compose 5.8.1 and Buildx 0.39.1, pulling only by the digests in `versions.env` (`docker pull <repo>:<tag>@sha256:<digest>`) and running throwaway containers (`docker run --rm`):

1. `docker buildx imagetools inspect` matches the pinned digest of all 14 `*_IMAGE` entries, and each lists linux/amd64 and linux/arm64.
2. `SPARK_IMAGE`: `java -version` reports `Temurin-21.0.13.1+2`; `/opt/spark/jars` holds `hadoop-client-api-3.5.0.jar` and `/opt/spark/RELEASE` says "Spark 4.2.1 ... built for Hadoop 3.5.0"; `command -v` finds no `python`, `python3` or `python3.x`, no file named `python*` exists and `dpkg -l` lists no Python package; `/opt/spark/python` holds `pyspark/` and `lib/py4j-0.10.9.9-src.zip` plus `lib/pyspark.zip`.
3. `HIVE_RUNTIME_BASE_IMAGE`: `java -version` reports `Temurin-21.0.13.1+2` on Ubuntu 24.04.5 LTS; `bash` is present, `envsubst` and `ps` are not (task 1.4 installs them); the image runs as root (task 1.4 sets a non-root `hive` user).
4. `python --version` is 3.13.18 in `PYTHON_SLIM_IMAGE` and in `AIRFLOW_IMAGE` (where `airflow version` is 3.4.0).
5. `SUPERSET_IMAGE`: Python 3.12.14 in `/app/.venv`; it is the `lean` build target: its 160 packages include none of what the `dev` target adds in the 6.1.0 Dockerfile (`requirements/development.txt`, the `postgres` extra, `mysqlclient`), e.g. no `psycopg2`, `mysqlclient` or `pytest`. Task 2.4 adds the PostgreSQL and Trino drivers.

### B. Verified when the stack exists

1. CPython 3.13.18 is the only Python in the built Spark image, works as `PYSPARK_PYTHON`, and a Python UDF over Spark Connect reports 3.13 on the workers (tasks 1.5, 1.7).
2. The Delta 4.4.1 jar set: a session with `DeltaSparkSessionExtension` and `DeltaCatalog` starts without missing classes (kernel and UC client jars), and create, insert, update and time travel work; `jackson-datatype-jdk8` 2.21.2 works with Spark's Jackson 2.21.2 (tasks 1.5, 1.7).
3. S3A with `hadoop-aws` 3.5.0, SDK 2.35.4 and analytics accelerator 1.3.1 against RustFS 1.0.7: path-style access, multipart upload, directory rename and the SDK's default request checksums (task 1.2).
4. `rclone mkdir` creates the buckets on RustFS with provider `Other` and path-style access (task 1.2).
5. Spark's built-in Hive client 2.3.10 against Hive Metastore 4.2.1 (`SHOW DATABASES`, `CREATE TABLE`), and the metastore creating `s3a://` locations with `hadoop-aws` 3.4.1 plus SDK bundle 2.24.6 on its classpath, on the rebuilt runtime (task 1.4).
6. Trino 484 reads and writes the Delta tables created by Delta 4.4.1 through the metastore (task 2.3).
7. The Airflow 3.4.0 constraints for Python 3.13 resolve together with `pyspark-client` 4.2.1 and the Docker provider (task 3.1; `uv lock` only, no Docker needed).
8. If the `DeltaTable` API is adopted, the `delta-spark` override resolves next to `pyspark-client` 4.2.1 without installing the full `pyspark` distribution (tasks 1.5, 2.1; `uv lock` only, no Docker needed).
9. A wollomatic allowlist that is enough for the `DockerOperator` (create, start and wait for containers, read their logs, remove them) and nothing more (task 3.2).
10. `tpchgen-cli` produces byte-identical Parquet files on every run (task 4.1).

### C. Open decisions and reviews

1. Delta Connect (`delta-connect-server_4.2_2.13`) is not pinned: SQL on Delta tables works over Spark Connect without it, but the Python `DeltaTable` API over Spark Connect needs it, and its dependencies add unshaded protobuf 3.24.4 and gRPC 1.62.2 jars (tasks 1.5, 2.1).
2. Unity Catalog 0.7.0 or 0.8.0, and the rest of the connector's runtime dependencies (`jackson-dataformat-xml` 2.21.7, `woodstox-core` 7.1.1, `stax2-api` 4.2.2, `antlr4` 4.13.1, `org.abego.treelayout.core` 1.0.3, `jackson-databind-nullable` 0.2.11) (task 5.3).
3. Image sizes: the AWS SDK bundle adds 686 MB to the Spark image and 558 MB to the metastore image; measure the final sizes in tasks 1.4 and 1.5.
4. The accepted risks in [Security notes and accepted risks](#security-notes-and-accepted-risks), reviewed again in the full security review (task 5.2).

## Sources

Per-entry sources are in the comments of `versions.env`. Key references:

- Spark: [Docker Official Image `spark`](https://hub.docker.com/_/spark), [`apache/spark-docker` Dockerfile](https://github.com/apache/spark-docker/blob/master/4.2.1/scala2.13-java21-ubuntu/Dockerfile), [`spark-parent_2.13:4.2.1` POM](https://repo1.maven.org/maven2/org/apache/spark/spark-parent_2.13/4.2.1/spark-parent_2.13-4.2.1.pom)
- Hadoop: [`hadoop-project:3.5.0` POM](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.5.0/hadoop-project-3.5.0.pom), [`hadoop-project:3.4.1` POM](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.4.1/hadoop-project-3.4.1.pom)
- Delta: [release 4.4.1](https://github.com/delta-io/delta/releases/tag/v4.4.1); Unity Catalog: [release 0.7.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.7.0), [release 0.8.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0)
- Python: [PySpark 4.2.1](https://pypi.org/project/pyspark/4.2.1/), [Airflow 3.4.0](https://pypi.org/project/apache-airflow/3.4.0/), [`delta-spark` 4.4.1](https://pypi.org/project/delta-spark/4.4.1/), [python-build-standalone 20261210](https://github.com/astral-sh/python-build-standalone/releases/tag/20261210)
- Java: [OpenJDK advisory 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17), [Docker Official Image `eclipse-temurin`](https://hub.docker.com/_/eclipse-temurin)
