#!/usr/bin/env bash
# Stale-cache regression test (plan task 1.10): a CACHED build at a new SOURCE_DATE_EPOCH
# must give the same image as a clean build at that epoch. repro-check.sh cannot see the
# difference (it rebuilds the same commit at the same epoch); this builds at two epochs,
# which is what a commit that changes an image input does to a cache made by an older one.
# A stage whose RUN is not keyed on SOURCE_DATE_EPOCH (images/tests/Dockerfile and
# images/hive/Dockerfile before task 1.10) fails here: the cached build keeps the older
# file times. Run by the weekly schedule (its own CI job) and by hand. It is the final
# authority on the cache rule; scripts/ci/check-dockerfile-epoch.sh is only the cheap guard.
#
# For each target of the default group (or the targets given), one after the other:
#   1. build with --no-cache at a past epoch (it fills the cache with that epoch's layers);
#   1b. the cache-presence probe: build 1's exact configuration again (same epoch, same
#      forced revision) with --set <t>.output=type=cacheonly, which exports nothing. In its
#      plain progress every RUN and COPY vertex must be CACHED, otherwise the comparison
#      below would compare two clean builds: FAILURE "cache not exercised (build 1's cache
#      is not present)". (Build 2 cannot be the probe: at a new epoch every RUN re-runs by
#      design, and only FROM and checksum ADD steps are CACHED, even with --no-cache.)
#   2. E2=$(( $(date +%s)+1 )), then sleep 2, so that everything built from here on is newer
#      than E2 and the exporter has file times to clamp to E2;
#   3. build 2: with the cache, at SOURCE_DATE_EPOCH=E2;
#   4. build 3: --no-cache, at E2, with the same GIT_REVISION (the revision is a label, so
#      it has to be equal for the digests to be);
#   5. the digests of builds 2 and 3 must be equal (--metadata-file and
#      `record-images.sh compare`, the comparison repro-check.sh uses).
# The images are written to tar files in a temporary directory, never loaded, so the images
# a developer has built stay untouched (the tars are deleted after each build).
# It needs the builder's own cache (the default builder has it; do not point it at an
# external cache) and takes three builds per image, spark being the longest.
#
# The jars come from the Maven mirror and Maven Central as in build-cached.sh (build_retry,
# lib.sh). The log says what MAVEN_REPO of each build was; a checksum ADD that the builder
# already has is not downloaded again, so that line is the configuration, not a download.
#
# Usage: scripts/ci/stale-cache-check.sh [target...]
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd just
cd "$REPO_ROOT"

targets_out="$(scripts/ci/build-plan.sh targets)" \
  || { echo "stale-cache-check: 'build-plan.sh targets' failed" >&2; exit 1; }
[ -n "$targets_out" ] || { echo "stale-cache-check: build-plan.sh found no bake target, so nothing would be tested" >&2; exit 1; }
if [ "$#" -gt 0 ]; then
  # A target named on the command line must be a bake target of the default group: a name
  # that starts with '-' would become a bake option, and one with '/' would steer paths.
  mapfile -t known <<<"$targets_out"
  for t in "$@"; do
    found=0
    for k in "${known[@]}"; do [ "$t" = "$k" ] && found=1 && break; done
    [ "$found" = 1 ] \
      || { echo "stale-cache-check: '$t' is not a target of the default group ('build-plan.sh targets')" >&2; exit 2; }
  done
  targets=("$@")
else
  mapfile -t targets <<<"$targets_out"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
revision="stale-cache-check"
past_epoch="$(scripts/ci/build-plan.sh fallback-epoch)"

# build <target> <epoch> <log> [bake args...]: build one target at a forced epoch into a tar.
# The progress is plain, so a CACHED step can be told from a built one; it goes to <log>.
build() {
  local t="$1" epoch="$2" log="$3"
  shift 3
  rm -f "$work/$t.tar"
  if ! FD_SOURCE_DATE_EPOCH="$epoch" FD_GIT_REVISION="$revision" \
      build_retry --quiet "$log" "$t" -- "$t" \
      --progress=plain --allow "fs.write=$work" \
      --set "$t.output=type=docker,rewrite-timestamp=true,dest=$work/$t.tar" "$@"; then
    tail -n 40 "$log" >&2
    return 1
  fi
  echo "stale-cache-check: $t: built, ${BUILD_SOURCE_LABEL}"
  rm -f "$work/$t.tar"
}

