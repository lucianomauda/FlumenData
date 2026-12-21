#!/usr/bin/env bash
# `just build` with a local BuildKit cache (CI, plan task 1.8): one cache directory per bake
# target, and the exact filesystem grants bake needs.
#
# One directory per target: a type=local cache holds a single index, so targets sharing one
# directory overwrite each other's export and only the last one to finish stays usable.
# Grants: the pinned buildx enforces bake filesystem entitlements, and without a TTY a missing
# grant fails the build. A path that does not exist yet makes bake ask for its parent (all of
# RUNNER_TEMP in CI), so every directory is created first and each grant names exactly one.
# The --metadata-file is written by the client and needs no grant.
# Jars: Maven Central refuses the addresses that hosted runners share, for longer than any pause
# here, so odd attempts take the jars from a mirror of it (MAVEN_REPO build arg) and even ones from
# Central. The checksums in versions.env are the same for both, and the Dockerfiles give the jars
# the epoch as their time, so the image does not depend on the server. The mirror can lag behind
# Central by days or weeks: a file that it does not have comes from Central in attempt 2.
# Retries: a download that BuildKit makes itself (ADD, base images) and that fails is tried again
# after a pause, up to 5 attempts; the steps that finished stay in the builder. That covers a
# server that refuses for now (HTTP 429 or 5xx), a broken connection, a mirror without the file,
# and wrong bytes (Central has sent some in place of a jar): the checksum keeps them out, and the
# other source decides. Wrong bytes from both end the build: then the checksum itself is suspect.
# Any other failure (a RUN step and its own downloads) ends at once. In GitHub Actions each failed
# attempt leaves a warning.
# The mirror and the retries are build_retry in lib.sh, shared with repro-check.sh and
# stale-cache-check.sh (the weekly jobs run on the same hosted runners).
# Environment: BUILD_RETRY_PAUSE: first pause in seconds, doubled each time (default 30).
# Safety: `write` deletes the old cache, so the script only uses a directory that it made
# (it carries the marker file below) or an empty or missing one; any other CACHE_DIR is refused.
#
# Usage:
#   build-cached.sh read  CACHE_DIR [just build args...]   import CACHE_DIR/<target>
#   build-cached.sh write CACHE_DIR [just build args...]   import CACHE_DIR/<target>, export a new
#                                                          cache (mode=max) that replaces CACHE_DIR
#                                                          (the old one would grow without bound)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd just

[ "$#" -ge 2 ] || { echo "usage: $0 read|write CACHE_DIR [just build args...]" >&2; exit 2; }
mode="$1" dir="$2"; shift 2
case "$mode" in read | write) ;; *) echo "build-cached: unknown mode: $mode" >&2; exit 2 ;; esac
case "$dir" in /*) ;; *) echo "build-cached: CACHE_DIR must be an absolute path" >&2; exit 2 ;; esac
# Without a trailing slash, the new cache is a sibling (CACHE_DIR.new), never inside CACHE_DIR.
while [ "${dir%/}" != "$dir" ]; do dir="${dir%/}"; done
[ -n "$dir" ] || { echo "build-cached: CACHE_DIR must not be /" >&2; exit 2; }
new="$dir.new"
marker=.flumendata-buildx-cache

# Captured first: a failure of build-plan.sh must stop the run, not leave a partial list.
targets_out="$("$REPO_ROOT/scripts/ci/build-plan.sh" targets)" \
  || { echo "build-cached: 'build-plan.sh targets' failed" >&2; exit 1; }
[ -n "$targets_out" ] || { echo "build-cached: no target in the default group" >&2; exit 1; }
mapfile -t targets <<<"$targets_out"

# owned DIR: DIR does not exist, is an empty directory, or carries the marker.
owned() {
  [ -e "$1" ] || return 0
  [ -d "$1" ] || return 1
  [ -f "$1/$marker" ] || [ -z "$(ls -A "$1")" ]
}
# make_cache DIR: create DIR with one directory per target, marked as made by this script.
make_cache() {
  local t
  for t in "${targets[@]}"; do mkdir -p "$1/$t"; done
  touch "$1/$marker"
}

# Both modes: `read` must not mark a directory that a later `write` would then delete.
check=("$dir")
if [ "$mode" = write ]; then check+=("$new"); fi
for d in "${check[@]}"; do
  owned "$d" || {
    echo "build-cached: $d exists and is not a cache made by this script (no $marker): refusing to use it" >&2
    exit 1
  }
done

make_cache "$dir"
args=(--allow "fs.read=$dir")
for t in "${targets[@]}"; do args+=(--set "$t.cache-from=type=local,src=$dir/$t"); done
if [ "$mode" = write ]; then
  args+=(--allow "fs.write=$new")
  for t in "${targets[@]}"; do args+=(--set "$t.cache-to=type=local,dest=$new/$t,mode=max"); done
fi

cd "$REPO_ROOT"
# The mirror is set only on the targets whose Dockerfile has the build arg (lib.sh, build_retry).
maven_mirror_args "${targets[@]}"
[ "${#MIRROR_ARGS[@]}" -gt 0 ] || { echo "build-cached: no Dockerfile has 'ARG MAVEN_REPO=' any more" >&2; exit 1; }
log="$(mktemp)"
trap 'rm -f "$log"' EXIT

# The attempts, the mirror and the retries are build_retry's (lib.sh). Every attempt exports
# into an empty cache: a failed one may have left part of it, so that is the pre-attempt hook.
fresh_new() { if [ "$mode" = write ]; then rm -rf "$new"; make_cache "$new"; fi; }
build_retry --pre fresh_new "$log" "${targets[*]}" -- "${args[@]}" "$@"

if [ "$mode" = write ]; then
  rm -rf "$dir"
  mv "$new" "$dir"
fi
