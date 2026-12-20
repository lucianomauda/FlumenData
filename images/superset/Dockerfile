# check=skip=InvalidDefaultArgInFrom
# FlumenData Superset image (plan task 2.4).
#
# The pinned lean apache/superset image (SUPERSET_IMAGE: tag AND digest, versions.env) plus the
# two Python drivers the stack needs, installed from a lock file. Build with `just build superset`
# (docker-bake.hcl turns versions.env into the build args below). Build context: the repository root.
#
#  - The base's Python packages are used as they are, except the few listed in `[tool.flumendata] upgrades`
#    of pyproject.toml (security upgrades). How that is guaranteed:
#      1. images/superset/base-packages.txt lists every package of the base image with its version
#         (generated from the pinned image, see its header). The build compares the base with that
#         file BEFORE installing anything, so a bumped SUPERSET_IMAGE with a stale file fails here.
#      2. uv.lock was resolved with those exact versions as constraints
#         (`constraint-dependencies` in pyproject.toml; the upgraded packages are pinned as
#         dependencies instead), so a package the drivers share with Superset (requests, sqlalchemy,
#         ...) is locked at the version Superset already has.
#      3. The install is `uv pip install --require-hashes --no-deps` of that lock: every artefact is
#         checked against its sha256, nothing is resolved, and a package that is already installed at
#         the locked version is left alone.
#      4. verify-build.sh then compares the result with the base file: every base package unchanged
#         except the upgrades (at exactly their locked version), every added package equal to the
#         lock, and the upgraded packages are exercised (JWT, encryption, Pillow, TLS, ...). Any
#         difference fails the build.
#  - The drivers: `trino` (SQLAlchemy dialect and client for Trino) and `psycopg2-binary` (Superset's
#    metadata database on PostgreSQL), see pyproject.toml for what the lean image already had.
#  - uv is the pinned UV_IMAGE binary, mounted for the one RUN that needs it and never part of the
#    image. pip and the base image's own uv are removed, so nothing can install anything later.
#  - No downloads at run time: nothing here calls the Internet, and `superset load-examples` (which
#    downloads from GitHub) is never run (compose/bi.yaml, conf/superset/superset_config.py).
#  - Non-root: the base image's `superset` user (checked by verify-build.sh and by a RUN as that user).
#  - OS packages (the base is Debian bookworm, built with its own security state), first RUN below:
#      * the compile-only -dev packages (libc6-dev, libssl-dev, libpq-dev, libldap-dev, linux-libc-dev
#        and what only they pull in, libpq5 and the libecpg/libpgtypes libraries included) are purged:
#        the image compiles nothing at run time, and the Python packages ship their own wheels
#        (psycopg2-binary bundles its own libpq, OpenSSL, LDAP and Kerberos libraries; the build checks
#        with ldd that no file of the image links the removed libraries). The purge removes them from
#        the installed set and from the final file system; the base image's lower layers still carry
#        the files, so the image does not get smaller, but the scanner (which reads the package database
#        and the final file system) no longer sees them.
#      * the packages with a published Debian fix are upgraded, by name and with --only-upgrade, from
#        the pinned snapshot DEBIAN_SNAPSHOT (docs/reference/compatibility.md, "Reproducible apt"),
#        the way the tests and Spark images do. What has no fix yet is accepted in the compatibility
#        page, with its reachability in this stack.
#      * setuid and setgid bits are removed from every file (as in the Hive, Spark and Jupyter images).
#      * verify-build.sh fails the build if a setuid/setgid file is left, or if `dpkg-source` or a
#        Dpkg/Source Perl module exists (the accepted CVE-2026-91094 rests on their absence).
#  - Python packages: the ones in [tool.flumendata] upgrades of pyproject.toml are upgraded on purpose
#    (security fixes); every other package of the base is unchanged.

ARG SUPERSET_IMAGE
ARG UV_IMAGE

FROM ${UV_IMAGE} AS uv

FROM ${SUPERSET_IMAGE}
ARG SOURCE_DATE_EPOCH
ARG SUPERSET_IMAGE
ARG SUPERSET_VERSION
ARG DEBIAN_SNAPSHOT

USER root

