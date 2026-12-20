# check=skip=InvalidDefaultArgInFrom
# FlumenData engine-lab image (plan task 4.1, ADR-009).
#
# Used by the TPC-H data generator (`bench-datagen`, run by `just bench-data`) and, in task 4.3,
# by the benchmark runner. It holds every engine the lab compares, so the image is built and
# scanned once and later tasks only add code.
#
# Everything is pinned and checked at build time; nothing is downloaded when a container runs.
# Build with `just build bench` (docker-bake.hcl turns versions.env into the build args below).
# Build context: the repository root.
#
#  - Base: SPARK_IMAGE, the official Spark variant WITHOUT Python (Java and Spark SPARK_VERSION with its
#    own PySpark in /opt/spark/python: Spark local mode and the Spark Connect client). It is NOT
#    the locally built FlumenData Spark image: bake builds the images of the default group in
#    parallel and refuses named contexts, so a build that starts from another local image could
#    run before it exists, or from a stale one, and its inputs would not be the inputs of the
#    plan. What the lab needs on top of the base (the three S3A jars) comes from the same pins
#    as the Spark image.
#  - Python: CPython PYTHON_VERSION from python-build-standalone, the only interpreter in the
#    image. The engines (Polars, pandas, DuckDB, DataFusion, Daft, Sail, the Trino client,
#    PyArrow, psutil, tpchgen-cli) come from images/bench/uv.lock, with hashes, wheels only.
#  - JARs: hadoop-aws, the AWS SDK v2 bundle and the analytics accelerator, each fetched with
#    ADD --checksum, so that Spark local mode reads s3a:// like the cluster does.
#  - DuckDB extensions: httpfs (S3) and tpch (the official answers, used at test time only) are
#    fetched with ADD --checksum from extensions.duckdb.org, laid out as a local extension
#    repository and installed into /opt/duckdb/extensions at build time; the build then LOADs
#    both with autoinstall and autoload off, which proves their signature. Nothing is
#    downloaded when DuckDB runs.
#  - verify-build.sh fails the build if hadoop-aws differs from the Hadoop bundled with Spark,
#    if the Python minor differs from PYTHON_VERSION, if PySpark or the locked pyspark-client
#    differs from SPARK_VERSION, if the locked or installed DuckDB differs from DUCKDB_VERSION,
#    if an engine does not import, if a second Python exists, or (as the runtime user too) if
#    anything outside the work directories is writable, a setuid binary exists, or the runtime
#    user has a privileged group.
#  - Hardening: a dedicated runtime user that owns nothing but its home and /data, no setuid
#    binaries, a security upgrade of the C library packages from the pinned snapshot.

ARG SPARK_IMAGE
ARG UV_IMAGE
ARG TARGETARCH

FROM ${UV_IMAGE} AS uv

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
# DuckDB extensions per architecture, laid out as a local extension repository
# (<repo>/v<DUCKDB_VERSION>/<platform>/<name>.duckdb_extension.gz). The platform names are
# DuckDB's: linux_amd64 and linux_arm64. Same rule as the JARs below: a stage of its own,
# from scratch, with no RUN, so a new epoch does not download the files again.
# ---------------------------------------------------------------------------
FROM scratch AS duckdb-ext-amd64
ARG DUCKDB_VERSION
ARG DUCKDB_HTTPFS_SHA256_X86_64
ARG DUCKDB_TPCH_SHA256_X86_64
ADD --chmod=0644 --checksum=sha256:${DUCKDB_HTTPFS_SHA256_X86_64} \
    https://extensions.duckdb.org/v${DUCKDB_VERSION}/linux_amd64/httpfs.duckdb_extension.gz \
    /repo/v${DUCKDB_VERSION}/linux_amd64/
ADD --chmod=0644 --checksum=sha256:${DUCKDB_TPCH_SHA256_X86_64} \
    https://extensions.duckdb.org/v${DUCKDB_VERSION}/linux_amd64/tpch.duckdb_extension.gz \
    /repo/v${DUCKDB_VERSION}/linux_amd64/

