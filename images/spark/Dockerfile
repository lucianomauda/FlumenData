# check=skip=InvalidDefaultArgInFrom
# FlumenData Spark image (plan task 1.5, ADR-003, ADR-011).
#
# Used by every Spark role (master, workers, Spark Connect server, history
# server, Declarative Pipelines runs); the role is chosen by the compose command.
#
# Everything is pinned and checked at build time; nothing is downloaded when a
# container runs. Build with `just build spark` (docker-bake.hcl turns
# versions.env into the build args below). Build context: the repository root.
#
#  - Base: SPARK_IMAGE, the official variant WITHOUT Python (no system Python).
#  - Python: CPython PYTHON_VERSION from python-build-standalone, the only
#    interpreter in the image (PYSPARK_PYTHON). Executor libraries (pandas,
#    pyarrow, numpy, the grpc stack) come from images/spark/uv.lock, with hashes.
#  - JARs: Delta, hadoop-aws, AWS SDK v2 bundle, analytics accelerator and the
#    PostgreSQL JDBC driver, each fetched with ADD --checksum.
#  - Hive Metastore client jars, copied from the pinned HIVE_IMAGE.
#  - verify-build.sh fails the build if hadoop-aws differs from the Hadoop
#    bundled with Spark, if the Python minor differs from PYTHON_VERSION, if the
#    locked pyspark-client differs from SPARK_VERSION, if a second Python exists,
#    or if the Hive client shim, the Delta artifact or the Scala suffix disagree
#    with the rest of the image, and (as the runtime user too) if anything outside
#    work-dir, /tmp and the like is writable, a setuid binary exists, or the
#    runtime user has a privileged group.
#  - Hardening: a dedicated runtime user that owns nothing but work-dir, no setuid
#    binaries, a security upgrade of the C library packages from the pinned
#    snapshot.

ARG SPARK_IMAGE
ARG UV_IMAGE
ARG HIVE_IMAGE
ARG TARGETARCH

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------
# Hive Metastore client jars. Spark's built-in Hive client is too old for the
# metastore we run: the server dropped the legacy Thrift calls it uses (e.g.
# get_table, "Invalid method name"). Spark ships a shim for the newer client
# (SPARK_HIVE_METASTORE_SHIM), so the client is the Hive jars of the pinned
# HIVE_IMAGE, selected with spark.sql.hive.metastore.jars=path (no Maven, no
# runtime download). Only what the client side needs is kept: the server-only,
# CLI and authentication jars are left out; logging comes from Spark, the protobuf
# and gson jars are not used by the client, but guava is needed (Spark shades its own).
# ---------------------------------------------------------------------------
FROM ${HIVE_IMAGE} AS hive-client
ARG SOURCE_DATE_EPOCH
USER root
# The jars are selected by name prefix (a case statement: no pipe that could hide a
# failure). /out gets the epoch as its mtime, so a cached older record of this stage
# cannot leak a pre-epoch directory time into the image.
RUN set -eux; \
    mkdir /out; cd /opt/hive/lib; \
    for f in *.jar; do \
      case "$f" in \
        graal-sdk*|js-*|truffle-api*|regex-*|icu4j*|atlas-*|derby*|hive-iceberg-handler*|hive-standalone-metastore-rest-catalog*|opentelemetry-*|okhttp*|okio*|spring-*|kotlin-*|grpc-netty-shaded*|native-osx*|brotli4j*|service-*|log4j-*|protobuf-java-*|gson-*|jetty-*|pac4j-*|jline-*|sqlline-*|groovy-all-*|tez-api-*|hive-llap-*|zookeeper*|curator-*|orc-tools-*|json-smart*|accessors-smart*|oauth2-oidc-sdk*|jjwt-*|content-type*|lang-tag*) ;; \
        *) cp -p "$f" /out/ ;; \
      esac; \
    done; \
    touch -d "@${SOURCE_DATE_EPOCH}" /out

# ---------------------------------------------------------------------------
# CPython per architecture (checksum per architecture, one stage each).
# ---------------------------------------------------------------------------
FROM scratch AS python-amd64
ARG PYTHON_VERSION
ARG PYTHON_STANDALONE_RELEASE
ARG PYTHON_STANDALONE_SHA256_X86_64
ADD --checksum=sha256:${PYTHON_STANDALONE_SHA256_X86_64} \
    https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_STANDALONE_RELEASE}/cpython-${PYTHON_VERSION}%2B${PYTHON_STANDALONE_RELEASE}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz \
    /python.tar.gz

