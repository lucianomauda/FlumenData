# check=skip=InvalidDefaultArgInFrom
# CI tools image (plan task 1.8): ruff, yamllint and MkDocs (Material + i18n),
# installed from tools/ci/uv.lock (hashes) into the pinned Python image, so the
# workflow and a developer without host Python run exactly the same tools.
# Build and run through scripts/ci/py.sh; regenerate the lock with
# scripts/ci/lock-tools.sh. Build context: tools/ci.
#
# Build arguments come from versions.env (PYTHON_SLIM_IMAGE, UV_IMAGE,
# PYTHON_VERSION as EXPECTED_PYTHON_VERSION); nothing is downloaded except the
# locked wheels, with their hashes checked by uv.
ARG PYTHON_SLIM_IMAGE
ARG UV_IMAGE

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_SLIM_IMAGE} AS base
ARG EXPECTED_PYTHON_VERSION
COPY --from=uv /uv /usr/local/bin/uv
# The interpreter of the image is the only Python uv may use (no downloads).
ENV UV_PYTHON_DOWNLOADS=never UV_NO_MANAGED_PYTHON=1 UV_CACHE_DIR=/tmp/uv-cache
RUN test -n "${EXPECTED_PYTHON_VERSION}" \
    && test "$(python -c 'import platform; print(platform.python_version())')" = "${EXPECTED_PYTHON_VERSION}"
WORKDIR /work
# The wildcard lets a first lock run without an existing uv.lock.
COPY pyproject.toml uv.loc[k] /work/

FROM base AS lock
RUN uv lock

# Output stage of scripts/ci/lock-tools.sh: only the lock file.
FROM scratch AS lock-out
COPY --from=lock /work/uv.lock /uv.lock

FROM base AS tools
ENV UV_PROJECT_ENVIRONMENT=/opt/ci-venv
RUN uv sync --locked --no-install-project --no-cache \
    && rm -rf /tmp/uv-cache
ENV PATH=/opt/ci-venv/bin:${PATH} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Runs as the caller's uid (scripts/ci/py.sh passes --user); the repository is
# mounted read-only at /repo and nothing is written outside /tmp.
WORKDIR /repo
CMD ["python", "--version"]
