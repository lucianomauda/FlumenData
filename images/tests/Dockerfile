# check=skip=InvalidDefaultArgInFrom
# FlumenData smoke-test image (plan task 1.7).
#
# Runs pytest against the running stack: Spark Connect (the only Spark endpoint on the
# client network) and the S3 API. It holds the test dependencies only; the tests
# themselves (tests/) are mounted read-only by compose, so editing a test needs no
# rebuild. Build with `just build tests` (docker-bake.hcl turns versions.env into the
# build args below). Build context: the repository root.
#
#  - Base: PYTHON_SLIM_IMAGE, whose CPython is PYTHON_VERSION (checked below).
#  - Libraries: images/tests/uv.lock, with hashes, installed with --require-hashes
#    by the pinned uv, which exists in the build stage only.
#  - verify-build.sh fails the build if the interpreter differs from PYTHON_VERSION,
#    if the locked or installed pyspark-client differs from SPARK_VERSION, or if the
#    runtime user is privileged, a setuid binary exists or anything outside /tmp is
#    writable for it.
#  - The packages with a published fix (glibc, OpenSSL, zstd, shadow-utils) are upgraded from
#    DEBIAN_SNAPSHOT (over https); the build fails if the base is not Debian trixie.
#  - No downloads at run time, pip is removed (apt-get and dpkg remain, as in the base
#    image; their lists and caches are deleted) and no caches are left in the image.

ARG PYTHON_SLIM_IMAGE
ARG UV_IMAGE

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------
# Virtual environment with the locked libraries. The final image has the same
# interpreter at the same path, so the venv is copied as is.
# ---------------------------------------------------------------------------
FROM ${PYTHON_SLIM_IMAGE} AS venv
ARG SOURCE_DATE_EPOCH
COPY --from=uv /uv /usr/local/bin/uv
COPY images/tests/pyproject.toml images/tests/uv.lock /tmp/lock/
WORKDIR /tmp/lock
ENV UV_CACHE_DIR=/tmp/uv-cache UV_PYTHON_DOWNLOADS=never UV_NO_MANAGED_PYTHON=1 PYTHONDONTWRITEBYTECODE=1
# Bytecode is compiled after the install, in ONE process (`compileall -j 1`) with hash-based
# .pyc files: `uv pip install --compile-bytecode` compiles in parallel workers and the
# marshal output then differs between builds (an image digest that changes). Nothing else
# may write a .pyc meanwhile (PYTHONDONTWRITEBYTECODE), and the stale ones are deleted first.
# pyspark-client (the Spark Connect client the tests need) has no wheel on PyPI: it is
# built from its hash-pinned sdist with the locked setuptools (group "build") and build
# isolation off, so nothing outside the lock is fetched; setuptools is removed after.
RUN set -eux; \
    uv export --python /usr/local/bin/python --locked --no-emit-project \
        --no-header --format requirements-txt -o /tmp/requirements.txt; \
    uv export --python /usr/local/bin/python --locked --no-emit-project --only-group build \
        --no-header --format requirements-txt -o /tmp/build-requirements.txt; \
    uv venv --python /usr/local/bin/python /opt/venv; \
    uv pip install --python /opt/venv/bin/python --require-hashes --only-binary :all: --no-deps \
        -r /tmp/build-requirements.txt; \
    uv pip install --python /opt/venv/bin/python \
        --require-hashes --only-binary :all: --no-binary pyspark-client --no-build-isolation \
        --no-deps -r /tmp/requirements.txt; \
    uv pip uninstall --python /opt/venv/bin/python setuptools; \
    find /opt/venv -name __pycache__ -type d -prune -exec rm -rf {} +; \
    SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH}" PYTHONHASHSEED=0 /opt/venv/bin/python -m compileall -q -j 1 \
        --invalidation-mode checked-hash /opt/venv/lib/python3.*/site-packages; \
    [ -n "$(find /opt/venv/lib/python3.*/site-packages -name '*.pyc' -print -quit)" ] \
        || { echo "compileall produced no .pyc: wrong site-packages path?" >&2; exit 1; }; \
    chmod -R go-w /opt/venv