FROM scratch AS python-arm64
ARG PYTHON_VERSION
ARG PYTHON_STANDALONE_RELEASE
ARG PYTHON_STANDALONE_SHA256_AARCH64
ADD --checksum=sha256:${PYTHON_STANDALONE_SHA256_AARCH64} \
    https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_STANDALONE_RELEASE}/cpython-${PYTHON_VERSION}%2B${PYTHON_STANDALONE_RELEASE}-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz \
    /python.tar.gz

FROM python-${TARGETARCH} AS python-dist

# ---------------------------------------------------------------------------
# JARs, each fetched with ADD --checksum. A stage of its own, from scratch, that declares no
# SOURCE_DATE_EPOCH and has no RUN: the build cache keys it on file names and checksums alone,
# so a new epoch (any change to versions.env or docker-bake.hcl moves it) does not download the
# jars again (Maven Central answers HTTP 429 to CI runners that share addresses). The final
# stage installs them from a bind mount of this stage.
# scripts/ci/check-dockerfile-epoch.sh rejects an ADD --checksum that comes after a RUN in its
# stage. MAVEN_REPO can be any mirror of Maven Central: the checksums decide what is accepted,
# and the image comes out the same (CI uses one first: scripts/ci/build-cached.sh).
# ---------------------------------------------------------------------------
FROM scratch AS spark-jars
ARG MAVEN_REPO=https://repo1.maven.org/maven2
ARG DELTA_VERSION
ARG DELTA_SPARK_ARTIFACT
ARG DELTA_SPARK_SHA256
ARG DELTA_STORAGE_SHA256
ARG DELTA_KERNEL_API_SHA256
ARG DELTA_KERNEL_DEFAULTS_SHA256
ARG DELTA_KERNEL_UNITYCATALOG_SHA256
ARG DELTA_UNITYCATALOG_VERSION
ARG DELTA_UNITYCATALOG_CLIENT_SHA256
ARG DELTA_UNITYCATALOG_HADOOP_SHA256
ARG JACKSON_DATATYPE_JDK8_VERSION
ARG JACKSON_DATATYPE_JDK8_SHA256
ARG UNITYCATALOG_VERSION
ARG UNITYCATALOG_SPARK_ARTIFACT
ARG UNITYCATALOG_SPARK_SHA256
ARG HADOOP_AWS_VERSION
ARG HADOOP_AWS_SHA256
ARG AWS_SDK_BUNDLE_VERSION
ARG AWS_SDK_BUNDLE_SHA256
ARG ANALYTICS_ACCELERATOR_S3_VERSION
ARG ANALYTICS_ACCELERATOR_S3_SHA256
ARG POSTGRES_JDBC_VERSION
ARG POSTGRES_JDBC_SHA256

