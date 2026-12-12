# Compatibility matrix

FlumenData pins every image, JAR, binary and host tool in `versions.env` at the repository root, and every Python library in the `uv.lock` of the image or tool that uses it. This page explains which of those versions depend on each other, why, and how to upgrade them without breaking the stack. The values were resolved on 2026-12-11 (plan task 0.3) from primary sources: registry manifests, Maven Central POMs and checksums, release notes, advisory databases and the contents of the pinned images.

## Matrix

### Spark stack

These entries form the Renovate group `spark-stack` and move together, with three exceptions: the Python row belongs to the group `python`; PostgreSQL JDBC is ungrouped (it is bundled in the Spark image but is not coupled to Spark's version); and the executor libraries (numpy, pandas, pyarrow) in the Spark image's `uv.lock` are ungrouped too (see the Renovate groups under [Upgrade procedure](#upgrade-procedure)).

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
| Executor Python libraries in the Spark image (`images/spark/uv.lock`) | numpy 2.5.5, pandas 2.3.3, pyarrow 26.0.1 (with `pyspark-client` 4.2.1 in the same lock) | `pandas<3`; `pyspark-client` exactly `SPARK_VERSION` | `pandas` is capped below 3: PySpark 4.2.1 itself warns `PySpark does not yet fully support pandas >= 3.0.0. It is recommended to use pandas < 3.0.0 for now.` (`pyspark/sql/pandas/utils.py` in the [`pyspark-client` 4.2.1 sdist](https://pypi.org/project/pyspark-client/4.2.1/)). `pyspark-client` is locked only so that its dependencies resolve together and the build can check the version against `SPARK_VERSION`; it is not installed, because the image already ships PySpark in `/opt/spark/python` and a second copy would shadow it. Read from the built image: Python 3.13.18, numpy 2.5.5, pandas 2.3.3, pyarrow 26.0.1 |
| `delta-spark` (Python) | not adopted | — | `delta-spark` 4.4.1 on PyPI requires the full `pyspark>=4.0.1,<=4.2.0` distribution, which installs the same `pyspark` import package as `pyspark-client` (and excludes 4.2.1), so the two cannot be locked together. Decided in task 1.5: Delta Connect is not adopted and Python clients use SQL for Delta (`MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM`, `VERSION AS OF`); the `DeltaTable` API is in the backlog. If it is ever adopted, the lock must override that requirement (uv `override-dependencies`) and the build must fail if the full `pyspark` distribution gets installed |
| Unity Catalog connector `unitycatalog-spark_4.2_2.13` (+ `unitycatalog-client`, `unitycatalog-hadoop`) | 0.7.0 (`UNITYCATALOG_*`) | Spark minor 4.2; replaces Delta's UC client 0.6.0 | Only for the phase 5 proof of concept. The UC 0.7.0 Spark guide pairs this connector with `delta-spark_4.2_2.13` 4.4.0. The same guide recommends `hadoop-aws` 3.4.2 for Spark 4.2.x, which does not apply here: Spark 4.2.1 bundles Hadoop 3.5.0 |

### Other services

| Component | Version (`versions.env` key) | Must match | Why |
|---|---|---|---|
| Hive Metastore | 4.2.1; `HIVE_IMAGE` (`standalone-metastore-4.2.1`) is used only as a build stage (`HIVE_VERSION`, `HIVE_IMAGE`) | its own Hadoop 3.4.1, not Spark's | The Iceberg REST catalog servlet of the official image is **disabled** (`metastore.catalog.servlet.port=-1` in `metastore-site.xml`, with the catalog servlet factory pointed at the property servlet, the Acid-only compactor optimizer and the housekeeping task list without the Iceberg service; see [Facts about the built images](#facts-about-the-built-images-tasks-14-and-15)) and the Iceberg handler and REST catalog jars are pruned from the image (none in `/opt/hive/lib`); the metastore speaks binary Thrift only. Re-enabling the REST catalog means restoring the jars and putting it behind the authenticated gateway (condition H6 below). Task 1.4 builds FROM `HIVE_RUNTIME_BASE_IMAGE` and copies `/opt/hive` and `/opt/hadoop` (Hadoop 3.4.1) from `HIVE_IMAGE`. The official image's own runtime is stale: UBI 9 minimal base layer 9.4 (2024-06-06), updated by `microdnf update` at build time (2026-08-21) to RHEL 9.8, but with Temurin JRE 21.0.3 and old bundled jars (see [Security notes](#security-notes-and-accepted-risks)) |
| Hive Metastore runtime base | Eclipse Temurin JRE 21.0.13.1+2 on Ubuntu 24.04 (`HIVE_RUNTIME_BASE_IMAGE`) | Java 21, like the image it replaces | Current Java 21 runtime; see [Selection notes](#selection-notes) |
| `hadoop-aws` for the metastore | 3.4.1 (`HIVE_HADOOP_AWS_*`) | exactly `HIVE_HADOOP_VERSION` | Already in `HIVE_IMAGE` under `/opt/hadoop/share/hadoop/tools/lib/` (byte-identical to Maven Central); it is not on the default classpath |
| AWS SDK v2 `bundle` for the metastore | 2.24.6 (`HIVE_AWS_SDK_BUNDLE_*`) | `aws-java-sdk-v2.version` of `hadoop-project:3.4.1` | `HIVE_IMAGE` does not ship the SDK bundle; S3A needs it to create `s3a://` locations |
| Hive client of Spark, baked into the Spark image | Hive 4.2.1 client jars (147 jars, 113 MB on disk) copied, pruned, from the pinned `HIVE_IMAGE` stage into `/opt/hive-metastore-client`; `spark.sql.hive.metastore.version 4.1`, `spark.sql.hive.metastore.jars path`, `spark.sql.hive.metastore.jars.path file:///opt/hive-metastore-client/*.jar` (`SPARK_HIVE_METASTORE_SHIM`, `HIVE_VERSION`, `HIVE_IMAGE`) | Thrift API of HMS 4.2.1; shim `4.1` must exist in Spark | The shim is a pinned value: `spark-hive_2.13-4.2.1.jar` of the Spark image contains `org/apache/spark/sql/hive/client/Shim_v4_1.class`, and it must move with the `spark-stack` and `hive-stack` groups (the Spark image build asserts it). Spark's built-in Hive client (2.3.10, `builtin`) cannot read tables from HMS 4.2.1: `get_table` fails with `Invalid method name: 'get_table'` (the 4.x server dropped the legacy Thrift calls), although `CREATE DATABASE` works. [Spark's documentation](https://spark.apache.org/docs/4.2.1/sql-data-sources-hive-tables.html) lists metastore versions 2.0.0 to 2.3.10, 3.0.0 to 3.1.3 and 4.0.0 to 4.1.0, so 4.1 is the newest shim in Spark 4.2; it says the `path` jars "should be the same version" as `spark.sql.hive.metastore.version`, and here they are 4.2.1 under the 4.1 shim (see [Security notes](#security-notes-and-accepted-risks)). `jars=maven` is forbidden by rule 2 and `builtin` does not work, hence `path`. Both Spark and the Hive client jars come from pinned images, so the client moves with `HIVE_IMAGE` (group `hive-stack`) |
| Trino | 484 (`TRINO_IMAGE`) | HMS Thrift API; Delta tables written by Delta 4.4.1 | Trino reads and writes the same Delta tables through the metastore; its image ships its own Java 25 |
| PostgreSQL | 18.7 on Debian 13 trixie (`POSTGRES_IMAGE`) | keep the Debian release fixed across minor upgrades | Changing the base distribution changes glibc, which can change collation order and requires reindexing text indexes |
| RustFS | 1.0.7 (`RUSTFS_IMAGE`), with the `rc` CLI 0.1.38 (pre-1.0) bundled in the image | S3A path-style access, multipart, rename; `rc` commands used by `storage-init` | ADR-001; to be validated by the S3A test in task 1.2. `storage-init` depends on `rc` for bucket creation and for the least-privilege workload user and policy (`rc bucket create --ignore-existing`, `rc admin policy create`, `rc admin user add`, `rc admin policy attach`); `rc` is pre-1.0, so its commands can change between releases. **Any `RUSTFS_IMAGE` bump must re-test `storage-init`** (buckets, user, policy) |
| rclone | 1.76.1 (`S3_CLI_IMAGE`) | S3 API of RustFS | Not used by Compose: `storage-init` uses the `rc` CLI bundled in `RUSTFS_IMAGE` (see the RustFS row). Kept pinned for its two candidate consumers only: the task 1.7 smoke tests and the task 1.9 MinIO to RustFS sync procedure. If neither adopts it, the entry is removed at the end of phase 1. See [Selection notes](#selection-notes) |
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
- **Hive Metastore runtime base: `eclipse-temurin:21.0.13.1_2-jre-noble`** rather than the `ubi9-minimal` flavour of the same JRE: same OS family as the Spark image (Ubuntu, apt) and smaller (102 MB against 121.5 MB compressed, amd64). It has `bash` and `/usr/bin/ps`, and the image installs no new apt packages (it only upgrades `libc6`, `libc-bin` and `locales` from `UBUNTU_SNAPSHOT`). `envsubst` (used by the official image's entrypoint) is not needed: the metastore configuration expands `${env.VAR}` itself, through Hadoop's `Configuration`. `HIVE_VERSION` is read by the Hive Dockerfile (a build-time check of the metastore server jar, `hive-standalone-metastore-server-<version>.jar`) and by the Spark image's `verify-build.sh` (check of the baked client jars); nothing reads a `HIVE_VER` variable. The base runs as root (uid 0): task 1.4 creates a non-root `hive` user, sets `USER`, and removes the Hadoop jars the metastore does not need (e.g. `avro-1.9.2`, netty 4.1.100).
- **PostgreSQL** uses the Debian (glibc) variant `18.7-trixie`, which has the same digest as the upstream default `18.7` tag and matches the other Debian-based images. Alpine uses musl, whose locale support is limited, and that affects libc collations.
- **RustFS** uses the default `1.0.7` variant (Alpine/musl, 139 MB compressed), the same digest as upstream `latest`. A `1.0.7-glibc` variant (Ubuntu 26.04 base, 199 MB) exists if the musl build ever shows a problem.
- **Superset** uses `6.1.0-py312`. The plain `6.1.0` and `6.1.0-lean` tags are the same lean build on Python 3.10.21, which reached end of life in October 2026; the `py312` preset builds the same `lean` target on Python 3.12.14.
- **Docker socket proxy: `wollomatic/socket-proxy` 1.14.0** rather than `tecnativa/docker-socket-proxy`. wollomatic allows each HTTP method through its own regex over API paths, restricts which clients may connect (`-allowfrom`) and which host directories may be bind-mounted (`-allowbindmountfrom`), runs as user 65534 in a 6 MB image and has cosign-signed releases (1.13.0 to 1.14.0 between August and November 2026). Tecnativa enables whole API sections, and a single global `POST` switch opens every write operation on them; it cannot restrict bind mounts, its image runs as root, and its latest GitHub release (v0.6.0, 2026-11-17) has no published image (the newest image tag is v0.5.0).
- **rclone 1.76.1 (`S3_CLI_IMAGE`), originally chosen as the S3 CLI for `storage-init`**, rather than `amazon/aws-cli` 2.43.7. rclone is 34 MB compressed against 147 MB, is multi-arch, has an actively maintained S3 backend with a generic `Other` provider for S3-compatible servers and can be configured entirely through `RCLONE_CONFIG_<REMOTE>_*` environment variables, so the one-shot job needs no config file. Superseded for bucket creation: Compose's `storage-init` uses the `rc` CLI bundled in the RustFS image (0.1.38, pre-1.0), which also creates the least-privilege workload user and policy. rclone is kept pinned only as a candidate for the task 1.7 smoke tests and the task 1.9 MinIO to RustFS sync, and is removed at the end of phase 1 if neither adopts it.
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
| `spark-stack` | `SPARK_*` (including `SPARK_HIVE_METASTORE_SHIM`, which a `hive-stack` change must also re-check), `SCALA_BINARY_VERSION`, `HADOOP_VERSION`, `HADOOP_AWS_*`, `AWS_SDK_BUNDLE_*`, `ANALYTICS_ACCELERATOR_S3_*`, `DELTA_*`, `JACKSON_DATATYPE_JDK8_*`, `UNITYCATALOG_*`, plus `pyspark-client` in every `uv.lock` (and `delta-spark`, only if it is adopted) |
| `hive-stack` | `HIVE_*` (`HIVE_IMAGE`, `HIVE_RUNTIME_BASE_IMAGE`, `HIVE_HADOOP_*`, `HIVE_AWS_SDK_BUNDLE_*`) |
| `python` | `PYTHON_VERSION`, `PYTHON_SLIM_IMAGE`, `PYTHON_STANDALONE_*`, the Python suffix of `AIRFLOW_IMAGE` |
| `docker-engine` | `DOCKER_CE_VERSION`, `CONTAINERD_IO_VERSION`, `DOCKER_BUILDX_PLUGIN_VERSION`, `DOCKER_COMPOSE_PLUGIN_VERSION`, `BUILDKIT_IMAGE`. BuildKit must match the BuildKit embedded in the engine, so they move in one pull request; CI (task 1.8) asserts that the BuildKit version reported by `docker buildx inspect` equals the `BUILDKIT_IMAGE` tag. That proves only that the builder uses `BUILDKIT_IMAGE`; on every bump of the group, also verify by hand that it equals the BuildKit vendored by moby (see [Dockerfile build behaviour](#dockerfile-build-behaviour-verified)) |
| `uv` | `UV_VERSION` and `UV_IMAGE`, one version in two keys |
| `airflow` | `AIRFLOW_VERSION` and `AIRFLOW_IMAGE`, one version in two keys (the Python suffix of the image stays under the `python` group rules) |
| ungrouped | everything else: `POSTGRES_JDBC_*`, `JUST_*`, the CI tool images, the base images of the host-setup tests (`UBUNTU_*_IMAGE`, `DEBIAN_*_IMAGE`), the other service images, and the Python libraries in each `uv.lock` other than `pyspark-client` (for example numpy, pandas and pyarrow of the Spark image: Renovate updates them lock by lock; `pandas` stays below 3 and the Python minor is guarded by the `python` group) |

Renovate proposes only the entries that have a manager in `renovate.json`: `SPARK_VERSION`, `DELTA_VERSION`, `UNITYCATALOG_VERSION`, `HIVE_VERSION`, `AIRFLOW_VERSION`, `PYTHON_VERSION`, `PYTHON_STANDALONE_RELEASE`, `UV_VERSION`, `JUST_VERSION`, `POSTGRES_JDBC_VERSION`, the four `docker-engine` version keys (`DOCKER_CE_VERSION`, `CONTAINERD_IO_VERSION`, `DOCKER_BUILDX_PLUGIN_VERSION`, `DOCKER_COMPOSE_PLUGIN_VERSION`) and every `*_IMAGE` key (the Spark, Hive, Python and Airflow images, the service images, the CI tool images and the test-fixture images). The derived entries have no manager and must equal what the leader ships: `SCALA_BINARY_VERSION`, `SPARK_HIVE_METASTORE_SHIM`, `HADOOP_VERSION`, `HADOOP_AWS_VERSION`, `AWS_SDK_BUNDLE_VERSION`, `ANALYTICS_ACCELERATOR_S3_VERSION`, `DELTA_SPARK_ARTIFACT`, `DELTA_UNITYCATALOG_VERSION`, `JACKSON_DATATYPE_JDK8_VERSION`, `UNITYCATALOG_SPARK_ARTIFACT`, `HIVE_HADOOP_VERSION`, `HIVE_HADOOP_AWS_VERSION`, `HIVE_AWS_SDK_BUNDLE_VERSION`, and so on. The same holds for every `*_SHA256` and for the `*_SNAPSHOT` keys. The `version-researcher` re-derives all of them. A new minor or major of Spark, Delta, Unity Catalog or Hive, a new Java major of `HIVE_RUNTIME_BASE_IMAGE` and a new minor of `POSTGRES_JDBC_VERSION` wait in the Renovate Dependency Dashboard until someone approves them; the `version-researcher` approves a Spark minor only when Delta and Unity Catalog support it. The CI tool images and the test-fixture images (`UBUNTU_*_IMAGE`, `DEBIAN_*_IMAGE`) are proposed on a weekly schedule, and the GitHub Actions are one weekly pull request (group `github-actions`).

CI re-downloads every checksummed artifact for both architectures, and verifies every image digest and its `linux/amd64` and `linux/arm64` entries, whenever `versions.env` or a Dockerfile changes and every week.

Renovate's lock maintenance uses its own `uv`. CI re-locks every `uv` project with the pinned `uv` (`UV_IMAGE`) and fails on a diff, so apply lock changes with `just lock <image>` or `scripts/ci/lock-tools.sh`, never with another `uv`.

In `renovate.json`, the rule "python group: patch updates only" disables minor and major updates of the `python` image, so a Python minor upgrade (for example 3.13 to 3.14) is a manual change across the whole group, and the build-time checks fail if any image drifts.

The tooling used in the steps below: `docker-bake.hcl` and `just build` exist since tasks 1.4 and 1.5; the smoke tests and `just test` arrive in task 1.7, and `renovate.json` and CI in task 1.8.

Steps for a `spark-stack` change:

1. Renovate opens a single pull request for the group. Nothing in it is merged on its own.
2. The `version-researcher` re-derives the chain from primary sources: the Hadoop version from the new Spark image's jars and from `spark-parent`; `hadoop-aws` and its compile dependencies (SDK bundle, analytics accelerator) from `hadoop-project`; the `delta-spark_<spark-minor>_2.13` artifact and the Spark version in its POM; the Delta runtime dependencies against the image's `jars/`; the UC connector; the Python versions. It updates every checksum and digest and this page.
3. `just build` rebuilds the images (plain `docker buildx bake` fails validation by design: it does not pass `versions.env`). The Spark image build fails if `hadoop-aws` differs from the bundled Hadoop, and every image that ships `pyspark-client`, and the Spark image, fails if `pyspark-client` differs from `SPARK_VERSION` or the Python minor differs from `PYTHON_VERSION`.
4. CI brings up the core with `docker compose up --wait` and runs the smoke tests (`just test`), with and without the `scale` profile: S3A read and write against RustFS, Delta create, insert, update and time travel, metastore catalog, distributed executors.
5. The pull request is merged only when the smoke tests pass. Patch updates follow the same path; a new Spark minor also needs the matching `delta-spark_<minor>_2.13` and UC connector to exist as stable releases.

Additional steps for a `hive-stack` change: besides the checks above, re-diff the five metastore settings that switch the Iceberg features off against the defaults of the new `MetastoreConf`: the three class lists (`metastore.task.threads.remote`, `compactor.table.optimizers`, `metastore.catalog.servlet.factory`) and the two servlet ports (`metastore.catalog.servlet.port`, `hive.metastore.properties.servlet.port`). Also re-check that Spark's shim (`SPARK_HIVE_METASTORE_SHIM`) still exists. The Hive build stage asserts that the classes named in the three class lists exist in the jars, but nothing checks the port keys: a renamed port key would be ignored and its default would apply, silently breaking H6.

## Tooling

Build and CI tooling, resolved on 2026-12-11 (inputs of tasks 1.4, 1.5 and 1.8). Every value is in `versions.env`, except the GitHub Actions: those are pinned by full commit SHA, with the release tag in a comment, in the workflow files under `.github/workflows/` (CLAUDE.md, rule 3, exceptions), so a version-bump pull request reviews the SHA and the tag together.

### Reproducible apt

**Consumers.** `UBUNTU_SNAPSHOT` is used by both locally built images: the Hive Metastore image (noble) and the Spark image (jammy) point apt at the snapshot and upgrade **only** `libc6`, `libc-bin` and `locales` from it (noble `2.39-0ubuntu8.12` to `8.13`, jammy `2.35-0ubuntu3.18` to `3.19`, because the base images' glibc predates a published fix); nothing else is installed. `DEBIAN_SNAPSHOT` is **reserved**: no consumer today, removed at the end of phase 1 if still unused (same treatment as `S3_CLI_IMAGE`). The recipes below were tested for all three bases.

An `apt-get install` in a Dockerfile resolves to whatever the archive holds at build time, so two builds of the same Dockerfile differ. The Ubuntu and Debian snapshot services serve the archive as it was at a given moment, and `versions.env` pins that moment:

| Key | Value | Used by | Archive |
|---|---|---|---|
| `UBUNTU_SNAPSHOT` | `20261211T000000Z` | `HIVE_RUNTIME_BASE_IMAGE` (Ubuntu 24.04 noble, apt 2.8.4) and `SPARK_IMAGE` (Ubuntu 22.04 jammy, apt 2.4.15): `--only-upgrade libc6 libc-bin locales` | `https://snapshot.ubuntu.com/ubuntu/<ID>/` |
| `DEBIAN_SNAPSHOT` | `20261211T000000Z` | reserved (no consumer today); would apply to images based on `PYTHON_SLIM_IMAGE` (Debian 13 trixie, apt 3.0.4) | `http://snapshot.debian.org/archive/debian/<ID>/` and `.../debian-security/<ID>/` |

The ID is a UTC timestamp, `YYYYMMDDTHHMMSSZ`. Ubuntu serves any timestamp after 2023-03-01 ([snapshot service](https://documentation.ubuntu.com/server/how-to/software/snapshot-service/)); Debian redirects a timestamp to the nearest archive state. The IDs are refreshed by hand (the `version-researcher`), together with the base image digests; Renovate does not bump them. Rule: a snapshot must be **newer than the base image's build date**, otherwise apt may need to downgrade a package that is already installed and the build fails.

**Recipe: rewrite the sources to the snapshot URL.** It is the same on every apt version and architecture and it leaves exactly one source, so nothing can resolve from the live archive. In each Dockerfile, with `ARG UBUNTU_SNAPSHOT` (or `DEBIAN_SNAPSHOT`) fed from `versions.env`, and as `root`:

```dockerfile
# noble (HIVE_RUNTIME_BASE_IMAGE): the image uses the deb822 file ubuntu.sources
RUN set -eux; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/" \
      'Suites: noble noble-updates noble-security' \
      'Components: main universe' \
      'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
      > /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin locales; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# jammy (SPARK_IMAGE): the image uses the one-line /etc/apt/sources.list
RUN set -eux; \
    printf '%s\n' \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-updates main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-security main universe" \
      > /etc/apt/sources.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin locales; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# trixie (PYTHON_SLIM_IMAGE): the image uses the deb822 file debian.sources
RUN set -eux; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie trixie-updates' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      '' \
      'Types: deb' \
      "URIs: http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie-security' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      > /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false update; \
    apt-get install -y --no-install-recommends <packages>; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old
```

Notes:

- The Spark image's default user is not root: use `USER root` for the step and switch back afterwards. The Hive base image already runs as root.
- The `Suites:` lines drop `*-backports`; `restricted` and `multiverse` are dropped too. Add them back, with the same snapshot URL, only if a package needs them.
- `Check-Valid-Until=false` is needed for Debian only: the snapshot `InRelease` files of `trixie-updates` and `trixie-security` carry `Valid-Until` seven days after their `Date`, so apt refuses them once the snapshot is older than a week. The `trixie` file has none; Ubuntu's snapshot files have none.
- Integrity does not depend on the transport: apt verifies the signed `InRelease` against the distribution keyring named in `Signed-By`. Ubuntu uses https (the Spark and Hive images have `ca-certificates`); Debian was tested with http.
- Not used on purpose: apt's own `--snapshot` option, the `Snapshot:` field and `APT::Snapshot`. Tested on the pinned noble image (apt 2.8.4), they still download the live `archive.ubuntu.com` and `security.ubuntu.com` indexes next to the snapshot ones; apt 2.4.15 on jammy needs `[snapshot=yes]` in every source line (Ubuntu documentation, not run); and apt's built-in host table has no entry for `ports.ubuntu.com`, the usual arm64 mirror (`apt-config dump`). On trixie (apt 3.0.4) the `--snapshot` flag also mixed live and snapshot sources.
- The `debian.sources` of `python:3.13.18-slim-trixie` already mentions a snapshot (`# http://snapshot.debian.org/archive/debian/20261123T000000Z`), but only in a comment: its source is the live `deb.debian.org`. The recipe replaces the file.
- The recipes were run as Docker builds on amd64 with the pinned base images; arm64 was checked only over HTTP (the snapshot hosts serve the arm64 indexes and pool files of the same IDs), not by running an arm64 build.
- A build that cannot reach the snapshot host fails; it never falls back to the live archive.
- Keep the whole cleanup line (apt lists, `/var/cache/apt`, `/var/log/apt`, `dpkg.log`, `alternatives.log`, the ldconfig `aux-cache` and the debconf `*-old` files), exactly as in `images/hive/Dockerfile` and `images/spark/Dockerfile`: those files carry timestamps and caches, and removing them is what keeps the layers reproducible.

### CI tool images (task 1.8)

All run as containers by digest, so the workflows need no installer action. Each digest is the multi-arch index; each tool was run once on 2026-12-11 (`docker run --rm`); actionlint, Renovate and the host-setup base images were added and run on 2026-12-12.

The version of each tool is the tag of its key in `versions.env`.

| Tool | `versions.env` key | Notes |
|---|---|---|
| hadolint | `HADOLINT_IMAGE` | `ghcr.io` and Docker Hub have the same digest. Not signed |
| ShellCheck | `SHELLCHECK_IMAGE` | Docker Hub only. Not signed |
| Trivy | `TRIVY_IMAGE` | Vulnerability scanner and SBOM generator; see below. Signed keyless |
| cosign | `COSIGN_IMAGE` | Signature verification. Signed keyless (identity `keyless@projectsigstore.iam.gserviceaccount.com`, issuer `https://accounts.google.com`) |
| actionlint | `ACTIONLINT_IMAGE` | Linter for the GitHub workflows. Docker Hub only (no `ghcr.io` image). Signature not checked |
| Renovate | `RENOVATE_IMAGE` | Used only to run `renovate-config-validator` (`--entrypoint renovate-config-validator`), locally and in CI. The plain tag is the slim image; the `-full` tag bundles every language toolchain and is not used. `ghcr.io` and Docker Hub have the same digest. Renovate publishes releases several times a day, so the key is on the weekly schedule. Signature not checked |
| Ubuntu 24.04, Ubuntu 26.04 | `UBUNTU_2404_IMAGE` (`noble-20261120.1`), `UBUNTU_2604_IMAGE` (`resolute-20261123`) | Base images of the `scripts/bootstrap-host.sh --dry-run` and function tests; test fixtures that never reach a built image. Docker Official Images, dated tags; the floating tags `24.04` and `26.04` resolve to the same digests. Indexes list `linux/amd64` and `linux/arm64` (reported as `linux/arm64/v8`). Signature not checked |
| Debian 12, Debian 13 | `DEBIAN_12_IMAGE` (`bookworm-20261123`), `DEBIAN_13_IMAGE` (`trixie-20261123`) | Same purpose and properties as the Ubuntu rows; the floating tags `12` and `13` resolve to the same digests. Signature not checked |

**Scanner: Trivy rather than Grype** (compared on 2026-12-11; Grype is not pinned, and `anchore/grype` is mentioned for information only). Both are actively maintained: on that date Trivy's latest release was 0.77.0 (2026-12-01, after three 0.76.x releases between 2026-10-14 and 2026-11-05) and Grype's was 0.122.1 (2026-11-18, after 0.122.0 on 2026-11-16).

| Criterion | Trivy | Grype |
|---|---|---|
| Vulnerability database | `trivy-db` (about 2 GB unpacked) from `ghcr.io/aquasecurity/trivy-db`, with mirror fallbacks. Scanning JARs also downloads the Java DB (967 MiB download, 1.6 GB unpacked, measured), used to identify JARs without Maven metadata | One database, 218 MB (`vulnerability-db_v6.1.10`, 2026-12-11), from `grype.anchore.io`; no second database |
| Offline | Verified: after one online run, `--skip-db-update --skip-java-db-update --offline-scan` scanned an image with `--network none` ([air-gap docs](https://trivy.dev/docs/latest/advanced/air-gap/)) | `grype db import`, `GRYPE_DB_AUTO_UPDATE=false` (not run) |
| SBOM | Built in: `--format cyclonedx` produced CycloneDX 1.7 from an image (verified); SPDX too; scans SBOMs | Reads SBOMs; producing one needs Syft, a second tool and a second pinned image |
| Accepted risks | `.trivyignore.yaml` with a `statement` and `expired_at` for each ID ([docs](https://trivy.dev/docs/latest/configuration/filtering/)), so an accepted risk in [Security notes](#security-notes-and-accepted-risks) can expire and is reviewed again | `.grype.yaml` ignore rules and OpenVEX |
| Image provenance | The image index is signed keyless by Aqua's release workflow; verified with cosign (below) | No cosign signature found with `cosign verify` |

The price of Trivy is the database size and one supply-chain incident: on 2026-03-19 and 2026-03-22 a malicious Trivy v0.69.4 release, force-pushed tags of `aquasecurity/trivy-action` and `aquasecurity/setup-trivy`, and Docker Hub images 0.69.5 and 0.69.6 were published with stolen credentials ([GHSA-69fq-xp46-6x23](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23)); the advisory lists 0.69.3 and earlier as unaffected, and GitHub immutable releases were enabled for the project on 2026-03-03; the pinned version is far past the affected ones. The mitigations are part of the decision:

- run Trivy only through `TRIVY_IMAGE` (digest), never through `aquasecurity/trivy-action`, `aquasecurity/setup-trivy` or an install script;
- verify the image with cosign before the first scan of a run: `cosign verify --certificate-identity "https://github.com/aquasecurity/trivy/.github/workflows/reusable-release.yaml@refs/tags/v${TRIVY_TAG}" --certificate-oidc-issuer https://token.actions.githubusercontent.com "$TRIVY_IMAGE"`, where the workflow derives `TRIVY_TAG` from the tag of `TRIVY_IMAGE`, so no version literal lives in the workflow (the identity was verified for the index digest of the pinned tag, on `ghcr.io` and on Docker Hub; its form is `.../reusable-release.yaml@refs/tags/v<version>`);
- cache `~/.cache/trivy` (about 3.6 GB with the Java DB) between runs, keyed by date, instead of downloading it on every run; if a run must not hit the network, use the offline flags above.

If the database size or the incident record becomes a problem, Grype is the replacement: it needs `GRYPE_IMAGE` and `SYFT_IMAGE` in `versions.env`.

### Verifying the pinned third-party images with cosign (task 1.8)

Only images that publish signatures can be verified. Checked on 2026-12-11 with `COSIGN_IMAGE`:

| Image | Result |
|---|---|
| `DOCKER_SOCKET_PROXY_IMAGE` (wollomatic/socket-proxy 1.14.0) | Signed with a **key pair**, not keyless: the digest in `versions.env` verifies with the project's public key (signature stored on Docker Hub; Rekor entry verified offline) |
| `TRIVY_IMAGE` | Signed keyless (GitHub Actions identity above) |
| `HADOLINT_IMAGE`, `SHELLCHECK_IMAGE`, Grype | No signature found |
| `ACTIONLINT_IMAGE`, `RENOVATE_IMAGE`, `UBUNTU_*_IMAGE`, `DEBIAN_*_IMAGE` | Signature not checked |

Trust anchor for the socket proxy (it lives in `scripts/ci/verify-signatures.sh`, as the SHA-256 constant below, and in `.github/cosign/socket-proxy.pub`, not in `versions.env`, so a version-bump pull request cannot replace it):

```
-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEYdXlfRbkO6KqPU7Khn1mSjbOIaD3
um421A0NeT1wi840iWNp6MVKyj3tpnAyaQcLgd5/22O+eEHY+5+EHwB+eA==
-----END PUBLIC KEY-----
```

ECDSA P-256; SHA-256 of the DER encoding `4c35848505d94226aaf5112e69e46674434a02fd2a5b951414e9049ada0c3928`; SHA-256 of the PEM file `d42f66d2cf647897edc9a6425449d949e6a75e5cf20c5cd18ea7bd369701e5b1`. First-party sources, all identical: [`cosign.pub` at tag 1.14.0](https://raw.githubusercontent.com/wollomatic/socket-proxy/1.14.0/cosign.pub) (and at `main` and at 1.0.0), [`SECURITY.md`](https://github.com/wollomatic/socket-proxy/blob/main/SECURITY.md) (PGP-signed by the maintainer, "Signed Docker Images"), [wollomatic.de/socket-proxy/cosign.pub](https://wollomatic.de/socket-proxy/cosign.pub) and the [README](https://github.com/wollomatic/socket-proxy#readme) ("Every socket-proxy release image is signed with Cosign"). Command: `cosign verify --key cosign.pub "$DOCKER_SOCKET_PROXY_IMAGE"` (cosign 3.1.6 accepts the legacy signature format used here). `scripts/ci/verify-signatures.sh` verifies with `.github/cosign/socket-proxy.pub` and fails if the file's SHA-256 differs from the constant in the script (the PEM-file SHA-256 above).

### Dockerfile build behaviour (verified)

**One BuildKit for local and CI builds.** Dockerfiles carry no `# syntax=` line: the Dockerfile frontend is the one bundled in BuildKit, and BuildKit comes with the pinned Docker Engine (the BuildKit version reported by `docker buildx inspect default` on the pinned engine, which is the tag of `BUILDKIT_IMAGE`). CI uses the same BuildKit: the workflow reads `BUILDKIT_IMAGE` (a multi-arch index digest) from `versions.env` and passes it to `docker/setup-buildx-action` as `driver-opts: image=<BUILDKIT_IMAGE>` (docker-container driver). Without it the action pulls the unpinned `moby/buildkit:buildx-stable-1`. `BUILDKIT_IMAGE` and the engine keys form the Renovate group `docker-engine`; CI asserts that the BuildKit version of `docker buildx inspect` equals the `BUILDKIT_IMAGE` tag, which proves only that the builder uses `BUILDKIT_IMAGE`, not that it is the engine's BuildKit. On every `docker-engine` bump, verify that `BUILDKIT_IMAGE` equals the BuildKit vendored by moby at tag `docker-v<DOCKER_CE_VERSION without the revision>`: the `github.com/moby/buildkit` line of `go.mod` (and `vendor/modules.txt`; older moby releases used `vendor.mod`). Checked on 2026-12-12 for the current pins: `docker-v29.10.2` vendors `github.com/moby/buildkit v0.35.2`, equal to `BUILDKIT_IMAGE` (and to `docker buildx inspect default`).

Verified on 2026-12-11 on the pinned engine, a Dockerfile with no `# syntax=` line builds `COPY --from=<image>@sha256:...` and `ADD --checksum=sha256:... <https URL>`, and fails on a wrong checksum with `digest mismatch`. Files added with `ADD` from a URL are created with mode `0600` and owned by root: add `--chmod=0644` when a non-root user must read them (for example the JARs under `/opt/spark/jars`).

### Facts about the built images (tasks 1.4 and 1.5)

- Spark talks to HMS 4.2.1 through the 4.1 shim (`SPARK_HIVE_METASTORE_SHIM`), using a pruned Hive 4.2.1 client jar set (147 jars) baked into `/opt/hive-metastore-client`. Spark's built-in Hive 2.3 client fails against HMS 4.2.1 with `Invalid method name: 'get_table'`.
- The S3 endpoint variable is `AWS_ENDPOINT_URL` (standard, read natively by boto3 and `object_store` clients); `S3_ENDPOINT_URL` no longer exists.
- Locally built images are named `flumendata.local/hive:<HIVE_VERSION>` and `flumendata.local/spark:<SPARK_VERSION>` (registry-qualified, never resolvable on Docker Hub).
- `HIVE_VER` was removed: nothing reads it.
- Trivy needs `--timeout 60m` to scan the Spark image.
- **Spark runtime identity (condition C4, linked to H3).** The Spark image runs as the dedicated user `sparkrt`, uid and gid 10002, with no supplementary groups and shell `nologin`; its home is `/opt/spark/work-dir`. `/opt/spark` stays owned by `185:185`, as the base image ships it, while `/opt/python`, `/opt/hive-metastore-client`, the added jars and the configuration are owned by root. Only `/opt/spark/work-dir` is writable (besides `/tmp` and the usual OS scratch directories); `HOME`, `SPARK_LOG_DIR`, `SPARK_WORKER_DIR`, `SPARK_PID_DIR` and `spark.local.dir` all live under it. `verify-build.sh` asserts this at build time (non-root, non-185 uid, nologin shell, no group- or world-writable files outside the work directory, no setuid or setgid file). Compose must never start Spark as root or as 185, because the base image's entrypoint switches a root start to 185.
- **Hadoop identity.** The Spark image sets `HADOOP_USER_NAME=spark`, so the metastore owner of databases and tables, the user shown by the Spark and History UIs and the owner of S3A objects stay `spark` whatever the OS user (`sparkrt`) is. Compose must not override it; `verify-build.sh` asserts the value.
- **`connect-repl` removed.** `/opt/spark/jars/connect-repl` (the `spark-connect-shell` client) is not in the image; the Spark CRITICAL count dropped accordingly (see [Accepted Trivy findings](#accepted-trivy-findings-in-the-built-images)).
- **Metastore settings that switch the Iceberg features off** (`metastore-site.xml` of the Hive image; the Iceberg jars stay removed): `metastore.catalog.servlet.factory` is `org.apache.hadoop.hive.metastore.PropertyServlet`, because the metastore loads the catalog servlet factory class unconditionally at start, whatever the port says, and the default factory is an Iceberg class; `metastore.catalog.servlet.port` and `hive.metastore.properties.servlet.port` are pinned to `-1` (the property servlet's own port, which keeps that factory from returning a servlet) as the second guard, so that it never depends on a default; `compactor.table.optimizers` is the Acid table optimizer only; `metastore.task.threads.remote` is the default list minus the Iceberg housekeeper service. Re-enabling Iceberg means restoring the jars and these settings and putting the servlet behind the authenticated gateway (condition H6).
- **Build tooling.** `just lock <image> [uv lock arguments]` regenerates `images/<image>/uv.lock` with the pinned uv, from `images/lock.Dockerfile` (generic for every image); `scripts/ci/lock-tools.sh` does the same for the CI tools. CI re-locks every `uv` project with the pinned `uv` and fails on a diff, and Renovate's lock maintenance uses its own `uv`, so lock changes are applied with these commands. `just build` derives `SOURCE_DATE_EPOCH` and the revision label from the last commit that touched any of the image inputs (`images/hive`, `images/spark`, `conf/hive`, `conf/spark`, `versions.env`, `docker-bake.hcl`), so a docs-only commit keeps the build cache; when those paths have uncommitted changes the revision gets a `-dirty` suffix. Without git history the fallback is the Unix timestamp `1767225600` (2026-01-01T00:00:00Z) and revision `unknown`; builds from a tarball stay reproducible.
- **Reproducibility check (2026-12-11).** Two `--no-cache` builds of the same tree gave identical image IDs for each image. The IDs are not recorded here: they came from an uncommitted tree and cannot be reproduced from any commit. Task 1.8's CI records the BuildKit manifest and config digests of each image per commit (artifact `image-record-<sha>`, kept 90 days) instead of `docker image inspect .Id`, which depends on the image store; the config digest is `-` when the build uses BuildKit's `type=docker` exporter, which does not report it (this comes from the exporter, not from the image store). Local reproduction of the `containerimage.digest` recorded by CI needs the containerd image store (the default on fresh Docker Engine 29 installs; an engine upgraded from an older version keeps the classic store, so check that `docker info` lists `io.containerd.snapshotter.v1` under DriverStatus) or a `docker-container` builder created from `BUILDKIT_IMAGE`. The classic image store with the `docker` driver may report different fields, for example only the config digest, so its values are not comparable.

## Security notes and accepted risks

Known advisories in the pinned components and what is done about them (advisory data from [OSV](https://osv.dev/) and the GitHub Advisory Database, queried on 2026-12-11).

| Item | Advisories | Decision | Owner |
|---|---|---|---|
| Java runtime of the Spark image | `apache/spark:4.2.1` ships Temurin 21.0.13+9, affected by the [OpenJDK 2026-11-17 advisory](https://openjdk.org/groups/vulnerability/advisories/2026-11-17) (e.g. CVE-2026-114938, hotspot/compiler, CVSS 8.1, Java 17/21/25/27) | Resolved: `SPARK_IMAGE` is `library/spark`, rebuilt with Temurin 21.0.13.1+2, i.e. OpenJDK 21.0.13.1 (2026-11-17) | task 0.3 (done) |
| Spark-bundled Jackson 2.21.2, netty 4.2.13.Final, snappy-java 1.1.10.8 | `jackson-databind` 2.21.2: 16 advisories, 5 high (e.g. [GHSA-j3rv-43j4-c7qm](https://github.com/advisories/GHSA-j3rv-43j4-c7qm), [GHSA-cxp5-3px4-pw24](https://github.com/advisories/GHSA-cxp5-3px4-pw24)); `jackson-core` 2.21.2: 3 high (e.g. [GHSA-p6pp-m3f8-5c89](https://github.com/advisories/GHSA-p6pp-m3f8-5c89)); all fixed in 2.21.7. netty 4.2.13: critical [GHSA-c4c3-7fpv-j4q5](https://github.com/advisories/GHSA-c4c3-7fpv-j4q5) (fixed in 4.2.17) and high ones in `codec-http`, `codec-http2`, `codec-compression`, `handler`. snappy-java 1.1.10.8: [GHSA-gwq9-9ffj-mvrv](https://github.com/advisories/GHSA-gwq9-9ffj-mvrv), [GHSA-q233-g92q-qxp6](https://github.com/advisories/GHSA-q233-g92q-qxp6) (fixed in 1.1.10.9) | Decided in task 1.5: no override (these are Spark's own jars, and replacing them diverges from the tested distribution); the optional drop-ins are in the backlog, see [Accepted Trivy findings](#accepted-trivy-findings-in-the-built-images) | task 1.5 (done) |
| netty relocated inside the AWS SDK bundles | SDK 2.35.4 embeds netty 4.1.126.Final and SDK 2.24.6 embeds 4.1.100.Final (`netty.version` of `aws-sdk-java-pom`); e.g. the client-side [GHSA-57rv-r2g8-2cj3](https://github.com/advisories/GHSA-57rv-r2g8-2cj3) (`HttpClientCodec` response desynchronization, high), fixed in 4.1.133.Final | Accepted: S3A only talks to the internal RustFS endpoint | tasks 1.4, 1.5 |
| Hive Metastore jars and runtime (as analysed before the build) | `libthrift` 0.16.0: 4 high (e.g. [GHSA-6h9h-5c4r-fqgf](https://github.com/advisories/GHSA-6h9h-5c4r-fqgf), [GHSA-8wv5-x4w7-5gww](https://github.com/advisories/GHSA-8wv5-x4w7-5gww)); jetty 9.4.57 and 9.4.53: [GHSA-355h-qmc2-wpwf](https://github.com/advisories/GHSA-355h-qmc2-wpwf); `log4j-core` 2.24.3: 5 moderate (e.g. [GHSA-6hg6-v5c8-fphq](https://github.com/advisories/GHSA-6hg6-v5c8-fphq)); netty 4.1.100.Final; `jackson-databind` 2.12.7.1 and 2.16.1; `avro` 1.9.2 in Hadoop's libraries: critical [GHSA-r7pg-v2c8-mfg3](https://github.com/advisories/GHSA-r7pg-v2c8-mfg3) (CVE-2024-47561). JRE 21.0.3 | Removed in task 1.4: the JRE (replaced by `HIVE_RUNTIME_BASE_IMAGE`), Hadoop's `avro` 1.9.2, netty 4.1.100, jetty 9.4.53 and `jackson-databind` 2.12.7.1 (`images/hive/Dockerfile`; none of them is in `flumendata.local/hive`). The remaining jars are accepted, see [Accepted Trivy findings](#accepted-trivy-findings-in-the-built-images) (H1, H6) | task 1.4 (done) |
| Unity Catalog server images | 0.7.0 and 0.8.0 run on Alpine 3.20.9, whose support [ended on 2026-04-01](https://alpinelinux.org/releases/), with Java 17.0.18 (Corretto 17.0.18.9.1 in 0.7.0, a jlink-built 17.0.18 runtime in 0.8.0), in the range of the OpenJDK 2026-11-17 advisory | Not used before phase 5; the proof of concept rebuilds the server on a pinned Temurin base | task 5.3 |
| RustFS defaults | The image sets `RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS=*` ([Dockerfile](https://github.com/rustfs/rustfs/blob/1.0.7/Dockerfile)); the default build includes FTPS and WebDAV servers ([README](https://github.com/rustfs/rustfs/blob/1.0.7/README.md)) | Set CORS to explicit origins; keep the alternate protocol listeners off; publish only the S3 and console ports | task 1.2 |
| Images that run as root | The `caddy` image defines no user; the `rclone` image defines none either but is not used by Compose (see the matrix) | Run `caddy` with a non-root user; if rclone is adopted in task 1.7 or 1.9, run it as non-root too | tasks 1.7, 1.9, 5.1 |
| Delta on S3A: single-writer log store | Delta's default S3 mode is single-cluster: concurrent writes to a table must come from a single Spark driver, because S3 offers no mutual exclusion; concurrent writes from several drivers "can lead to data loss" ([Delta storage configuration](https://docs.delta.io/delta-storage/)) | Accepted. The constraint is **one driver**, not one cluster: one Spark driver, the Spark Connect server, writes shared tables. Pipelines, Airflow jobs and benchmark result writes go through `sc://spark-connect:15002`, or never write the same table concurrently; a second Spark driver or another Delta-writing engine (Trino, the benchmark engines) must not write a table that the Connect server may write at the same time (ADR-003) | tasks 1.7, 2.3, 4.x |
| Hive client jars under the 4.1 shim | Spark 4.2 documents metastore versions up to 4.1.0; the client jars are 4.2.1 | Accepted, to be confirmed by the task 1.7 smoke tests (catalog test); recheck on every `HIVE_IMAGE` or Spark bump, which move in the `hive-stack` and `spark-stack` groups | tasks 1.5, 1.7 |
| Docker socket proxy | Past advisory [GHSA-c7vj-4cqh-8cv9](https://github.com/wollomatic/socket-proxy/security/advisories/GHSA-c7vj-4cqh-8cv9) (`-allowbindmountfrom` did not restrict every bind-mount source; 1.8.0 to 1.12.3, fixed in 1.13.0; the pinned 1.14.0 is not affected) | Negative tests: a bind mount outside the allowed path and `Privileged: true` must be rejected; CI verifies the cosign signature with the project's public key (see [Tooling](#verifying-the-pinned-third-party-images-with-cosign-task-18)) | tasks 3.2, 1.8 |
| Superset image age | `6.1.0-py312` was last rebuilt on 2026-09-21; 7.0 is still a release candidate (`7.0.0rc3`) | Scan the image; track 7.0 GA | task 2.4 |
| Image scanning | — | Vulnerability scanning of every pinned and built image in CI with Trivy (`TRIVY_IMAGE`), with an expiring ignore file for the risks accepted above; see [Tooling](#tooling) | task 1.8 |

### Accepted Trivy findings in the built images

Scan of the built `flumendata.local/hive:<HIVE_VERSION>` and `flumendata.local/spark:<SPARK_VERSION>` with the pinned Trivy (HIGH and CRITICAL, 2026-12-11): the Hive image has 54 HIGH and 1 CRITICAL findings. For the Spark image the scan found 101 HIGH and 3 CRITICAL; the `connect-repl` client jars were removed afterwards (the `spark-connect-shell` client, `/opt/spark/jars/connect-repl`), so the figures below, **92 HIGH and 2 CRITICAL** (CVE-2026-75595 twice: the SDK bundle and `netty-handler` 4.2.13), are the scanned list minus the findings located in that directory and **were not re-scanned**. Every remaining finding listed in the scan summaries is in a third-party jar bundled by Spark, Hadoop or Hive or in an AWS SDK bundle (no OS package is listed), and fixing one means replacing a jar or a bundle that the project qualified as a whole. The decisions below are the security reviewer's. Task 1.8's expiring Trivy ignore file is generated from this table, so each row lists every ID it covers.

**Conditions the acceptance depends on** (hard conditions from task 1.6 on; breaking one reopens every row that cites it):

- **H1.** HMS 9083, Spark RPC 7077, the worker, executor and block-manager ports and PostgreSQL are never published. Clients (Jupyter, Airflow, the bench runner) reach only Spark Connect 15002 and Trino, never the metastore or Spark RPC, through a separate cluster network.
- **H2.** Spark Connect, the Spark UIs and the History Server publish only on `LOCAL_BIND_ADDRESS`; the LAN reaches them only through the authenticated gateway.
- **H3.** Every metastore and Spark service runs with `no-new-privileges`, `cap_drop: ALL` and `read_only`, with its own `/tmp` tmpfs and only the work directory and `spark.local.dir` writable. Compose must never start Spark as root or as uid 185: the base image's entrypoint switches a root start to 185, and the dedicated runtime user is `sparkrt` (security condition C4, see [Facts about the built images](#facts-about-the-built-images-tasks-14-and-15)).
- **H4 (recommended).** `spark.authenticate` with a secret generated by `scripts/gen-secrets.sh`.
- **H5.** S3A talks only to the internal RustFS. Pointing it at an external or TLS endpoint triggers a new review.
- **H6.** The metastore keeps binary Thrift, both guards (`metastore.catalog.servlet.factory=org.apache.hadoop.hive.metastore.PropertyServlet` and `hive.metastore.properties.servlet.port=-1`, plus `metastore.catalog.servlet.port=-1`) and the REST catalog jars removed.

| Finding (package, version, where) | IDs | Reachability and decision | Conditions | Paths |
|---|---|---|---|---|
| netty relocated inside the AWS SDK bundles: 4.1.100 in `bundle-2.24.6` (Hive), 4.1.126 in `bundle-2.35.4` (Spark); modules `netty-codec`, `-codec-http`, `-codec-http2`, `-handler` | CRITICAL CVE-2026-75595 / GHSA-c4c3-7fpv-j4q5 (`netty-handler`); HIGH CVE-2026-42583 / GHSA-mj4r-2hfc-f8p6, CVE-2026-59901 / GHSA-558v-64gr-wgg4, CVE-2026-33870 / GHSA-pwqr-wmgm-9rr8, CVE-2026-42584 / GHSA-57rv-r2g8-2cj3, CVE-2026-42587 / GHSA-f6hv-jmp6-3vwv, CVE-2026-55831 / GHSA-6jqx-86gh-f27w, CVE-2026-55833 / GHSA-mvh2-crg5-v77c, CVE-2026-56745 / GHSA-jppx-w49h-x2qq, CVE-2026-33871 / GHSA-w9fj-cfpg-grvv, CVE-2026-56819 / GHSA-93wv-jw9v-4972, CVE-2026-44249 / GHSA-3qp7-7mw8-wx86, CVE-2026-45416 / GHSA-x4gw-5cx5-pgmh, CVE-2026-50010 / GHSA-c653-97m9-rcg9 | The CRITICAL one is server-side SNI handling, which the S3A client does not use (assessed, not tested); the SDK's netty is a client toward the internal RustFS only. **Accept.** A newer SDK bundle is not recommended (it diverges from what `hadoop-aws` was qualified against) | H1, H5 | `opt/hive/lib/bundle-*.jar`, `opt/spark/jars/bundle-*.jar` |
| netty 4.1.100 relocated inside `bundle-2.24.6` (Hive only); modules `netty-codec-http2`, `-handler` | HIGH CVE-2025-55163 / GHSA-prj3-ccx8-p6x4, CVE-2025-24970 / GHSA-4g8c-wm8x-jfhw | The CRITICAL one is server-side SNI handling, which the S3A client does not use (assessed, not tested); the SDK's netty is a client toward the internal RustFS only. **Accept.** A newer SDK bundle is not recommended (it diverges from what `hadoop-aws` was qualified against) | H1, H5 | `opt/hive/lib/bundle-*.jar` |
| Spark's own netty 4.2.13.Final (`netty-handler`, `-codec-http`, `-codec-http2`, `-codec-compression`, `-resolver-dns`; the copies that were inside the removed `connect-repl` client jar are gone, count derived, not re-scanned) | CVE-2026-75595 / GHSA-c4c3-7fpv-j4q5 (CRITICAL), CVE-2026-44249 / GHSA-3qp7-7mw8-wx86, CVE-2026-45416 / GHSA-x4gw-5cx5-pgmh, CVE-2026-50010 / GHSA-c653-97m9-rcg9, CVE-2026-55831 / GHSA-6jqx-86gh-f27w, CVE-2026-55833 / GHSA-mvh2-crg5-v77c, CVE-2026-56745 / GHSA-jppx-w49h-x2qq, CVE-2026-56819 / GHSA-93wv-jw9v-4972, CVE-2026-59901 / GHSA-558v-64gr-wgg4, CVE-2026-45674 / GHSA-676x-f7gg-47vc, CVE-2026-47691 / GHSA-5pvg-856g-cp85 | These are Spark's own jars on the internal Spark network. **Accept until a Spark patch release** that moves netty; overriding netty inside Spark is not recommended | H1, H2 | `opt/spark/jars/netty-*.jar` |
| Jackson, every copy: `jackson-databind` and `jackson-core` 2.21.2 (Spark jars), 2.19.2 (`parquet-jackson`), 2.18.6 (shaded in `hadoop-client-runtime`), 2.18.1 (`parquet-hadoop-bundle`), 2.16.1 (Hive `lib`, Spark `hive-metastore-client`) | databind: CVE-2026-54512 / GHSA-j3rv-43j4-c7qm, CVE-2026-54513 / GHSA-rmj7-2vxq-3g9f, CVE-2026-68497 / GHSA-q4xh-88c3-wmh7, CVE-2026-91776 / GHSA-wv8q-qhhj-9h54, CVE-2026-91777 / GHSA-cxp5-3px4-pw24; core: CVE-2026-68494 / GHSA-r7wm-3cxj-wff9, CVE-2026-89407 / GHSA-p6pp-m3f8-5c89, CVE-2026-89425 / GHSA-7hhh-6rmp-j9qf | No default typing is enabled (assessed, not tested). **Accept** | H1, H2 | `opt/hive/lib/jackson-*.jar`, `opt/hive/lib/parquet-hadoop-bundle-*.jar`, `opt/hive-metastore-client/jackson-*.jar`, `opt/hive-metastore-client/parquet-hadoop-bundle-*.jar`, `opt/spark/jars/jackson-*.jar`, `opt/spark/jars/parquet-jackson-*.jar`, `opt/spark/jars/hadoop-client-runtime-*.jar` |
| `libthrift` 0.16.0 (Hive `lib`, Spark `jars`, Spark `hive-metastore-client`) | CVE-2026-43869 / GHSA-7pwc-h2j2-rjgj, CVE-2026-43871 / GHSA-8wv5-x4w7-5gww, CVE-2026-48586 / GHSA-6h9h-5c4r-fqgf | The fix (0.23.0 and 0.24.0) needs a Hive release; the Thrift port is never published. **Accept** | H1 | `opt/hive/lib/libthrift-*.jar`, `opt/hive-metastore-client/libthrift-*.jar`, `opt/spark/jars/libthrift-*.jar` |
| jetty 9.4.57 (Hive `jetty-http`, `jetty-security`), 9.4.58 shaded in `hadoop-client-runtime`, 12.1.8 `jetty-security` in `spark-core` | CVE-2026-2332 / GHSA-355h-qmc2-wpwf, CVE-2026-10050 / GHSA-2fvj-hgj9-j2gr | Web endpoints are the Spark UIs behind the gateway; the metastore's HTTP servlets are disabled. **Accept** | H2, H6 | `opt/hive/lib/jetty-*.jar`, `opt/spark/jars/hadoop-client-runtime-*.jar`, `opt/spark/jars/spark-core_*.jar` |
| `snappy-java` 1.1.10.8 (Spark) and 1.1.10.4 (Hadoop libraries in Hive) | CVE-2026-108106 / GHSA-q233-g92q-qxp6, CVE-2026-93451 / GHSA-gwq9-9ffj-mvrv | **Accept.** Optional drop-in: 1.1.10.9 (see backlog) | H1 | `opt/hadoop/share/hadoop/common/lib/snappy-java-*.jar`, `opt/spark/jars/snappy-java-*.jar` |
| `lz4-java` 1.11.0 (Spark) | CVE-2026-106451 / GHSA-mcr4-qmvw-px4g | Temporary-file handling; services run with read-only roots and private `/tmp`. **Accept.** Optional drop-in: 1.11.4 (see backlog) | H3 | `opt/spark/jars/lz4-java-*.jar` |
| `commons-beanutils` 1.9.4 | CVE-2025-48734 / GHSA-wxr5-93ph-8wr9 | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/commons-beanutils-*.jar`, `opt/hadoop/share/hadoop/common/lib/commons-beanutils-*.jar`, `opt/hive-metastore-client/commons-beanutils-*.jar` |
| `guava` 22.0 / 27.0-jre / 32.0.1 (shaded) / 33.4.8 / 33.6.0 (all copies) | CVE-2026-102554 / GHSA-xxph-c9ww-hj94 | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/guava-*.jar`, `opt/hadoop/share/hadoop/common/lib/guava-*.jar`, `opt/hadoop/share/hadoop/common/lib/hadoop-shaded-guava-*.jar`, `opt/hive-metastore-client/guava-*.jar`, `opt/spark/jars/guava-*.jar`, `opt/spark/jars/spark-network-common_*.jar`, `opt/spark/jars/hadoop-client-runtime-*.jar` |
| `json-smart` 2.5.0 | CVE-2024-57699 / GHSA-pq2g-wx69-c263 | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/json-smart-*.jar` |
| `httpcore5` and `httpcore5-h2` 5.1.3 | httpcore5 CVE-2026-54399 / GHSA-hf6x-8p5f-cgmf; httpcore5-h2 CVE-2026-54428 / GHSA-v3jc-474w-2wm6 | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/httpcore5-*.jar`, `opt/hive-metastore-client/httpcore5-*.jar` |
| `aircompressor` 2.0.2 | CVE-2025-67721 / GHSA-vx9q-rhv9-3jvg | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/aircompressor-*.jar`, `opt/hive-metastore-client/aircompressor-*.jar` |
| `commons-io` 2.8.0 (inside `velocity-engine-core`) | CVE-2024-47554 / GHSA-78wr-2p64-hpwj | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/velocity-engine-core-*.jar`, `opt/hive-metastore-client/velocity-engine-core-*.jar` |
| `jline` 3.9.0 / 3.25.0 / 3.29.0 | jline-builtins CVE-2026-77422 / GHSA-r2xf-8xr9-62gw and CVE-2026-77423 / GHSA-2v9w-34q6-wpqx, jline-remote-telnet CVE-2026-56740 / GHSA-47qp-hqvx-6r3f and CVE-2026-56741 / GHSA-2r2c-cx56-8933 | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/jline-*.jar`, `opt/spark/jars/jline-*.jar`, `opt/spark/jars/hadoop-client-runtime-*.jar` |
| `spring-core` 5.3.39 (Hive) | CVE-2025-41249 / GHSA-jmp9-x22r-554x | Transitive libraries of Hadoop, Hive and Spark behind the internal network (H1). **Accept** | H1 | `opt/hive/lib/spring-core-*.jar` |
| AWS SDK `cloudfront` module inside the SDK bundles (2.24.6 in Hive, 2.35.4 in Spark) | GHSA-443w-3rq3-5m5h | S3A never calls the CloudFront client. **Accept** | none | `opt/hive/lib/bundle-*.jar`, `opt/spark/jars/bundle-*.jar` |

**Recheck trigger:** the next Spark or Hive version bump, or 90 days from 2026-12-11, whichever comes first.

The `Paths` column scopes each ignore entry to the image-relative globs listed, taken from the jar paths in the scan summaries (the `connect-repl` directory is gone and not listed), so the same ID found in any other file still fails the scan. An ID that appears in several rows is limited to the union of their paths. CI fails whenever this table, or one of the `versions.env` inputs listed in the header of `.trivyignore.yaml`, changes. Those inputs are the scanned images and every jar, Python and apt-snapshot pin in them, for example the next Spark or Hive bump, a PostgreSQL JDBC bump or a new `UBUNTU_SNAPSHOT`: review this table, then regenerate the file with `scripts/ci/gen-trivyignore.sh`.

Backlog, optional and **not done now** (each would be kept only if the task 1.7 smoke tests pass): drop-in replacement of the direct Jackson jars 2.21.2 with 2.21.7 (moving `jackson-datatype-jdk8` with it), `snappy-java` 1.1.10.9 and `lz4-java` 1.11.4. Not recommended: a newer AWS SDK bundle, and a netty override inside Spark.

## Verification status

### A. Verified with Docker (closed task 0.3)

All verified on 2026-12-11 with Docker Engine 29.10.2, Compose 5.8.1 and Buildx 0.39.1, pulling only by the digests in `versions.env` (`docker pull <repo>:<tag>@sha256:<digest>`) and running throwaway containers (`docker run --rm`):

1. `docker buildx imagetools inspect` matches the pinned digest of all 14 `*_IMAGE` entries, and each lists linux/amd64 and linux/arm64.
2. `SPARK_IMAGE`: `java -version` reports `Temurin-21.0.13.1+2`; `/opt/spark/jars` holds `hadoop-client-api-3.5.0.jar` and `/opt/spark/RELEASE` says "Spark 4.2.1 ... built for Hadoop 3.5.0"; `command -v` finds no `python`, `python3` or `python3.x`, no file named `python*` exists and `dpkg -l` lists no Python package; `/opt/spark/python` holds `pyspark/` and `lib/py4j-0.10.9.9-src.zip` plus `lib/pyspark.zip`.
3. `HIVE_RUNTIME_BASE_IMAGE`: `java -version` reports `Temurin-21.0.13.1+2` on Ubuntu 24.04.5 LTS; `bash` and `/usr/bin/ps` are present, `envsubst` is not (not needed: the metastore configuration expands `${env.VAR}` itself); the image runs as root (task 1.4 sets a non-root `hive` user).
4. `python --version` is 3.13.18 in `PYTHON_SLIM_IMAGE` and in `AIRFLOW_IMAGE` (where `airflow version` is 3.4.0).
5. `SUPERSET_IMAGE`: Python 3.12.14 in `/app/.venv`; it is the `lean` build target: its 160 packages include none of what the `dev` target adds in the 6.1.0 Dockerfile (`requirements/development.txt`, the `postgres` extra, `mysqlclient`), e.g. no `psycopg2`, `mysqlclient` or `pytest`. Task 2.4 adds the PostgreSQL and Trino drivers.

### B. Verified when the stack exists

1. CPython 3.13.18 is the only Python in the built Spark image, works as `PYSPARK_PYTHON`, and a Python UDF over Spark Connect reports 3.13 on the workers (tasks 1.5, 1.7).
2. The Delta 4.4.1 jar set: a session with `DeltaSparkSessionExtension` and `DeltaCatalog` starts without missing classes (kernel and UC client jars), and create, insert, update and time travel work; `jackson-datatype-jdk8` 2.21.2 works with Spark's Jackson 2.21.2 (tasks 1.5, 1.7).
3. S3A with `hadoop-aws` 3.5.0, SDK 2.35.4 and analytics accelerator 1.3.1 against RustFS 1.0.7: path-style access, multipart upload, directory rename and the SDK's default request checksums (task 1.2).
4. `storage-init` creates the buckets, the workload user and its policy on RustFS with the bundled `rc` CLI 0.1.38 (task 1.2), and keeps working after a `RUSTFS_IMAGE` bump (re-test on every bump). rclone is not part of this check; its candidate uses are in tasks 1.7 and 1.9.
5. Correction: Spark's built-in Hive client 2.3.10 does **not** work against Hive Metastore 4.2.1 (`CREATE DATABASE` works, reading a table fails with `Invalid method name: 'get_table'`), as found while building tasks 1.4 and 1.5. Verified by the reviewer on 2026-12-11, on an isolated network with no egress, with `POSTGRES_IMAGE` and the built Hive and Spark images: the schema initialises (version 4.2.0), the metastore is healthy after a restart without recreating the schema, and `CREATE DATABASE`, `CREATE TABLE`, `SHOW` and `DESCRIBE TABLE` (which calls `get_table`) succeed through the Hive 4.2.1 client jars with the 4.1 shim (`/opt/hive-metastore-client`, `jars path`). The compose-level runtime criteria were met in task 1.6 (restart without schema re-creation, with no `ClassNotFoundException` in the metastore log; `SHOW DATABASES`, `CREATE TABLE` and read-back through Spark Connect). Still open: partitioned tables and Hive 4's metadata transformer (`CREATE`, `DESCRIBE EXTENDED`, `DROP`, re-`CREATE`) in task 1.7. Also expected, not yet shown: the metastore creating `s3a://` locations with the `HIVE_HADOOP_AWS_*` jar and SDK bundle on its classpath (task 1.4).
6. Trino 484 reads and writes the Delta tables created by Delta 4.4.1 through the metastore (task 2.3).
7. The Airflow 3.4.0 constraints for Python 3.13 resolve together with `pyspark-client` 4.2.1 and the Docker provider (task 3.1; `uv lock` only, no Docker needed).
8. Backlog, only if the `DeltaTable` API is ever adopted (Delta Connect was decided against in task 1.5): the `delta-spark` override resolves next to `pyspark-client` without installing the full `pyspark` distribution (`uv lock` only, no Docker needed).
9. A wollomatic allowlist that is enough for the `DockerOperator` (create, start and wait for containers, read their logs, remove them) and nothing more (task 3.2).
10. `tpchgen-cli` produces byte-identical Parquet files on every run (task 4.1).

### C. Open decisions and reviews

1. Delta Connect: **decided in task 1.5, not adopted; moved to the backlog.** Python uses SQL over Spark Connect (`MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM`, `VERSION AS OF`); only the Python `DeltaTable` API over Spark Connect would need it. Backlog information, candidate jars that are not in `versions.env` and not in the image:
    - `io.delta:delta-connect-server_4.2_2.13:4.4.1` and `io.delta:delta-connect-common_4.2_2.13:4.4.1` (their checksums are not recorded here: nothing outside `versions.env` declares a checksum; they would be resolved and pinned there if the backlog item is taken);
    - unshaded dependencies, versions only (checksums to be resolved if the backlog item is taken): `protobuf-java` 3.24.4, `grpc-protobuf` 1.62.2, `grpc-stub` 1.62.2, `javax.annotation-api` 1.3.2.
2. Unity Catalog 0.7.0 or 0.8.0, and the rest of the connector's runtime dependencies (`jackson-dataformat-xml` 2.21.7, `woodstox-core` 7.1.1, `stax2-api` 4.2.2, `antlr4` 4.13.1, `org.abego.treelayout.core` 1.0.3, `jackson-databind-nullable` 0.2.11) (task 5.3).
3. Image sizes, measured on the built images (sum of layer sizes, `docker history`): `flumendata.local/spark:<SPARK_VERSION>` about 2.36 GB, of which the AWS SDK bundle 686 MB, the Python layer 463 MB (445 MB on disk by `du`), the Spark distribution 514 MB and the Hive client jars 118 MB as a layer (147 jars, 113 MB by `du`); `flumendata.local/hive:<HIVE_VERSION>` about 1.12 GB, of which its AWS SDK bundle 558 MB. Backlog: trim the SDK bundle (686 MB and 558 MB) to the services S3A uses (S3, STS, credentials) instead of the all-services `bundle` jar, if the S3A tests (task 1.2) and the smoke tests (task 1.7) keep passing; it needs a custom, checksum-pinned artifact, so it is a deliberate departure from the Maven artifact and is not done by default.
4. The accepted risks in [Security notes and accepted risks](#security-notes-and-accepted-risks), reviewed again in the full security review (task 5.2).

## Sources

Per-entry sources are in the comments of `versions.env`. Key references:

- Spark: [Docker Official Image `spark`](https://hub.docker.com/_/spark), [`apache/spark-docker` Dockerfile](https://github.com/apache/spark-docker/blob/master/4.2.1/scala2.13-java21-ubuntu/Dockerfile), [`spark-parent_2.13:4.2.1` POM](https://repo1.maven.org/maven2/org/apache/spark/spark-parent_2.13/4.2.1/spark-parent_2.13-4.2.1.pom)
- Hadoop: [`hadoop-project:3.5.0` POM](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.5.0/hadoop-project-3.5.0.pom), [`hadoop-project:3.4.1` POM](https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-project/3.4.1/hadoop-project-3.4.1.pom)
- Delta: [release 4.4.1](https://github.com/delta-io/delta/releases/tag/v4.4.1); Unity Catalog: [release 0.7.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.7.0), [release 0.8.0](https://github.com/unitycatalog/unitycatalog/releases/tag/v0.8.0)
- Python: [PySpark 4.2.1](https://pypi.org/project/pyspark/4.2.1/), [Airflow 3.4.0](https://pypi.org/project/apache-airflow/3.4.0/), [`delta-spark` 4.4.1](https://pypi.org/project/delta-spark/4.4.1/), [python-build-standalone 20261210](https://github.com/astral-sh/python-build-standalone/releases/tag/20261210)
- Tooling: [Ubuntu snapshot service](https://documentation.ubuntu.com/server/how-to/software/snapshot-service/), [snapshot.debian.org](https://snapshot.debian.org/), [Trivy air-gap](https://trivy.dev/docs/latest/advanced/air-gap/), [Trivy incident advisory](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23), releases of [hadolint](https://github.com/hadolint/hadolint/releases/tag/v2.16.1), [ShellCheck](https://github.com/koalaman/shellcheck/releases/tag/v0.12.0), [Trivy](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0), [cosign](https://github.com/sigstore/cosign/releases/tag/v3.1.6), [Grype](https://github.com/anchore/grype/releases/tag/v0.122.1)
- Java: [OpenJDK advisory 2026-11-17](https://openjdk.org/groups/vulnerability/advisories/2026-11-17), [Docker Official Image `eclipse-temurin`](https://hub.docker.com/_/eclipse-temurin)
