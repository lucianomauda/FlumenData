#!/usr/bin/env bash
# Shared helpers of the CI scripts (sourced, never run). Provides:
#   REPO_ROOT          absolute path of the repository
#   ver KEY            value of KEY in versions.env (parsed, never sourced)
#   require_cmd NAME   fail when a command is missing
#   build_retry, maven_mirror_args   `just build` with the Maven mirror and retries (see below)
#   run_image IMAGE_KEY [docker run options] -- [command...]
#                      run a tool image from versions.env with the repository
#                      mounted read-only at /repo (working directory /repo)
# versions.env is the only place that declares a tool version (CLAUDE.md rule 3).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
export REPO_ROOT

ver() {
  local v
  v="$(sed -n "s/^$1=//p" "$REPO_ROOT/versions.env" | head -n 1)"
  [ -n "$v" ] || { echo "versions.env: $1 is not defined" >&2; return 1; }
  printf '%s' "$v"
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || { echo "missing command: $1" >&2; exit 1; }
}

# ---------------------------------------------------------------------------------------------
# build_retry: `just build` with the Maven mirror and the retries (build-cached.sh,
# repro-check.sh and stale-cache-check.sh share it: one implementation).
#
#   build_retry [--quiet] [--start mirror|central] [--pre FUNCTION] LOG TARGETS -- JUST_BUILD_ARGS...
#     TARGETS    space-separated bake targets whose Dockerfile may declare `ARG MAVEN_REPO=`
#                (the mirror is set only on those). When none of them does, there are no Maven
#                jars in this build: every attempt is configured like a plain `just build`
#                (Maven Central's refusal list), and the source is reported as Maven Central.
#     LOG        the output of the last attempt. With --quiet it goes to LOG only; otherwise it
#                is also shown (tee).
#     --start    the source of attempt 1 (default: the mirror); for a build that must repeat the
#                configuration of the one before it.
#     --pre      the name of a shell function (it must exist) that runs before every attempt
#                (build-cached.sh empties the cache it exports into; the stale-cache probe keeps
#                the log of each attempt). The options are arguments, never read from the
#                environment, so an inherited variable cannot change the first source or run a
#                command.
#   Sets BUILD_SOURCE to "mirror" or "central" and BUILD_SOURCE_LABEL to a sentence part for logs:
#   what MAVEN_REPO of the last attempt was. It is the configuration, not proof of a download:
#   a checksum ADD that the builder already has is not fetched again, whoever the source is.
#   BUILD_RETRY_PAUSE (digits only): the first pause in seconds, doubled each time (default 30).
#
# Why the image does not depend on the source: the checksums in versions.env are the same for
# both, the Dockerfiles give the jars the epoch as their time, and the build cache keys the ADD
# on file name and checksum; MAVEN_REPO appears in the Dockerfiles only on those ADD lines and in
# the ARG of a stage with no RUN (scripts/ci/check-dockerfile-epoch.sh, rule 10, enforces it).
# A mirror that lags behind Maven Central answers 404: the next attempt (Maven Central) decides.
# Wrong bytes from both sources end the build.
# Google's mirror of Maven Central: https://storage-download.googleapis.com/maven-central/index.html
# (check-checksums.py checks that its copy of this URL is equal.)
MAVEN_MIRROR=https://maven-central.storage-download.googleapis.com/maven2

# maven_mirror_args TARGET...: fills the array MIRROR_ARGS with `--set T.args.MAVEN_REPO=<mirror>`
# for each target whose Dockerfile declares the build arg.
maven_mirror_args() {
  local t
  MIRROR_ARGS=()
  for t in "$@"; do
    if grep -q '^ARG MAVEN_REPO=' "$REPO_ROOT/images/$t/Dockerfile" 2>/dev/null; then
      MIRROR_ARGS+=(--set "$t.args.MAVEN_REPO=$MAVEN_MIRROR")
    fi
  done
}

# The free space of the root file system, for the CI annotation.
_free_space() { df -h --output=avail / 2>/dev/null | tail -n 1 | tr -d ' ' || true; }

# In GitHub Actions: the attempt, the free disk space before and after, and the failed step's
# last lines as an annotation. Reading a job log needs a login; annotations are public.
_build_report_failure() { # _build_report_failure LOG ATTEMPT ATTEMPTS FREE_BEFORE
  local text
  [ "${GITHUB_ACTIONS:-}" = true ] || return 0
  # BuildKit prints the output of the failed step between two lines of dashes, then one ERROR line.
  text="$(
    sed -n '/^------$/,/^------$/p' "$1" | tail -n 25
    grep -aE '^(ERROR|error): |No space left on device|no space left on device' "$1" | tail -n 5
    true
  )"
  text="$(printf '%s' "$text" | cut -c1-400)"
  text="attempt $2 of $3, ${SECONDS} s, free disk $4 before, $(_free_space) after