# ---------------------------------------------------------------------------
# Final image.
# ---------------------------------------------------------------------------
FROM ${PYTHON_SLIM_IMAGE}
ARG SOURCE_DATE_EPOCH
ARG SPARK_VERSION
ARG PYTHON_VERSION
ARG DEBIAN_SNAPSHOT
ARG RUNTIME_UID=10003

# Cache rule (scripts/ci/check-dockerfile-epoch.sh enforces it): in every stage, no
# `COPY --from` of a stage that has a RUN before the first RUN of this stage that is keyed on
# SOURCE_DATE_EPOCH (a RUN below the ARG above). A COPY is cached by the content of its
# source, so a layer before that RUN is reused whatever the epoch, and what it copies would
# keep the file times of the older build: a cached image would differ from a clean one.

# Security upgrade of the packages that have a published fix, from the pinned Debian
# snapshot (docs/reference/compatibility.md, "Reproducible apt"): the base image predates
# the fixes for glibc, OpenSSL, zstd and shadow-utils (passwd and login.defs, CVE-2026-150246).
# The sources are replaced by the snapshot, so nothing resolves from the live archive; nothing
# new is installed. Apt logs and caches
# are removed. The findings that have no fix yet are the accepted ones.
# APT::Update::Error-Mode=any: without it `apt-get update` exits 0 when the archive cannot be
# reached (no network, DNS or connection failure) and the --only-upgrade below says "already
# the newest version", so the image would silently miss its security upgrades.
RUN set -eux; \
    . /etc/os-release; \
    [ "${VERSION_CODENAME}" = trixie ] || { echo "base is ${VERSION_CODENAME}, the snapshot sources below are for trixie" >&2; exit 1; }; \
    printf '%s\n' \
      'Types: deb' \
      "URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie trixie-updates' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      '' \
      'Types: deb' \
      "URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/" \
      'Suites: trixie-security' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
      > /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false -o APT::Update::Error-Mode=any update; \
    apt-get install -y --no-install-recommends --only-upgrade \
        libc6 libc-bin libssl3t64 openssl openssl-provider-legacy libzstd1 \
        passwd login.defs; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old

# The locked libraries (after the first epoch-keyed RUN above, see the rule at the top of
# this stage).
COPY --from=venv --chown=0:0 /opt/venv /opt/venv

# Runtime user: dedicated uid, no login shell, owns nothing. No setuid/setgid binaries.
# pip is not needed to run the tests and is removed (nothing is installed at run time; apt-get
# and dpkg stay, as in the base image).
# verify-build.sh asserts the result (bind-mounted, so it stays out of the layers).
RUN --mount=type=bind,source=images/tests/verify-build.sh,target=/tmp/verify-build.sh \
    --mount=type=bind,source=images/tests/uv.lock,target=/tmp/uv.lock \
    set -eux; \
    groupadd --gid "${RUNTIME_UID}" testrt; \
    useradd --uid "${RUNTIME_UID}" --gid testrt --no-create-home --home-dir /tmp \
            --shell /usr/sbin/nologin testrt; \
    chage -d "$((SOURCE_DATE_EPOCH / 86400))" testrt; \
    rm -f /etc/passwd- /etc/group- /etc/shadow- /etc/gshadow-; \
    rm -rf /usr/local/bin/pip* /usr/local/lib/python3.*/site-packages/pip \
           /usr/local/lib/python3.*/site-packages/pip-* /usr/local/lib/python3.*/ensurepip; \
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old; \
    PYTHONDONTWRITEBYTECODE=1 SPARK_VERSION="${SPARK_VERSION}" PYTHON_VERSION="${PYTHON_VERSION}" RUNTIME_UID="${RUNTIME_UID}" \
    UV_LOCK=/tmp/uv.lock sh /tmp/verify-build.sh

ENV PATH=/opt/venv/bin:${PATH} \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider"

WORKDIR /tests
USER ${RUNTIME_UID}:${RUNTIME_UID}
CMD ["pytest"]
