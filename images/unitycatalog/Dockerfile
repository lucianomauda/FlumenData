# check=skip=InvalidDefaultArgInFrom
# FlumenData Unity Catalog server image (plan task 5.3, proof of concept, profile `uc`).
#
# The upstream image (UNITYCATALOG_IMAGE, pinned by digest) is only a build stage: it runs the
# server on an Alpine 3.20 whose support ended on 2026-04-01 and ships a source checkout with a
# 1.1 GB Coursier cache. The jars the server runs with are copied from it into one flat directory
# (images/unitycatalog/flatten.sh) and run on the patched Temurin JRE that the Hive Metastore image
# also uses (HIVE_RUNTIME_BASE_IMAGE, Ubuntu noble, Java 21).
# Build with `just build unitycatalog` (docker-bake.hcl turns versions.env into the build args).
# Build context: the repository root.
#
#  - Nothing is downloaded: every jar comes from the digest-pinned upstream image (the stage that reads it
#    runs with --network=none), and classpath-<arch>.txt (sha256 and name of every jar, in the upstream
#    classpath order; one list per architecture, chosen by TARGETARCH, because the brotli4j native jar
#    differs) is checked against the extracted jars at build time and is the order the server starts with.
#    Installed as /opt/unitycatalog/classpath.txt.
#  - Non-root runtime user (uid 10005), no setuid binaries, a security upgrade of the C library
#    and login packages from the pinned Ubuntu snapshot, no apt caches.
#  - The configuration (conf/unitycatalog) is baked in /opt/unitycatalog/conf as a fallback and
#    mounted read-only over it by compose; the entrypoint copies it into etc/conf, a tmpfs (the server
#    writes a signing key pair there at start). Secrets are environment variables only.
#  - The entrypoint runs the server's own schema step (`--upgrade-schema`, idempotent) before the
#    server, like schematool in the Hive Metastore image.

ARG UNITYCATALOG_IMAGE
ARG HIVE_RUNTIME_BASE_IMAGE

# ---------------------------------------------------------------------------
# The server's jars, flattened. Runs as root in the upstream image.
# ---------------------------------------------------------------------------
FROM ${UNITYCATALOG_IMAGE} AS uc-dist
ARG SOURCE_DATE_EPOCH
ARG UNITYCATALOG_VERSION
# Set by BuildKit from the platform being built (amd64 or arm64); the two lists differ in one jar.
ARG TARGETARCH
USER root
RUN --network=none \
    --mount=type=bind,source=images/unitycatalog,target=/tmp/src \
    UNITYCATALOG_VERSION="${UNITYCATALOG_VERSION}" SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH}" \
    CLASSPATH_LIST="/tmp/src/classpath-${TARGETARCH:?TARGETARCH is set by BuildKit}.txt" \
    bash /tmp/src/flatten.sh

# ---------------------------------------------------------------------------
# Runtime stage.
# ---------------------------------------------------------------------------
FROM ${HIVE_RUNTIME_BASE_IMAGE}

ARG SOURCE_DATE_EPOCH
ARG UBUNTU_SNAPSHOT
ARG UNITYCATALOG_VERSION
ARG RUNTIME_UID=10005
ARG TARGETARCH

USER root

# Security upgrade of named packages only, from the pinned Ubuntu snapshot (the same step as the
# Hive Metastore image: see there and docs/reference/compatibility.md, "Reproducible apt").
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

COPY --from=uc-dist --chown=0:0 /out/lib /opt/unitycatalog/lib

# The static configuration and the scripts are installed from bind mounts with explicit owner and
# mode (COPY would keep the host's mtimes and modes). The server reads etc/conf relative to its
# working directory, /opt/unitycatalog (an empty mount point here). Nothing in the image is writable
# by the runtime user.
RUN --mount=type=bind,source=conf/unitycatalog,target=/tmp/src/conf \
    --mount=type=bind,source=images/unitycatalog/entrypoint.sh,target=/tmp/src/entrypoint.sh \
    --mount=type=bind,source=images/unitycatalog/healthcheck.sh,target=/tmp/src/healthcheck.sh \
    --mount=type=bind,source=images/unitycatalog/bootstrap.sh,target=/tmp/src/bootstrap.sh \
    --mount=type=bind,source=images/unitycatalog/verify-build.sh,target=/tmp/src/verify-build.sh \
    --mount=type=bind,source=images/unitycatalog,target=/tmp/src/uc \
    set -eux; \
    install -d -o 0 -g 0 -m 0755 /opt/unitycatalog/conf /opt/unitycatalog/etc /opt/unitycatalog/etc/conf; \
    install -o 0 -g 0 -m 0644 "/tmp/src/uc/classpath-${TARGETARCH:?TARGETARCH is set by BuildKit}.txt" /opt/unitycatalog/classpath.txt; \
    for f in /tmp/src/conf/*; do install -o 0 -g 0 -m 0644 "$f" /opt/unitycatalog/conf/; done; \
    install -o 0 -g 0 -m 0755 /tmp/src/entrypoint.sh /usr/local/bin/uc-entrypoint; \
    install -o 0 -g 0 -m 0755 /tmp/src/healthcheck.sh /usr/local/bin/uc-healthcheck; \
    install -o 0 -g 0 -m 0755 /tmp/src/bootstrap.sh /usr/local/bin/uc-bootstrap; \
    touch -d "@${SOURCE_DATE_EPOCH}" /opt/unitycatalog /opt/unitycatalog/conf /opt/unitycatalog/etc /opt/unitycatalog/etc/conf \
        /opt/unitycatalog/classpath.txt \
        /opt/unitycatalog/conf/* /usr/local/bin/uc-entrypoint /usr/local/bin/uc-healthcheck /usr/local/bin/uc-bootstrap; \
    groupadd --gid "${RUNTIME_UID}" uc; \
    useradd --uid "${RUNTIME_UID}" --gid uc --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin uc; \
    chage -d "$((SOURCE_DATE_EPOCH / 86400))" uc; \
    rm -f /etc/passwd- /etc/group- /etc/shadow- /etc/gshadow-; \
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +; \
    UNITYCATALOG_VERSION="${UNITYCATALOG_VERSION}" RUNTIME_UID="${RUNTIME_UID}" sh /tmp/src/verify-build.sh

WORKDIR /opt/unitycatalog
USER ${RUNTIME_UID}:${RUNTIME_UID}

# The REST API; it is never published on the host and the service is on the cluster network only.
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=10 CMD ["uc-healthcheck"]
ENTRYPOINT ["uc-entrypoint"]