$text"
  text="${text//%/%25}"
  text="${text//$'\r'/%0D}"
  printf '::error title=just build failed::%s\n' "${text//$'\n'/%0A}"
}

build_retry() {
  local quiet=0 start=mirror pre=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --quiet) quiet=1 ;;
      --start)
        start="${2:-}"
        shift
        case "$start" in mirror | central) ;; *) echo "build_retry: --start takes mirror or central" >&2; return 2 ;; esac
        ;;
      --pre)
        pre="${2:-}"
        shift
        declare -F -- "$pre" >/dev/null || { echo "build_retry: --pre needs the name of a shell function" >&2; return 2; }
        ;;
      *) break ;;
    esac
    shift
  done
  local log="$1" targets="$2"
  shift 2
  [ "${1:-}" = "--" ] && shift
  local attempts=5 pause="${BUILD_RETRY_PAUSE:-30}"
  case "$pause" in '' | *[!0-9]*) echo "build_retry: BUILD_RETRY_PAUSE must be a number of seconds" >&2; return 2 ;; esac
  pause=$((10#$pause)) # base 10, so a leading zero (08) is not read as octal
  local -a mirror_args=() repo_args=() wrong_from=() tlist=()
  local n k rc refused retry failed problem label offset=0 free_before
  free_before="$(_free_space)"
  # shellcheck disable=SC2206 # TARGETS is a plain word list of target names
  tlist=($targets)
  maven_mirror_args ${tlist[@]+"${tlist[@]}"}
  mirror_args=(${MIRROR_ARGS[@]+"${MIRROR_ARGS[@]}"})
  [ "$start" = central ] && offset=1
  for ((n = 1; ; n++)); do
    k=$(((n + offset) % 2)) # 1: the Maven mirror, 0: Maven Central
    [ "${#mirror_args[@]}" -gt 0 ] || k=0 # no Maven jars in this build: nothing to mirror
    repo_args=() refused='429|5[0-9][0-9]'
    if [ "$k" -eq 1 ]; then
      repo_args=("${mirror_args[@]}") refused='403|404|429|5[0-9][0-9]'
      label="the Maven mirror"
      # shellcheck disable=SC2034 # read by the callers
      BUILD_SOURCE=mirror
    else
      label="Maven Central"
      # shellcheck disable=SC2034 # read by the callers
      BUILD_SOURCE=central
      [ "${#mirror_args[@]}" -gt 0 ] || label="Maven Central (no target of this build has Maven jars)"
    fi
    # shellcheck disable=SC2034 # read by the callers
    BUILD_SOURCE_LABEL="MAVEN_REPO: $label (jars already in the builder are not downloaded again)"
    echo "build_retry: attempt $n of $attempts, $BUILD_SOURCE_LABEL" >&2
    if [ -n "$pre" ]; then "$pre"; fi
    retry="(invalid|unexpected) (response )?status.* ($refused)|digest mismatch sha256:"
    retry+="|dial tcp|no such host|i/o timeout|connection reset|TLS handshake|unexpected EOF"
    rc=0
    if [ "$quiet" = 1 ]; then
      just build ${repo_args[@]+"${repo_args[@]}"} "$@" >"$log" 2>&1 || rc=$?
    else
      just build ${repo_args[@]+"${repo_args[@]}"} "$@" 2>&1 | tee "$log" || rc=$?
    fi
    [ "$rc" -ne 0 ] || return 0
    failed="$(grep -aEm 1 "^ERROR: .*($retry)" "$log" | cut -c1-300)" || true
    problem="download failed"
    case "$failed" in *"digest mismatch"*) problem="wrong bytes from $label" wrong_from[k]=1; [ "${#mirror_args[@]}" -gt 0 ] || wrong_from[1]=1 ;; esac
    if [ "$n" -ge "$attempts" ] || [ -z "$failed" ] || [ "${#wrong_from[@]}" -ge 2 ]; then
      _build_report_failure "$log" "$n" "$attempts" "$free_before"
      return "$rc"
    fi
    if [ "${GITHUB_ACTIONS:-}" = true ]; then
      echo "::warning title=$problem (attempt $n of $attempts)::MAVEN_REPO: $label: ${failed//%/%25}"
    fi
    echo "build_retry: a download failed (attempt $n of $attempts, $label), next attempt in ${pause} s" >&2
    sleep "$pause"
    pause=$((pause * 2))
  done
}

run_image() {
  local key="$1"; shift
  local -a opts=()
  while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do opts+=("$1"); shift; done
  [ "${1:-}" = "--" ] && shift
  docker run --rm --user "$(id -u):$(id -g)" \
    -v "$REPO_ROOT:/repo:ro" -w /repo \
    ${opts[@]+"${opts[@]}"} "$(ver "$key")" "$@"
}