# probe <target> <epoch> <log>: the build with the cache at the SAME epoch and revision as the
# build before it, exporting nothing (type=cacheonly). Succeeds only if the plain progress shows
# at least one RUN or COPY vertex and every one of them CACHED. (At a new epoch every RUN
# re-runs by design, so build 2 itself cannot prove the cache was present: only the FROM and
# checksum ADD steps of a --no-cache build come out CACHED.) STALE_CACHE_PROBE_FLAGS, a
# test-only hook, adds bake flags (--no-cache proves the probe can fail).
# A retry must not hide a miss: the log of every attempt is kept (<log>.a1, <log>.a2, ...) and
# checked too. In an attempt that failed, a RUN or COPY that was not cached counts only when it
# ran to the end (a DONE line), because the vertices after the failure never ran.
probe_log="" probe_n=0
probe_keep() { # the --pre hook of build_retry: keep the log of the attempt that just ended
  [ -s "$probe_log" ] || return 0
  probe_n=$((probe_n + 1))
  mv "$probe_log" "$probe_log.a$probe_n"
}
# vertices_of <final 0|1> <log>: the RUN and COPY vertices of one attempt that were not cached.
vertices_of() {
  awk -v final="$1" '
    /^#[0-9]+ \[[^]]*\] (RUN|COPY) / { n = $1; sub(/^#/, "", n); vert[n] = 1; total++ }
    /^#[0-9]+ CACHED/ { n = $1; sub(/^#/, "", n); cached[n] = 1 }
    /^#[0-9]+ DONE/ { n = $1; sub(/^#/, "", n); done[n] = 1 }
    END {
      for (n in vert) if (!(n in cached) && (final || (n in done))) miss++
      printf "stale-cache-check: probe: %d RUN/COPY vertices, %d not cached%s\n", total, miss, (final ? "" : " (an attempt that failed)")
      exit ((final && total == 0) || miss > 0)
    }' "$2"
}
probe() {
  local t="$1" epoch="$2" log="$3" f rc=0
  local -a extra=()
  probe_log="$log" probe_n=0
  rm -f "$log".a*
  # The test-only flags are split on whitespace into an array (no pathname expansion).
  read -r -a extra <<<"${STALE_CACHE_PROBE_FLAGS:-}"
  # The same source as build 1 (BUILD_SOURCE of its last attempt), so the configuration repeats.
  if ! FD_SOURCE_DATE_EPOCH="$epoch" FD_GIT_REVISION="$revision" \
      build_retry --quiet --start "${BUILD_SOURCE:-mirror}" --pre probe_keep "$log" "$t" -- "$t" \
      --progress=plain --set "$t.output=type=cacheonly" ${extra[@]+"${extra[@]}"}; then
    tail -n 40 "$log" >&2
    return 1
  fi
  for f in "$log".a*; do
    [ -e "$f" ] || continue
    vertices_of 0 "$f" || rc=1
  done
  vertices_of 1 "$log" || rc=1
  return "$rc"
}

# The compact digest record of a metadata file, without the CI outputs of record-images.sh.
digests_of() { # digests_of <metadata file>
  env -u GITHUB_OUTPUT -u GITHUB_STEP_SUMMARY \
    scripts/ci/record-images.sh record "$1" "$1.record" | sed -n 's/^digests=//p'
}

failed=()
for t in "${targets[@]}"; do
  echo "::group::stale-cache-check: $t"
  ok=1
  echo "stale-cache-check: $t: build 1, --no-cache at epoch $past_epoch"
  build "$t" "$past_epoch" "$work/$t-1.log" --no-cache || ok=0
  if [ "$ok" -eq 1 ]; then
    # Cache-presence probe: build 1's exact configuration again, exporting nothing. Every RUN
    # and COPY vertex must come out CACHED, or build 2 below would compare two clean builds.
    echo "stale-cache-check: $t: probe, build 1's configuration again (cacheonly), every RUN and COPY must be CACHED"
    if ! probe "$t" "$past_epoch" "$work/$t-probe.log"; then
      echo "stale-cache-check: $t: FAILED, cache not exercised (build 1's cache is not present)" >&2
      ok=0
    fi
  fi
  if [ "$ok" -eq 1 ]; then
    e2=$(( $(date +%s) + 1 ))
    sleep 2
    echo "stale-cache-check: $t: build 2, cached, at epoch $e2"
    build "$t" "$e2" "$work/$t-2.log" --metadata-file "$work/$t-cached.json" || ok=0
  fi
  if [ "$ok" -eq 1 ]; then
    echo "stale-cache-check: $t: build 3, --no-cache, at epoch $e2"
    build "$t" "$e2" "$work/$t-3.log" --no-cache --metadata-file "$work/$t-clean.json" || ok=0
  fi
  if [ "$ok" -eq 1 ]; then
    cached="$(digests_of "$work/$t-cached.json")"
    if scripts/ci/record-images.sh compare "$work/$t-clean.json" "$cached"; then
      echo "stale-cache-check: $t: ok, the cached build equals the clean build"
    else
      echo "stale-cache-check: $t: FAILED, the cached build differs from the clean build at the same epoch" >&2
      ok=0
    fi
  fi
  [ "$ok" -eq 1 ] || failed+=("$t")
  echo "::endgroup::"
done

if [ "${#failed[@]}" -gt 0 ]; then
  echo "stale-cache-check FAILED: ${failed[*]}" >&2
  exit 1
fi
echo "stale-cache-check: ok (${targets[*]})"
