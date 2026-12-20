# check=skip=InvalidDefaultArgInFrom
# FlumenData Hive Metastore image (plan task 1.4).
#
# The official apache/hive standalone-metastore image is used only as a build
# stage: its Hive and Hadoop trees (HIVE_IMAGE) are copied onto a patched
# Temurin JRE (HIVE_RUNTIME_BASE_IMAGE) because the official runtime is stale
# (see docs/reference/compatibility.md, "Security notes and accepted risks").
# Build with `just build hive` (docker-bake.hcl turns versions.env into the build
# args below). Build context: the repository root.
#
# The metastore needs neither envsubst (the configuration expands ${env.VAR}
# itself) nor procps (own healthcheck script); the only apt use is a pinned
# security upgrade of the C library packages (see the runtime stage).

ARG HIVE_IMAGE
ARG HIVE_RUNTIME_BASE_IMAGE

# ---------------------------------------------------------------------------
# Build stage: consistency checks and trimming of the official trees. Doing the
# removals here (not after the COPY) keeps the deleted jars out of the final
# image's layers. What goes, and why:
#   - Hadoop's avro, Jackson and Jetty copies: /opt/hive/lib carries newer ones
#     and comes first on the classpath (the Hadoop avro has a critical advisory)
#   - netty (only HDFS daemons use it), bcprov, zookeeper and curator (Kerberos
#     and ZooKeeper features the metastore does not use here)
#   - everything under share/hadoop/tools, including its bundled hadoop-aws,
#     which is replaced in the runtime stage by the checksum-verified jar
#   - the HDFS libraries that duplicate share/hadoop/common/lib, the HDFS server
#     extras, most of mapreduce, YARN-only binaries and scripts
#   - heavy jars the metastore never loads: GraalVM, icu4j, the Iceberg handler
#     and REST catalog (the servlet is disabled in metastore-site.xml), shaded
#     grpc-netty, Derby (the backing database is PostgreSQL), pac4j,
#     spring-ldap
# Kept on purpose: sqlline and jline (schematool runs the schema scripts through
# them), hadoop-mapreduce-client-core/common/app (JobConf for the compaction and
# housekeeping tasks), and the empty yarn/ directory (bin/hadoop refuses to run
# without it, "Invalid HADOOP_YARN_HOME").
# ---------------------------------------------------------------------------
FROM ${HIVE_IMAGE} AS hive-dist
# Every stage that has a RUN declares SOURCE_DATE_EPOCH, even a stage that does not use it:
# a declared ARG is part of the cache key of the RUNs below it, so the files they write
# (their mtimes) are rebuilt for a new epoch instead of coming from a cache made at an older
# one. Without it the next stage copies those files with the old times and a cached build
# differs from a clean one. scripts/ci/check-dockerfile-epoch.sh enforces this rule.
ARG SOURCE_DATE_EPOCH
ARG HIVE_VERSION
ARG HIVE_HADOOP_VERSION
ARG HIVE_HADOOP_AWS_VERSION
USER root
RUN set -eux; \
    export LC_ALL=C; \
    test -f "/opt/hadoop/share/hadoop/common/hadoop-common-${HIVE_HADOOP_VERSION}.jar"; \
    test "${HIVE_HADOOP_VERSION}" = "${HIVE_HADOOP_AWS_VERSION}"; \
    test -f "/opt/hive/lib/hive-standalone-metastore-server-${HIVE_VERSION}.jar"; \
    # Hive's avro must be newer than the one removed from Hadoop.
    set -- /opt/hadoop/share/hadoop/common/lib/avro-[0-9]*.jar; \
    test "$#" -eq 1; \
    hadoop_avro="$(basename "$1" .jar)"; \
    set -- /opt/hive/lib/avro-[0-9]*.jar; \
    hive_avro="$(basename "$1" .jar)"; \
    printf '%s\n%s\n' "$hadoop_avro" "$hive_avro" > /tmp/avro-versions; \
    sort -V -C /tmp/avro-versions; \
    rm -f /tmp/avro-versions; \
    test "$hadoop_avro" != "$hive_avro"; \
    cd /opt/hadoop/share/hadoop; \
    rm -rf tools; \
    find yarn -mindepth 1 -delete; \
    rm -f mapreduce/hadoop-mapreduce-examples-*.jar mapreduce/hadoop-mapreduce-client-nativetask-*.jar \
          mapreduce/hadoop-mapreduce-client-hs-*.jar mapreduce/hadoop-mapreduce-client-hs-plugins-*.jar \
          mapreduce/hadoop-mapreduce-client-uploader-*.jar mapreduce/hadoop-mapreduce-client-shuffle-*.jar \
          mapreduce/hadoop-mapreduce-client-jobclient-*.jar; \
    rm -f common/lib/avro-*.jar common/lib/jackson-*.jar common/lib/bcprov-*.jar \
          common/lib/zookeeper-*.jar common/lib/curator-*.jar \
          common/hadoop-kms-*.jar common/hadoop-nfs-*.jar \
          hdfs/hadoop-hdfs-httpfs-*.jar hdfs/hadoop-hdfs-native-client-*.jar \
          hdfs/hadoop-hdfs-nfs-*.jar hdfs/hadoop-hdfs-rbf-*.jar; \
    for f in hdfs/lib/*.jar; do \
      b="${f##*/}"; \
      if [ -e "common/lib/$b" ]; then rm -f "$f"; continue; fi; \
      case "$b" in avro-*|jackson-*|netty-*|jetty-*|leveldbjni-*|zookeeper-*|curator-*) rm -f "$f" ;; esac; \
    done; \
    cd /opt/hadoop; \
    rm -rf share/doc sbin; \
    rm -f bin/container-executor bin/test-container-executor bin/oom-listener \
          bin/yarn bin/mapred bin/*.cmd libexec/yarn-config.sh libexec/mapred-config.sh libexec/*.cmd; \
    cd /opt/hive/lib; \
    rm -f derby*.jar graal-sdk-*.jar js-[0-9]*.jar js-scriptengine-*.jar truffle-api-*.jar regex-[0-9]*.jar \
          icu4j-*.jar hive-iceberg-handler-*.jar hive-standalone-metastore-rest-catalog-*.jar \
          grpc-netty-shaded-*.jar native-osx-*.jar \
          pac4j-*.jar spring-ldap-*.jar zookeeper-*.jar curator-*.jar; \
    rm -f /opt/hive/conf/*.template /opt/hive/conf/metastore-site.xml; \
    rm -rf /opt/hive/data

