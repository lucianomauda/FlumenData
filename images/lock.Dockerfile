# check=skip=InvalidDefaultArgInFrom
# Regenerates images/<IMAGE_DIR>/uv.lock from images/<IMAGE_DIR>/pyproject.toml.
# Run it with `just lock <image> [uv lock arguments]` (bake target "lock"); never
# edit a uv.lock by hand. The existing lock, when there is one, is an input: a
# re-run changes nothing unless pyproject.toml changed, and a package moves only
# with `just lock <image> --upgrade-package <name>`.
ARG PYTHON_SLIM_IMAGE
ARG UV_IMAGE

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_SLIM_IMAGE} AS lock
ARG IMAGE_DIR
ARG UV_LOCK_ARGS=""
COPY --from=uv /uv /usr/local/bin/uv
# The interpreter of the image is the only Python uv may use (no downloads).
ENV UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/tmp/uv-cache
WORKDIR /work
# The wildcard lets a first lock run without an existing uv.lock.
COPY images/${IMAGE_DIR}/pyproject.toml images/${IMAGE_DIR}/uv.loc[k] /work/
RUN eval "uv lock ${UV_LOCK_ARGS}"

FROM scratch AS out
COPY --from=lock /work/uv.lock /uv.lock
