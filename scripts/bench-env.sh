#!/usr/bin/env bash
# Sourced by the bench recipes of the justfile (plan task 4.3): which service is the runner of a scenario, the facts
# about the code, the image and RustFS that a round records (a container cannot see them itself), and the guards the
# recipes apply before a round. Nothing here is a secret and nothing prints an environment.
#
#   bench_service <4x4|4x8>        prints the runner service of the scenario
#   bench_other_service <...>      prints the runner service of the other scenario
#   bench_round_exists <name>      succeeds when bench/rounds/<name>.yaml exists
#   bench_round_is_smoke <name>    succeeds when the round file says `smoke: true`
#   bench_package_digest           prints the sha256 of the harness package (the algorithm of provenance.tree_digest)
#   bench_rustfs_limit             prints the LIVE memory limit of the RustFS container in bytes, or "unknown"
#   bench_build_info               exports the BENCH_* facts a runner records (commit, dirty, image, package, RustFS)
#   bench_require_rustfs <round>   refuses (status 2) a round that is not a smoke round when RustFS is not at the
#                                  scenario's memory (the runner cannot see another container's limit)

# RustFS in a scenario (scripts/bench-scenario.sh sets it): 2 GiB; the staging of nb04 showed that 512 MiB stalls reads.
export BENCH_RUSTFS_SCENARIO_LIMIT=2g
BENCH_RUSTFS_SCENARIO_BYTES=2147483648

bench_service() {
  case "$1" in
    4x4) echo bench-runner ;;
    4x8) echo bench-runner-2 ;;
    *) echo "unknown scenario '$1': 4x4 or 4x8" >&2; return 2 ;;
  esac
}

bench_other_service() {
  case "$1" in
    4x4) echo bench-runner-2 ;;
    4x8) echo bench-runner ;;
    *) echo "unknown scenario '$1': 4x4 or 4x8" >&2; return 2 ;;
  esac
}

bench_round_exists() {
  case "$1" in
    "" | */* | .*) echo "invalid round name '$1'" >&2; return 2 ;;
  esac
  local file names=""
  [ -f "bench/rounds/$1.yaml" ] || {
    for file in bench/rounds/*.yaml; do
      file="${file##*/}"
      names="$names ${file%.yaml}"
    done
    echo "no round '$1': bench/rounds/$1.yaml does not exist (available:$names)" >&2
    return 2
  }
}

bench_round_is_smoke() {
  grep -Eq '^smoke:[[:space:]]*true[[:space:]]*$' "bench/rounds/$1.yaml"
}

# sha256 over the sorted relative paths and the bytes of every .py and .sql file of bench/flumendata_bench, each
# followed by a NUL: the digest `flumendata_bench.provenance.tree_digest` computes inside the container.
bench_package_digest() {
  (
    cd bench/flumendata_bench || exit 1
    find . -type f \( -name '*.py' -o -name '*.sql' \) -not -path '*/__pycache__/*' | sed 's|^\./||' | LC_ALL=C sort \
      | while IFS= read -r file; do
        printf '%s\0' "$file"
        cat -- "$file"
        printf '\0'
      done | sha256sum | cut -d' ' -f1
  )
}

bench_rustfs_limit() {
  local id limit
  id="$(docker compose ps -q rustfs 2>/dev/null | head -n 1)"
  limit=""
  [ -z "$id" ] || limit="$(docker inspect -f '{{.HostConfig.Memory}}' "$id" 2>/dev/null || true)"
  case "$limit" in
    "" | *[!0-9]* | 0) echo unknown ;;
    *) echo "$limit" ;;
  esac
}

bench_build_info() {
  local spark_v image commit dirty revision
  spark_v="$(sed -n 's/^SPARK_VERSION=//p' versions.env | head -n 1)"
  image="$(docker image inspect --format '{{.Id}}' "flumendata.local/bench:${spark_v}" 2>/dev/null || true)"
  revision="$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "flumendata.local/bench:${spark_v}" 2>/dev/null || true)"
  commit="$(git rev-parse HEAD 2>/dev/null || true)"
  dirty=unknown
  if git rev-parse --git-dir >/dev/null 2>&1; then
    # The whole repository: a changed justfile, DAG, script or versions.env changes what a round does.
    if [ -n "$(git status --porcelain 2>/dev/null)" ]; then dirty=yes; else dirty=no; fi
  fi
  export BENCH_IMAGE="${image:-unknown}" BENCH_IMAGE_REVISION="${revision:-unknown}"
  export BENCH_GIT_COMMIT="${commit:-unknown}" BENCH_GIT_DIRTY="$dirty"
  BENCH_PACKAGE_SHA256="$(bench_package_digest 2>/dev/null || true)"
  export BENCH_PACKAGE_SHA256="${BENCH_PACKAGE_SHA256:-unknown}"
  export BENCH_RUSTFS_MEM_LIMIT
  BENCH_RUSTFS_MEM_LIMIT="$(bench_rustfs_limit)"
}

bench_require_rustfs() {
  bench_round_is_smoke "$1" && return 0
  local limit
  limit="$(bench_rustfs_limit)"
  if [ "$limit" != "$BENCH_RUSTFS_SCENARIO_BYTES" ]; then
    echo "RustFS has a memory limit of ${limit} bytes, a benchmark scenario needs ${BENCH_RUSTFS_SCENARIO_BYTES} (2 GiB)." >&2
    echo "Run 'just bench-scenario <4x4|4x8>' first (it recreates RustFS with the scenario's limit)." >&2
    return 2  # "refused", as the runner's own refusals (`just bench` documents the exit codes)
  fi
}
