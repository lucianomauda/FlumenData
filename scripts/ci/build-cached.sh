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
# Google's mirror of Maven Central: https://storage-download.googleapis.com/maven-central/index.html
maven_mirror=https://maven-central.storage-download.googleapis.com/maven2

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
# The mirror is set only on the targets whose Dockerfile has the build arg.
mirror_args=()
for t in "${targets[@]}"; do
  if grep -q '^ARG MAVEN_REPO=' "images/$t/Dockerfile"; then
    mirror_args+=(--set "$t.args.MAVEN_REPO=$maven_mirror")
  fi
done
[ "${#mirror_args[@]}" -gt 0 ] || { echo "build-cached: no Dockerfile has 'ARG MAVEN_REPO=' any more" >&2; exit 1; }
log="$(mktemp)"
trap 'rm -f "$log"' EXIT

# In GitHub Actions: the attempt, the free disk space before and after, and the failed step's last
# lines as an annotation. Reading a job log needs a login; annotations are public, so a failure can
# be read without one.
free_space() { df -h --output=avail / 2>/dev/null | tail -n 1 | tr -d ' ' || true; }
report_failure() {
  local text
  [ "${GITHUB_ACTIONS:-}" = true ] || return 0
  # BuildKit prints the output of the failed step between two lines of dashes, then one ERROR line.
  text="$(
    sed -n '/^------$/,/^------$/p' "$log" | tail -n 25
    grep -aE '^(ERROR|error): |No space left on device|no space left on device' "$log" | tail -n 5
    true
  )"
  text="$(printf '%s' "$text" | cut -c1-400)"
  text="attempt $n of $attempts, ${SECONDS} s, free disk $free_before before, $(free_space) after
$text"
  text="${text//%/%25}"
  text="${text//$'\r'/%0D}"
  printf '::error title=just build failed::%s\n' "${text//$'\n'/%0A}"
}

free_before="$(free_space)"
attempts=5 wrong_from=() pause="${BUILD_RETRY_PAUSE:-30}"
for ((n = 1; ; n++)); do
  # Every attempt exports into an empty cache: a failed one may have left part of it.
  if [ "$mode" = write ]; then rm -rf "$new"; make_cache "$new"; fi
  repo_args=() source="Maven Central" refused='429|5[0-9][0-9]'
  if [ $((n % 2)) -eq 1 ]; then
    repo_args=("${mirror_args[@]}") source="the Maven mirror" refused='403|404|429|5[0-9][0-9]'
  fi
  retry="(invalid|unexpected) (response )?status.* ($refused)|digest mismatch sha256:"
  retry+="|dial tcp|no such host|i/o timeout|connection reset|TLS handshake|unexpected EOF"
  rc=0
  just build "${args[@]}" "${repo_args[@]}" "$@" 2>&1 | tee "$log" || rc=$?
  [ "$rc" -ne 0 ] || break
  failed="$(grep -aEm 1 "^ERROR: .*($retry)" "$log" | cut -c1-300)" || true
  problem="download failed"
  case "$failed" in *"digest mismatch"*) problem="wrong bytes from $source" wrong_from[n % 2]=1 ;; esac
  if [ "$n" -ge "$attempts" ] || [ -z "$failed" ] || [ "${#wrong_from[@]}" -ge 2 ]; then
    report_failure
    exit "$rc"
  fi
  if [ "${GITHUB_ACTIONS:-}" = true ]; then
    echo "::warning title=$problem (attempt $n of $attempts)::jars from $source: ${failed//%/%25}"
  fi
  echo "build-cached: a download failed (attempt $n of $attempts, jars from $source), next attempt in ${pause} s"
  sleep "$pause"
  pause=$((pause * 2))
done

if [ "$mode" = write ]; then
  rm -rf "$dir"
  mv "$new" "$dir"
fi