# OS packages. Keyed on SOURCE_DATE_EPOCH like the RUN below (scripts/ci/check-dockerfile-epoch.sh).
# The apt sources become the pinned snapshot (nothing resolves from the live archive); apt's lists,
# caches and logs are removed, so the layer holds no mtimes or logs that differ between builds.
RUN set -eux; \
    export DEBIAN_FRONTEND=noninteractive; \
    . /etc/os-release; \
    [ "${VERSION_CODENAME}" = bookworm ] || { echo "base is ${VERSION_CODENAME}, the snapshot sources below are for bookworm" >&2; exit 1; }; \
    # 1. Compile-only packages. Exactly the set that `apt-get -s purge` lists for the -dev packages.
    apt-get purge -y \
        libc6-dev libc-dev-bin libcrypt-dev libnsl-dev libtirpc-dev rpcsvc-proto linux-libc-dev \
        libssl-dev libldap-dev libldap2-dev libsasl2-dev \
        libpq-dev libpq5 libecpg-dev libecpg-compat3 libecpg6 libpgtypes3; \
    # Nothing that is left may link what was removed: the files that name the removed libraries are
    # checked with ldd (psycopg2-binary links its own copy, whose name has a hash and does not match).
    bad=0; \
    for f in $(find / -xdev -type f \( -name '*.so*' -o -perm -u+x \) -not -path '/proc/*' -not -path '/usr/share/*' \
                 -exec grep -lEa 'libpq\.so|libecpg|libpgtypes' {} + 2>/dev/null || true); do \
        linked="$(ldd "$f" 2>/dev/null || true)"; \
        case "$linked" in *libpq.so*|*libecpg*|*libpgtypes*) echo "links a removed library: $f" >&2; bad=1 ;; esac; \
    done; \
    [ "$bad" = 0 ]; \
    # 2. Upgrades with a published fix, from the pinned snapshot.
    printf '%s\n' \
      'Types: deb' \
      "URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/" \
      'Suites: bookworm bookworm-updates' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      '' \
      'Types: deb' \
      "URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/" \
      'Suites: bookworm-security' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      > /etc/apt/sources.list.d/debian.sources; \
    # Error-Mode=any: without it `apt-get update` exits 0 when the archive cannot be reached and the
    # --only-upgrade below says "already the newest version" (an image without its upgrades).
    apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update; \
    apt-get install -y --no-install-recommends --only-upgrade \
        libc6 libc-bin libssl3 openssl libzstd1 zlib1g libbrotli1 perl-base \
        bsdutils util-linux util-linux-extra mount libblkid1 libmount1 libsmartcols1 libuuid1 \
        libpam0g libpam-modules libpam-modules-bin libpam-runtime libpcre2-8-0 apt libapt-pkg6.0 \
        passwd login; \
    # 3. No setuid/setgid file: nothing in this image needs one (it runs as a normal user, never
    #    calls su, mount or passwd), and verify-build.sh fails the build if one is left.
    find / -xdev -perm /6000 -type f -exec chmod a-s {} +; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt /var/log/apt /var/log/dpkg.log /var/log/alternatives.log \
           /var/cache/ldconfig/aux-cache /var/cache/debconf/*-old /var/lib/dpkg/*-old; \
    # The interpreter and the curl of the health check still work.
    /usr/local/bin/python3 -I -B -c 'import ssl, sqlite3, zlib, hashlib; print(ssl.OPENSSL_VERSION)'; \
    curl --version >/dev/null

# The scripts of the services (compose/bi.yaml): init (superset-init), serve (superset), the
# provisioning of the admin user, the Trino connection and the datasets, and the password setter.
COPY --chmod=755 images/superset/init.sh images/superset/serve.sh /opt/flumendata/
COPY --chmod=644 images/superset/provision.py images/superset/provision_bench.py images/superset/set-password.py /opt/flumendata/

# Cache rule (scripts/ci/check-dockerfile-epoch.sh enforces it): the RUN below is keyed on
# SOURCE_DATE_EPOCH (ARG above it), and the only COPY --from of this stage is the `uv` mount.
RUN --mount=from=uv,source=/uv,target=/opt/uv/uv \
    --mount=type=bind,source=images/superset/pyproject.toml,target=/tmp/lock/pyproject.toml \
    --mount=type=bind,source=images/superset/uv.lock,target=/tmp/lock/uv.lock \
    --mount=type=bind,source=images/superset/base-packages.txt,target=/tmp/lock/base-packages.txt \
    --mount=type=bind,source=images/superset/list-packages.py,target=/tmp/lock/list-packages.py \
    --mount=type=bind,source=images/superset/verify-build.sh,target=/tmp/verify-build.sh \
    set -eux; \
    export UV_CACHE_DIR=/tmp/uv-cache UV_PYTHON_DOWNLOADS=never UV_NO_MANAGED_PYTHON=1 PYTHONDONTWRITEBYTECODE=1; \
    PY=/app/.venv/bin/python; \
    # 1. The base image is the one base-packages.txt describes.
    "$PY" -I -B /tmp/lock/list-packages.py > /tmp/before.txt; \
    grep -vE '^[[:space:]]*(#|$)' /tmp/lock/base-packages.txt > /tmp/base.txt; \
    diff -u /tmp/base.txt /tmp/before.txt \
      || { echo "the base image differs from images/superset/base-packages.txt: regenerate it and run 'just lock superset'" >&2; exit 1; }; \
    # 2. The drivers, from the lock, with hashes. `uv export --locked` fails if pyproject.toml and uv.lock disagree.
    /opt/uv/uv --directory /tmp/lock export --locked --no-emit-project --no-header --format requirements-txt \
        --python "$PY" -o /tmp/requirements.txt; \
    /opt/uv/uv pip install --python "$PY" --require-hashes --only-binary :all: --no-deps --no-cache \
        -r /tmp/requirements.txt; \
    # 3. Nothing can install anything at run time: no pip, no uv (the base image's own copies too).
    rm -rf /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.* /usr/local/bin/uv /usr/local/bin/uvx \
           /usr/local/lib/python3.*/site-packages/pip /usr/local/lib/python3.*/site-packages/pip-* \
           /usr/local/lib/python3.*/site-packages/uv /usr/local/lib/python3.*/site-packages/uv-* \
           /usr/local/lib/python3.*/ensurepip /tmp/uv-cache /tmp/requirements.txt /tmp/before.txt /tmp/base.txt; \
    # 4. The checks.
    SUPERSET_VERSION="${SUPERSET_VERSION}" SUPERSET_IMAGE="${SUPERSET_IMAGE}" SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH}" \
    UV_LOCK=/tmp/lock/uv.lock BASE_PACKAGES=/tmp/lock/base-packages.txt LIST_PACKAGES=/tmp/lock/list-packages.py \
    PYPROJECT=/tmp/lock/pyproject.toml \
    sh /tmp/verify-build.sh

USER 1000:1000
# Runs as the runtime user: fails the build if the image would run as root, or as a user that
# is not the base image's `superset`.
RUN [ "$(id -u)" = 1000 ] && [ "$(id -un)" = superset ]