FROM scratch AS duckdb-ext-arm64
ARG DUCKDB_VERSION
ARG DUCKDB_HTTPFS_SHA256_AARCH64
ARG DUCKDB_TPCH_SHA256_AARCH64
ADD --chmod=0644 --checksum=sha256:${DUCKDB_HTTPFS_SHA256_AARCH64} \
    https://extensions.duckdb.org/v${DUCKDB_VERSION}/linux_arm64/httpfs.duckdb_extension.gz \
    /repo/v${DUCKDB_VERSION}/linux_arm64/
ADD --chmod=0644 --checksum=sha256:${DUCKDB_TPCH_SHA256_AARCH64} \
    https://extensions.duckdb.org/v${DUCKDB_VERSION}/linux_arm64/tpch.duckdb_extension.gz \
    /repo/v${DUCKDB_VERSION}/linux_arm64/

FROM duckdb-ext-${TARGETARCH} AS duckdb-ext

# ---------------------------------------------------------------------------
# S3A jars, each fetched with ADD --checksum (the same pins as images/spark). A stage of its own,
# from scratch, with no RUN: see images/spark/Dockerfile for why. MAVEN_REPO can be any mirror of
# Maven Central (CI uses one: scripts/ci/build-cached.sh); the checksums decide what is accepted.
# ---------------------------------------------------------------------------
FROM scratch AS spark-jars
ARG MAVEN_REPO=https://repo1.maven.org/maven2
ARG HADOOP_AWS_VERSION
ARG HADOOP_AWS_SHA256
ARG AWS_SDK_BUNDLE_VERSION
ARG AWS_SDK_BUNDLE_SHA256
ARG ANALYTICS_ACCELERATOR_S3_VERSION
ARG ANALYTICS_ACCELERATOR_S3_SHA256
ADD --chmod=0644 --checksum=sha256:${HADOOP_AWS_SHA256} \
    ${MAVEN_REPO}/org/apache/hadoop/hadoop-aws/${HADOOP_AWS_VERSION}/hadoop-aws-${HADOOP_AWS_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${AWS_SDK_BUNDLE_SHA256} \
    ${MAVEN_REPO}/software/amazon/awssdk/bundle/${AWS_SDK_BUNDLE_VERSION}/bundle-${AWS_SDK_BUNDLE_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${ANALYTICS_ACCELERATOR_S3_SHA256} \
    ${MAVEN_REPO}/software/amazon/s3/analyticsaccelerator/analyticsaccelerator-s3/${ANALYTICS_ACCELERATOR_S3_VERSION}/analyticsaccelerator-s3-${ANALYTICS_ACCELERATOR_S3_VERSION}.jar /jars/

# ---------------------------------------------------------------------------
# Python environment: interpreter + locked libraries. uv exists only in this stage; the final
# image gets just /opt/python.
# ---------------------------------------------------------------------------
FROM ${SPARK_IMAGE} AS python-env
ARG SOURCE_DATE_EPOCH
USER root
COPY --from=python-dist /python.tar.gz /tmp/python.tar.gz
COPY --from=uv /uv /usr/local/bin/uv
COPY images/bench/pyproject.toml images/bench/uv.lock /tmp/lock/
ENV UV_CACHE_DIR=/tmp/uv-cache UV_PYTHON_DOWNLOADS=never UV_NO_MANAGED_PYTHON=1
# Same recipe as images/spark: bytecode is compiled once, after the install, in ONE process with
# hash-based .pyc files (uv's own --compile-bytecode compiles in parallel workers and the image
# digest then varies). pip, the IDE and Tk are not needed and only add attack surface and size.
# PySpark: the .pth file puts the PySpark of the Spark base image (/opt/spark/python and its py4j
# archive, exactly one) on the path of the interpreter, so that `import pyspark` works for both
# Spark local mode and the Spark Connect client; pyspark-client is locked only (see pyproject.toml).
RUN set -eux; \
    tar -xzf /tmp/python.tar.gz -C /opt; \
    cd /tmp/lock; \
    uv export --python /opt/python/bin/python --locked --no-emit-project --no-emit-package pyspark-client \
        --no-header --format requirements-txt -o /tmp/requirements.txt; \
    uv pip install --python /opt/python/bin/python --break-system-packages \
        --require-hashes --only-binary :all: --no-deps \
        -r /tmp/requirements.txt; \
    set -- /opt/spark/python/lib/py4j-*-src.zip; \
    [ "$#" -eq 1 ] && [ -f "$1" ] || { echo "expected exactly one py4j archive in /opt/spark/python/lib, found: $*" >&2; exit 1; }; \
    set -- "$1" /opt/python/lib/python3.*/site-packages; \
    printf '%s\n' /opt/spark/python "$1" > "$2/flumendata-pyspark.pth"; \
    cd /opt/python; \
    rm -rf bin/pip* lib/python3.*/site-packages/pip lib/python3.*/site-packages/pip-* \
           lib/python3.*/ensurepip lib/python3.*/idlelib lib/python3.*/tkinter lib/python3.*/turtledemo \
           lib/python3.*/turtle.py lib/python3.*/__pycache__/turtle.* lib/python3.*/lib-dynload/_tkinter* \
           bin/idle3* lib/libtcl* lib/libtk* lib/tcl* lib/tk* lib/itcl* lib/thread* ; \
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
ARG PYTHON_VERSION
ARG HADOOP_VERSION
ARG HADOOP_AWS_VERSION
ARG AWS_SDK_BUNDLE_VERSION
ARG ANALYTICS_ACCELERATOR_S3_VERSION
ARG DUCKDB_VERSION
ARG RUNTIME_UID=10004

USER root

# Security upgrade of the C library packages and libsqlite3-0 only, from the pinned Ubuntu snapshot (the same step
# as images/spark, which has the same step: keep the two in step; see there for APT::Update::Error-Mode=any and why the suite is hard-coded).
RUN set -eux; \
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

# The S3A jars, from the spark-jars stage (checksum-verified there). hadoop-aws must equal the
# bundled Hadoop (verified below). `install` and not COPY, for the same reason as in images/spark.
RUN --mount=type=bind,from=spark-jars,source=/jars,target=/tmp/jars \
    install -o 0 -g 0 -m 0644 /tmp/jars/*.jar /opt/spark/jars/

# The only Python (and its locked libraries).
COPY --from=python-env --chown=0:0 /opt/python /opt/python

# The data generator (`bench-datagen`), installed by `install` from a bind mount (COPY would keep
# the host's mode and mtime). Runtime user, DuckDB extensions, hardening and the build-time
# checks, in one step:
#  - DuckDB: the extension repository is bind-mounted, `INSTALL ... FROM` puts the decompressed
#    extensions into /opt/duckdb/extensions (with autoinstall and autoload off, so nothing is
#    fetched), and verify-build.sh LOADs them again from there. DuckDB verifies the signature of
#    every extension it loads (allow_unsigned_extensions is off and cannot be changed after
#    start), so a file that is not the official build fails the build here.
#  - The runtime user is dedicated: its own uid and group, no supplementary groups, no login
#    shell. It owns nothing but its home /opt/bench, /data (the mount point of the volume
#    that holds the generated files), /scratch (spill files of a benchmark round) and /results (the
#    result files of a round); the two last ones are the mount points of the runner's volumes. The Spark distribution stays owned by the base image's
#    "spark" user, read-only for everybody else.
#  - No setuid/setgid binaries remain; verify-build.sh asserts all of it, as the runtime user too.
RUN --mount=type=bind,source=images/bench/verify-build.sh,target=/tmp/verify-build.sh \
    --mount=type=bind,source=images/bench/uv.lock,target=/tmp/uv.lock \
    --mount=type=bind,source=images/bench/datagen.py,target=/tmp/datagen.py \
    --mount=type=bind,source=images/bench/install-duckdb-extensions.py,target=/tmp/install-duckdb-extensions.py \
    --mount=type=bind,from=duckdb-ext,source=/repo,target=/tmp/duckdb-repo \
    set -eux; \
    install -o 0 -g 0 -m 0755 /tmp/datagen.py /usr/local/bin/bench-datagen; \
    touch -d "@${SOURCE_DATE_EPOCH}" /usr/local/bin/bench-datagen; \
    install -d -o 0 -g 0 -m 0755 /opt/duckdb /opt/duckdb/extensions; \
    PYTHONDONTWRITEBYTECODE=1 /opt/python/bin/python -B -I /tmp/install-duckdb-extensions.py \
        /tmp/duckdb-repo /opt/duckdb/extensions httpfs tpch; \
    chmod -R go-w /opt/duckdb; \
    find /opt/duckdb -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +; \
    groupadd --gid "${RUNTIME_UID}" benchrt; \
    useradd --uid "${RUNTIME_UID}" --gid benchrt --no-create-home --home-dir /opt/bench \
            --shell /usr/sbin/nologin benchrt; \
    chage -d "$((SOURCE_DATE_EPOCH / 86400))" benchrt; \
    rm -f /etc/passwd- /etc/group- /etc/shadow- /etc/gshadow-; \
    mkdir -p /opt/bench /data /scratch /results; \
    chown benchrt:benchrt /opt/bench /data /scratch /results; \
    chmod 0750 /opt/bench /data /scratch; \
    # /results is readable by everybody: the loader task of Airflow (uid 50000) reads the result files. Only the runtime user writes. \
    chmod 0755 /results; \
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +; \
    # The base image ships a JVM performance-data directory of its own build in /tmp. \
    rm -rf /tmp/hsperfdata_root; \
    # As in images/spark (which repeats it: keep the two in step): Derby (never used) and the Connect REPL client jars are removed. \
    rm -f /opt/spark/jars/derby*.jar; \
    rm -rf /opt/spark/jars/connect-repl; \
    SPARK_VERSION=${SPARK_VERSION} PYTHON_VERSION=${PYTHON_VERSION} \
    HADOOP_VERSION=${HADOOP_VERSION} HADOOP_AWS_VERSION=${HADOOP_AWS_VERSION} \
    AWS_SDK_BUNDLE_VERSION=${AWS_SDK_BUNDLE_VERSION} ANALYTICS_ACCELERATOR_S3_VERSION=${ANALYTICS_ACCELERATOR_S3_VERSION} \
    DUCKDB_VERSION=${DUCKDB_VERSION} RUNTIME_UID=${RUNTIME_UID} \
    UV_LOCK=/tmp/uv.lock \
    PYTHONDONTWRITEBYTECODE=1 \
    sh /tmp/verify-build.sh

# FD_DUCKDB_EXTENSION_DIR is a FlumenData name: DuckDB does not read it. The harness passes it as
# `extension_directory` with autoinstall_known_extensions and autoload_known_extensions off, so that a
# connection never downloads an extension at runtime (rule 2; condition C6 of the runner).
ENV PATH=/opt/python/bin:${PATH} \
    HOME=/opt/bench \
    PYSPARK_PYTHON=/opt/python/bin/python \
    PYSPARK_DRIVER_PYTHON=/opt/python/bin/python \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FD_DUCKDB_EXTENSION_DIR=/opt/duckdb/extensions \
    DO_NOT_TRACK=true \
    SCARF_NO_ANALYTICS=true \
    DAFT_ANALYTICS_ENABLED=0

# No entrypoint of the base image (it is Spark's: driver, executor, passwd tricks): the compose
# service names the command. Never run as root (0) or as "spark" (185).
ENTRYPOINT []
WORKDIR /opt/bench
USER ${RUNTIME_UID}:${RUNTIME_UID}
CMD ["/opt/python/bin/python"]