# The class lists in metastore-site.xml (catalog servlet factory, background tasks,
# compaction optimizers) must all exist after the pruning above; the names are read
# from the file itself.
RUN --mount=type=bind,source=conf/hive/metastore-site.xml,target=/tmp/metastore-site.xml \
    --mount=type=bind,source=images/hive/verify-classes.sh,target=/tmp/verify-classes.sh \
    sh /tmp/verify-classes.sh /tmp/metastore-site.xml /opt/hive/lib

# ---------------------------------------------------------------------------
# Downloads: S3A (hadoop-aws follows the Hadoop of hive-dist, not Spark's), the AWS SDK v2
# bundle it needs, and the PostgreSQL JDBC driver, all checksum-verified. They are fetched in
# a stage of their own, from scratch, that declares no SOURCE_DATE_EPOCH and has no RUN: the
# build cache keys it on file names and checksums alone, so a new epoch (any change to
# versions.env or docker-bake.hcl moves it) does not download the jars again (Maven Central
# answers HTTP 429 to CI runners that share addresses). The runtime stage installs them from a
# bind mount of this stage. MAVEN_REPO can be any mirror of Maven Central: the checksums decide
# what is accepted, and the image comes out the same (CI uses one first:
# scripts/ci/build-cached.sh).
# ---------------------------------------------------------------------------
FROM scratch AS hive-jars
ARG MAVEN_REPO=https://repo1.maven.org/maven2
ARG HIVE_HADOOP_AWS_VERSION
ARG HIVE_HADOOP_AWS_SHA256
ARG HIVE_AWS_SDK_BUNDLE_VERSION
ARG HIVE_AWS_SDK_BUNDLE_SHA256
ARG POSTGRES_JDBC_VERSION
ARG POSTGRES_JDBC_SHA256
ADD --chmod=0644 --checksum=sha256:${HIVE_HADOOP_AWS_SHA256} \
    ${MAVEN_REPO}/org/apache/hadoop/hadoop-aws/${HIVE_HADOOP_AWS_VERSION}/hadoop-aws-${HIVE_HADOOP_AWS_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${HIVE_AWS_SDK_BUNDLE_SHA256} \
    ${MAVEN_REPO}/software/amazon/awssdk/bundle/${HIVE_AWS_SDK_BUNDLE_VERSION}/bundle-${HIVE_AWS_SDK_BUNDLE_VERSION}.jar /jars/
ADD --chmod=0644 --checksum=sha256:${POSTGRES_JDBC_SHA256} \
    ${MAVEN_REPO}/org/postgresql/postgresql/${POSTGRES_JDBC_VERSION}/postgresql-${POSTGRES_JDBC_VERSION}.jar /jars/

# ---------------------------------------------------------------------------
# Runtime stage.
# ---------------------------------------------------------------------------
FROM ${HIVE_RUNTIME_BASE_IMAGE}

ARG SOURCE_DATE_EPOCH
ARG UBUNTU_SNAPSHOT

USER root

# Security upgrade of named packages only, from the pinned Ubuntu snapshot
# (docs/reference/compatibility.md, "Reproducible apt"): the base image's glibc, and its
# login and passwd (shadow-utils, CVE-2026-150246), predate a published fix. The sources
# are replaced by the snapshot, so nothing resolves from the live archive. --only-upgrade
# skips silently a package that is not installed or that it leaves below the snapshot's
# version, so each one is then checked against the version apt names as its candidate (the
# highest of the installed one and the snapshot's). Whether the snapshot holds the fix at
# all is proved by the scan (scripts/ci/scan.sh). Apt logs and caches are removed.
# `apt-get update` exits 0 when the archive cannot be reached (it only warns), and the
# `--only-upgrade` below then reports "already the newest version" and exits 0 too: an image
# without its security upgrade. APT::Update::Error-Mode=any makes any failed index download
# (no network, HTTP 429 or 5xx) fail the step, so the build stops instead.
RUN set -eux; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/" \
      'Suites: noble noble-updates noble-security' \
      'Components: main universe' \
      'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
      > /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get -o APT::Update::Error-Mode=any update; \
    pkgs="libc6 libc-bin locales login passwd libsqlite3-0"; \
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

COPY --from=hive-dist --chown=0:0 /opt/hive /opt/hive
COPY --from=hive-dist --chown=0:0 /opt/hadoop /opt/hadoop

# hadoop-aws, the AWS SDK v2 bundle and the PostgreSQL JDBC driver, from the hive-jars stage
# (checksum-verified there, see above). `install` and not COPY: a download has the Last-Modified
# time that its server sent, which differs between Maven Central and a mirror, and COPY would
# keep it when it is older than the epoch. `install` writes new files, so the exporter sets the
# epoch.
RUN --mount=type=bind,from=hive-jars,source=/jars,target=/tmp/jars \
    install -o 0 -g 0 -m 0644 /tmp/jars/*.jar /opt/hive/lib/

# Non-root user (the base image runs as root and has an "ubuntu" user at uid 1000),
# with the password-change day fixed to the commit date so the image is
# reproducible; then no setuid/setgid binaries are left (the service never needs
# privileges). The static configuration and the scripts (they replace the official
# templates) are installed here from bind mounts with explicit owner and mode, not
# COPY-ed: COPY would keep the host's mtimes and modes, so a dev tree and a fresh
# clone (or a umask 002 checkout) would build different images.
RUN --mount=type=bind,source=conf/hive,target=/tmp/src/conf \
    --mount=type=bind,source=images/hive/entrypoint.sh,target=/tmp/src/entrypoint.sh \
    --mount=type=bind,source=images/hive/healthcheck.sh,target=/tmp/src/healthcheck.sh \
    set -eux; \
    install -o 0 -g 0 -m 0644 /tmp/src/conf/core-site.xml /tmp/src/conf/metastore-site.xml /opt/hive/conf/; \
    install -o 0 -g 0 -m 0755 /tmp/src/entrypoint.sh /usr/local/bin/hive-entrypoint; \
    install -o 0 -g 0 -m 0755 /tmp/src/healthcheck.sh /usr/local/bin/hive-healthcheck; \
    touch -d "@${SOURCE_DATE_EPOCH}" /opt/hive/conf/core-site.xml /opt/hive/conf/metastore-site.xml \
        /usr/local/bin/hive-entrypoint /usr/local/bin/hive-healthcheck; \
    groupadd --gid 10001 hive; \
    useradd --uid 10001 --gid hive --home-dir /home/hive --create-home --shell /usr/sbin/nologin hive; \
    chage -d "$((SOURCE_DATE_EPOCH / 86400))" hive; \
    rm -f /etc/passwd- /etc/group- /etc/shadow- /etc/gshadow-; \
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +

ENV HIVE_HOME=/opt/hive \
    HADOOP_HOME=/opt/hadoop \
    PATH=/opt/hive/bin:/opt/hadoop/bin:${PATH}

USER hive
WORKDIR /opt/hive

# Metastore Thrift port; it is never published on the host.
EXPOSE 9083
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=10 CMD ["hive-healthcheck"]
ENTRYPOINT ["hive-entrypoint"]