# Delta Lake and the runtime dependencies of delta-spark that Spark does not ship.
ADD --chmod=0644 --checksum=sha256:${DELTA_SPARK_SHA256} \
    ${MAVEN_REPO}/io/delta/${DELTA_SPARK_ARTIFACT}/${DELTA_VERSION}/${DELTA_SPARK_ARTIFACT}-${DELTA_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_STORAGE_SHA256} \
    ${MAVEN_REPO}/io/delta/delta-storage/${DELTA_VERSION}/delta-storage-${DELTA_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_KERNEL_API_SHA256} \
    ${MAVEN_REPO}/io/delta/delta-kernel-api/${DELTA_VERSION}/delta-kernel-api-${DELTA_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_KERNEL_DEFAULTS_SHA256} \
    ${MAVEN_REPO}/io/delta/delta-kernel-defaults/${DELTA_VERSION}/delta-kernel-defaults-${DELTA_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_KERNEL_UNITYCATALOG_SHA256} \
    ${MAVEN_REPO}/io/delta/delta-kernel-unitycatalog/${DELTA_VERSION}/delta-kernel-unitycatalog-${DELTA_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_UNITYCATALOG_CLIENT_SHA256} \
    ${MAVEN_REPO}/io/unitycatalog/unitycatalog-client/${DELTA_UNITYCATALOG_VERSION}/unitycatalog-client-${DELTA_UNITYCATALOG_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${DELTA_UNITYCATALOG_HADOOP_SHA256} \
    ${MAVEN_REPO}/io/unitycatalog/unitycatalog-hadoop/${DELTA_UNITYCATALOG_VERSION}/unitycatalog-hadoop-${DELTA_UNITYCATALOG_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${JACKSON_DATATYPE_JDK8_SHA256} \
    ${MAVEN_REPO}/com/fasterxml/jackson/datatype/jackson-datatype-jdk8/${JACKSON_DATATYPE_JDK8_VERSION}/jackson-datatype-jdk8-${JACKSON_DATATYPE_JDK8_VERSION}.jar /jars/

# Unity Catalog connector (the `uc` profile, task 5.3): io.unitycatalog.spark.UCSingleCatalog. It is on the classpath but
# inert: no catalog is configured with it, a session declares one when it wants one (see tests/test_16_unity_catalog.py).
# It needs no jar beyond what is above and what Spark ships: its client and hadoop jars are the two UC jars of Delta
# (same version, same sha256, checked by verify-build.sh), and the declared Maven dependencies that Spark does not ship
# (jackson-dataformat-xml, the ANTLR tool, ...) are not referenced by its classes (docs/reference/compatibility.md).
ADD --chmod=0644 --checksum=sha256:${UNITYCATALOG_SPARK_SHA256} \
    ${MAVEN_REPO}/io/unitycatalog/${UNITYCATALOG_SPARK_ARTIFACT}/${UNITYCATALOG_VERSION}/${UNITYCATALOG_SPARK_ARTIFACT}-${UNITYCATALOG_VERSION}.jar /jars/

# S3A: hadoop-aws must equal the bundled Hadoop (verified by verify-build.sh), plus its
# compile-scope dependencies.
ADD --chmod=0644 --checksum=sha256:${HADOOP_AWS_SHA256} \
    ${MAVEN_REPO}/org/apache/hadoop/hadoop-aws/${HADOOP_AWS_VERSION}/hadoop-aws-${HADOOP_AWS_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${AWS_SDK_BUNDLE_SHA256} \
    ${MAVEN_REPO}/software/amazon/awssdk/bundle/${AWS_SDK_BUNDLE_VERSION}/bundle-${AWS_SDK_BUNDLE_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${ANALYTICS_ACCELERATOR_S3_SHA256} \
    ${MAVEN_REPO}/software/amazon/s3/analyticsaccelerator/analyticsaccelerator-s3/${ANALYTICS_ACCELERATOR_S3_VERSION}/analyticsaccelerator-s3-${ANALYTICS_ACCELERATOR_S3_VERSION}.jar /jars/

# PostgreSQL JDBC (jobs reading or writing PostgreSQL over JDBC).
ADD --chmod=0644 --checksum=sha256:${POSTGRES_JDBC_SHA256} \
    ${MAVEN_REPO}/org/postgresql/postgresql/${POSTGRES_JDBC_VERSION}/postgresql-${POSTGRES_JDBC_VERSION}.jar /jars/

# ---------------------------------------------------------------------------
# Python environment: interpreter + locked libraries. uv exists only in this
# stage; the final image gets just /opt/python.
# ---------------------------------------------------------------------------
FROM ${SPARK_IMAGE} AS python-env
ARG SOURCE_DATE_EPOCH
USER root
COPY --from=python-dist /python.tar.gz /tmp/python.tar.gz
COPY --from=uv /uv /usr/local/bin/uv
COPY images/spark/pyproject.toml images/spark/uv.lock /tmp/lock/
ENV UV_CACHE_DIR=/tmp/uv-cache UV_PYTHON_DOWNLOADS=never UV_NO_MANAGED_PYTHON=1
# Bytecode is compiled once, after the install, in ONE process (`compileall -j 1`,
# hash-based .pyc files: no build time in them, SOURCE_DATE_EPOCH set). uv's own
# --compile-bytecode compiles in parallel workers, which made the image digest vary
# between builds. pip, the IDE, Tk and the self-tests are not needed to run PySpark
# and only add attack surface and size.
RUN set -eux; \
    tar -xzf /tmp/python.tar.gz -C /opt; \
    # pyspark-client is locked for resolution and the version check only; the
    # image ships PySpark in /opt/spark/python, so it is not installed.
    cd /tmp/lock; \
    uv export --python /opt/python/bin/python --locked --no-emit-project --no-emit-package pyspark-client \
        --no-header --format requirements-txt -o /tmp/requirements.txt; \
    uv pip install --python /opt/python/bin/python --break-system-packages \
        --require-hashes --only-binary :all: --no-deps \
        -r /tmp/requirements.txt; \
    cd /opt/python; \
    rm -rf bin/pip* lib/python3.*/site-packages/pip lib/python3.*/site-packages/pip-* \
           lib/python3.*/ensurepip lib/python3.*/idlelib lib/python3.*/tkinter lib/python3.*/turtledemo \
           lib/python3.*/turtle.py lib/python3.*/__pycache__/turtle.* lib/python3.*/lib-dynload/_tkinter* \
           bin/idle3* lib/libtcl* lib/libtk* lib/tcl* lib/tk* lib/itcl* lib/thread* ; \
    # Interpreter runs by uv wrote stdlib .pyc files (non-reproducible); drop every
    # __pycache__ outside site-packages, then compile site-packages only.
    find /opt/python -type d -name __pycache__ -not -path '*/site-packages/*' -prune -exec rm -rf {} +; \
    PYTHONHASHSEED=0 SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH}" /opt/python/bin/python -B -m compileall -q -j 1 \
        --invalidation-mode checked-hash /opt/python/lib/python3.*/site-packages; \
    chmod -R go-w /opt/python

# ---------------------------------------------------------------------------
# Final image.
# ---------------------------------------------------------------------------
FROM ${SPARK_IMAGE}

ARG SOURCE_DATE_EPOCH
ARG UBUNTU_SNAPSHOT
ARG SPARK_VERSION
ARG SCALA_BINARY_VERSION
ARG PYTHON_VERSION
ARG HADOOP_VERSION
ARG HIVE_VERSION
ARG SPARK_HIVE_METASTORE_SHIM
ARG DELTA_VERSION
ARG DELTA_SPARK_ARTIFACT
ARG DELTA_UNITYCATALOG_VERSION
ARG DELTA_UNITYCATALOG_CLIENT_SHA256
ARG DELTA_UNITYCATALOG_HADOOP_SHA256
ARG UNITYCATALOG_VERSION
ARG UNITYCATALOG_SPARK_ARTIFACT
ARG UNITYCATALOG_CLIENT_SHA256
ARG UNITYCATALOG_HADOOP_SHA256
ARG HADOOP_AWS_VERSION
ARG RUNTIME_UID=10002

USER root

# (images/bench repeats this step on the same base: change both together.)
# Security upgrade of named packages only (the C library and libsqlite3-0), from the pinned
# Ubuntu snapshot (docs/reference/compatibility.md, "Reproducible apt"): the base image's
# glibc and SQLite (USN-9511-1) predate a published fix. The sources are replaced by the
# snapshot, so nothing resolves from the live archive. --only-upgrade skips silently a
# package that it leaves below the snapshot's version, so each one is then checked against
# the version apt names as its candidate. Apt logs and caches are removed.
# `apt-get update` exits 0 when the archive cannot be reached (it only warns), and the
# `--only-upgrade` below then reports "already the newest version" and exits 0 too: an image
# without its security upgrade. APT::Update::Error-Mode=any makes any failed index download
# (no network, HTTP 429 or 5xx) fail the step, so the build stops instead.
RUN set -eux; \
    # The suite below is hard-coded: fail if the base image moves to another one.
    . /etc/os-release; \
    test "${VERSION_CODENAME}" = jammy; \
    printf '%s\n' \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-updates main universe" \
      "deb https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/ jammy-security main universe" \
      > /etc/apt/sources.list; \
    apt-get -o APT::Update::Error-Mode=any update; \
    pkgs="libc6 libc-bin locales libsqlite3-0"; \
    apt-get install -y --no-install-recommends --only-upgrade $pkgs; \
    for p in $pkgs; do \
      have="$(dpkg-query -W -f='${Version}' "$p")"; \
      apt-cache policy "$p" > /tmp/policy.txt; \
      want="$(sed -n 's/^  Candidate: //p' /tmp/policy.txt)"; \
      [ -n "$want" ] && [ "$have" = "$want" ] || { echo "$p is at $have, apt names $want as its candidate" >&2; exit 1; }; \
    done; \
    rm -f /tmp/policy.txt; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# Delta, S3A (hadoop-aws, AWS SDK v2 bundle, analytics accelerator) and PostgreSQL JDBC jars,
# from the spark-jars stage (checksum-verified there, see above). hadoop-aws must equal the
# bundled Hadoop (verified below). `install` and not COPY: a download has the Last-Modified time
# that its server sent, which differs between Maven Central and a mirror, and COPY would keep it
# when it is older than the epoch. `install` writes new files, so the exporter sets the epoch.
RUN --mount=type=bind,from=spark-jars,source=/jars,target=/tmp/jars \
    install -o 0 -g 0 -m 0644 /tmp/jars/*.jar /opt/spark/jars/

# The only Python (and its locked libraries), the Hive Metastore client jars, and
# the static configuration; credentials only come from environment variables.
COPY --from=python-env --chown=0:0 /opt/python /opt/python
COPY --from=hive-client --chown=0:0 /out /opt/hive-metastore-client
# The configuration and the two scripts (spark-entrypoint, spark-healthcheck) are
# installed by the RUN below from bind mounts, not by COPY: COPY keeps the host's
# mtimes and modes (a dev tree and a fresh clone would build different images, and
# a umask 002 checkout would make the conf group-writable and fail verify-build),
# while `install` sets owner and mode explicitly and the exporter clamps the new
# files to SOURCE_DATE_EPOCH.

# HADOOP_USER_NAME fixes the identity that Hadoop's simple authentication reports:
# the owner of metastore databases and tables, the "User" shown by the Spark and
# History UIs, the owner of S3A objects. Without it that identity would be the OS
# user, and would change with any refactor of the runtime user. The compose services
# (task 1.6) must not override it; verify-build.sh asserts the value.
ENV HADOOP_USER_NAME=spark

# Runtime user, hardening and build-time checks (see the header). Bind mounts keep
# the script and the lock out of the image layers.
#  - The runtime user is dedicated: its own uid and group, no supplementary groups,
#    no login shell. It owns nothing but work-dir (its HOME): the Spark
#    distribution stays owned by the base image's "spark" user (read-only for
#    everybody else), so the process that runs Spark cannot modify Spark.
#  - Derby (Spark's embedded metastore database) is never used: the catalog is a
#    remote metastore. The Spark Connect REPL client jars (jars/connect-repl) are
#    not on the server classpath and only serve spark-connect-shell.
#  - No setuid/setgid binaries remain.
#  - verify-build.sh then asserts all of it, as the runtime user too.
#  - The static configuration (conf/spark/*) goes to /opt/spark/conf and, as a
#    fallback for runs that do not mount a /tmp tmpfs, to /tmp/spark-conf, the
#    SPARK_CONF_DIR the image sets (spark-entrypoint builds the real one there, with
#    the RPC secret, when SPARK_AUTH_SECRET is given). Scripts: spark-entrypoint
#    (the image ENTRYPOINT) and spark-healthcheck.
RUN --mount=type=bind,source=images/spark/verify-build.sh,target=/tmp/verify-build.sh \
    --mount=type=bind,source=images/spark/uv.lock,target=/tmp/uv.lock \
    --mount=type=bind,source=conf/spark,target=/tmp/src/conf \
    --mount=type=bind,source=images/spark/entrypoint.sh,target=/tmp/src/entrypoint.sh \
    --mount=type=bind,source=images/spark/healthcheck.sh,target=/tmp/src/healthcheck.sh \
    set -eux; \
    install -d -o 0 -g 0 -m 0755 /opt/spark/conf /tmp/spark-conf; \
    for f in /tmp/src/conf/*; do \
      install -o 0 -g 0 -m 0644 "$f" /opt/spark/conf/; \
      install -o 0 -g 0 -m 0644 "$f" /tmp/spark-conf/; \
    done; \
    install -o 0 -g 0 -m 0755 /tmp/src/entrypoint.sh /usr/local/bin/spark-entrypoint; \
    install -o 0 -g 0 -m 0755 /tmp/src/healthcheck.sh /usr/local/bin/spark-healthcheck; \
    touch -d "@${SOURCE_DATE_EPOCH}" /opt/spark/conf /tmp/spark-conf /opt/spark/conf/* /tmp/spark-conf/* \
        /usr/local/bin/spark-entrypoint /usr/local/bin/spark-healthcheck; \
    # (images/bench repeats the two removals below: change both together.) \
    rm -f /opt/spark/jars/derby*.jar; \
    rm -rf /opt/spark/jars/connect-repl; \
    groupadd --gid "${RUNTIME_UID}" sparkrt; \
    useradd --uid "${RUNTIME_UID}" --gid sparkrt --no-create-home --home-dir /opt/spark/work-dir \
            --shell /usr/sbin/nologin sparkrt; \
    chage -d "$((SOURCE_DATE_EPOCH / 86400))" sparkrt; \
    rm -f /etc/passwd- /etc/group- /etc/shadow- /etc/gshadow-; \
    mkdir -p /opt/spark/work-dir/logs /opt/spark/work-dir/worker /opt/spark/work-dir/pid /opt/spark/work-dir/local; \
    chown -R sparkrt:sparkrt /opt/spark/work-dir; \
    chmod 0750 /opt/spark/work-dir /opt/spark/work-dir/logs /opt/spark/work-dir/worker \
               /opt/spark/work-dir/pid /opt/spark/work-dir/local; \
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +; \
    SPARK_VERSION=${SPARK_VERSION} SCALA_BINARY_VERSION=${SCALA_BINARY_VERSION} \
    PYTHON_VERSION=${PYTHON_VERSION} HIVE_VERSION=${HIVE_VERSION} \
    SPARK_HIVE_METASTORE_SHIM=${SPARK_HIVE_METASTORE_SHIM} \
    HADOOP_VERSION=${HADOOP_VERSION} HADOOP_AWS_VERSION=${HADOOP_AWS_VERSION} \
    DELTA_VERSION=${DELTA_VERSION} DELTA_SPARK_ARTIFACT=${DELTA_SPARK_ARTIFACT} \
    DELTA_UNITYCATALOG_VERSION=${DELTA_UNITYCATALOG_VERSION} \
    DELTA_UNITYCATALOG_CLIENT_SHA256=${DELTA_UNITYCATALOG_CLIENT_SHA256} \
    DELTA_UNITYCATALOG_HADOOP_SHA256=${DELTA_UNITYCATALOG_HADOOP_SHA256} \
    UNITYCATALOG_VERSION=${UNITYCATALOG_VERSION} UNITYCATALOG_SPARK_ARTIFACT=${UNITYCATALOG_SPARK_ARTIFACT} \
    UNITYCATALOG_CLIENT_SHA256=${UNITYCATALOG_CLIENT_SHA256} UNITYCATALOG_HADOOP_SHA256=${UNITYCATALOG_HADOOP_SHA256} \
    RUNTIME_UID=${RUNTIME_UID} \
    UV_LOCK=/tmp/uv.lock \
    PYTHONDONTWRITEBYTECODE=1 \
    sh /tmp/verify-build.sh

ENV PATH=/opt/python/bin:${PATH} \
    HOME=/opt/spark/work-dir \
    PYSPARK_PYTHON=/opt/python/bin/python \
    PYSPARK_DRIVER_PYTHON=/opt/python/bin/python \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPARK_LOG_DIR=/opt/spark/work-dir/logs \
    SPARK_WORKER_DIR=/opt/spark/work-dir/worker \
    SPARK_PID_DIR=/opt/spark/work-dir/pid \
    SPARK_CONF_DIR=/tmp/spark-conf

# spark-entrypoint (see images/spark/entrypoint.sh) builds SPARK_CONF_DIR from the
# configuration plus the RPC secret, then runs the base image's own entrypoint.
ENTRYPOINT ["spark-entrypoint"]

# Never start a Spark service as root (0) or as "spark" (185): the base entrypoint
# switches a root start to 185, the owner of /opt/spark, and a process running as
# its owner could rewrite the distribution. The compose services (task 1.6) run
# this image with its own user and, with a read-only root filesystem, give it a
# writable volume on /opt/spark/work-dir and a tmpfs on /tmp. Everything Spark
# writes (logs, worker directory, pid files, spark.local.dir) lives in work-dir.
# The base ENTRYPOINT (/opt/entrypoint.sh) and WORKDIR are inherited.
USER ${RUNTIME_UID}:${RUNTIME_UID}
