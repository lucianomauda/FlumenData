#!/usr/bin/env bash
# Memory of the running stack, per service, in MiB.
#
#   measure-memory.sh snapshot            one reading now ("idle" when the stack has settled)
#   measure-memory.sh run [-i SECONDS] -- COMMAND...
#                                         sample while COMMAND runs (default every 2 s) and print,
#                                         per service: the reading before the command (idle), the
#                                         highest sampled reading while it ran (peak), the kernel's
#                                         high-water mark since the container started (cgroup), the
#                                         swap in use, and the limit. The command's exit status is
#                                         the script's. A container the command starts (the tests
#                                         container) is sampled too.
#
# "usage" is what `docker stats` reports: the cgroup's memory without the inactive page cache,
# the figure the OOM killer works with. The cgroup high-water mark (memory.peak) also counts page
# cache, so it is an upper bound, and it covers the container's whole life including its start-up.
# Sampling can miss a spike shorter than the interval; the cgroup mark cannot. A service whose
# usage sits at its limit with swap in use may be under memory pressure, even though nothing was
# killed. The usage still counts the active page cache, so compare "anon" and "file" in the cgroup's
# memory.stat before raising a limit.
#
# The last columns make a kill observable: "restarts" (Docker's RestartCount), "oom" (1 when
# Docker marks the container OOMKilled, plus the kernel's oom_kill count from the cgroup's
# memory.events, which also sees a killed child process), and "flag", NEAR LIMIT when the highest
# sampled usage is at least 90% of the limit. Anything flagged, restarted or killed is also listed
# under the table (ATTENTION lines); the exit status is not changed by it.
#
# `run` also samples the host: the HOST line has the highest sampled memory in use (MemTotal minus
# MemAvailable: everything on the machine, without the cache it can give back) and the highest swap
# in use. In GitHub Actions that line and the ATTENTION lines are annotations too, because a job
# summary needs a login to read and an annotation does not.
#
# Used to size the limits in compose (docs/roadmap/v2-plan.md, 4.1) and by the CI stack job.
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

cgroup_dir() { # container id -> its cgroup directory, or nothing
  local d
  for d in "/sys/fs/cgroup/system.slice/docker-$1.scope" "/sys/fs/cgroup/docker/$1"; do
    if [ -d "$d" ]; then echo "$d"; return; fi
  done
}

cgroup_oom_kills() { # container id -> oom_kill count of memory.events, or "-"
  local d
  d="$(cgroup_dir "$1")"
  if [ -n "$d" ] && [ -r "$d/memory.events" ]; then awk '$1 == "oom_kill" { print $2; f = 1 } END { if (!f) print 0 }' "$d/memory.events"; else echo "-"; fi
}

cgroup_value() { # container id, file name -> bytes, or "-"
  local d
  d="$(cgroup_dir "$1")"
  if [ -n "$d" ] && [ -r "$d/$2" ]; then cat "$d/$2"; else echo "-"; fi
}

# "service id limit_bytes" per RUNNING container of the compose project (all profiles). A
# container that disappears between the listing and the inspection (a --rm run) is skipped.
containers() {
  local id
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}} {{.Id}} {{.HostConfig.Memory}} {{.State.Running}}' "$id" 2>/dev/null || true
  done < <(docker compose --profile '*' ps -a -q 2>/dev/null) | awk '$4 == "true" { print $1, $2, $3 }'
}

# One `docker stats` reading as "service bytes" lines (units converted); empty if the
# containers vanished while it ran.
reading() {
  local ids=() svc id _lim
  declare -A name_of=()
  while read -r svc id _lim; do ids+=("$id"); name_of[$id]="$svc"; done < <(containers)
  [ "${#ids[@]}" -gt 0 ] || return 0
  { docker stats --no-stream --no-trunc --format '{{.ID}} {{.MemUsage}}' "${ids[@]}" 2>/dev/null || true; } \
    | while read -r id usage _; do printf '%s %s\n' "${name_of[$id]:-?}" "$usage"; done \
    | awk '{
      v = $2; u = v; gsub(/[0-9.]/, "", u); sub(/[A-Za-z]+$/, "", v)
      m = (u == "KiB" ? 1024 : u == "MiB" ? 1048576 : u == "GiB" ? 1073741824 : u == "kB" ? 1000 : u == "MB" ? 1000000 : u == "GB" ? 1000000000 : 1)
      printf "%s %d\n", $1, v * m
    }'
}

# $1 idle file, $2 sampled peaks file. Rows come from the running containers; a service that
# only appears in the samples (a one-off container that has already exited) is added without limit.
print_table() {
  local svc id lim
  containers | sort | while read -r svc id lim; do
    printf '%s %s %s %s %s %s\n' "$svc" "$lim" "$(cgroup_value "$id" memory.peak)" "$(cgroup_value "$id" memory.swap.current)" \
      "$(docker inspect -f '{{.RestartCount}} {{if .State.OOMKilled}}1{{else}}0{{end}}' "$id" 2>/dev/null || echo '- -')" \
      "$(cgroup_oom_kills "$id")"
  done >"$tmp/meta"
  awk -v idlef="$1" -v peakf="$2" '
    function mib(v) { return (v == "-" || v == "" ? "-" : sprintf("%d", v / 1048576)) }
    BEGIN {
      peak["-"] = 0; seen["-"] = 1; idle["-"] = 0  # real arrays even when a file is empty
      while ((getline l < idlef) > 0) { split(l, a, " "); idle[a[1]] = a[2] }
      while ((getline l < peakf) > 0) { split(l, a, " "); if (a[2] + 0 > peak[a[1]] + 0) peak[a[1]] = a[2] }
      printf "%-16s %10s %10s %12s %9s %10s %9s %5s  %s\n", "service", "idle MiB", "peak MiB", "cgroup MiB", "swap MiB", "limit MiB", "restarts", "oom", "flag"
    }
    {
      seen[$1] = 1
      oom = ($6 == "-" && $7 == "-") ? "-" : ($6 + $7)
      flag = ""
      if ($2 > 0 && peak[$1] + 0 >= 0.9 * $2) flag = "NEAR LIMIT"
      printf "%-16s %10s %10s %12s %9s %10s %9s %5s  %s\n", $1, (idle[$1] == "" ? "-" : mib(idle[$1])), mib(peak[$1]), mib($3), mib($4), ($2 == 0 ? "-" : mib($2)), $5, oom, flag
      if (flag != "") attn[++na] = $1 ": sampled peak " mib(peak[$1]) " MiB is at least 90% of the " mib($2) " MiB limit"
      if ($5 + 0 > 0) attn[++na] = $1 ": restarted " $5 " time(s)"
      if (oom + 0 > 0) attn[++na] = $1 ": OOM kill recorded (OOMKilled=" $6 ", memory.events oom_kill=" $7 ")"
      iv = idle[$1] + 0; pv = peak[$1] + 0
      ti += iv; tp += (pv > 0 ? pv : iv)
    }
    END {
      for (s in peak) if (s != "-" && !(s in seen)) { printf "%-16s %10s %10s %12s %9s %10s %9s %5s\n", s, "-", mib(peak[s]), "-", "-", "-", "-", "-"; tp += peak[s] }
      printf "%-16s %10d %10d   (peak = sum of the per-service peaks)\n", "TOTAL", ti / 1048576, tp / 1048576
      for (i = 1; i <= na; i++) print "ATTENTION " attn[i]
    }' "$tmp/meta"
}

# "total used swap" of the host, in KiB.
host_reading() {
  awk '{ v[$1] = $2 } END { print v["MemTotal:"], v["MemTotal:"] - v["MemAvailable:"], v["SwapTotal:"] - v["SwapFree:"] }' /proc/meminfo
}

# $1 file of host readings, the first one taken before the command.
print_host() {
  awk '
    NR == 1 { u0 = $2; s0 = $3 }
    { if ($2 > u) u = $2; if ($3 > s) s = $3; t = $1 }
    END { printf "HOST: highest sampled use %d of %d MiB (%d before), highest sampled swap %d MiB (%d before)\n", u / 1024, t / 1024, u0 / 1024, s / 1024, s0 / 1024 }' "$1"
}

# $1 title, $2 table file
annotate() {
  local line
  [ "${GITHUB_ACTIONS:-}" = true ] || return 0
  while IFS= read -r line; do
    case "$line" in
      ATTENTION*) printf '::warning title=memory during %s::%s\n' "$1" "${line//%/%25}" ;;
      HOST*) printf '::notice title=memory during %s::%s\n' "$1" "${line//%/%25}" ;;
    esac
  done <"$2"
}

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

case "${1:-}" in
  snapshot)
    reading >"$tmp/idle"
    : >"$tmp/peak"
    print_table "$tmp/idle" "$tmp/peak" | tee "$tmp/table"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      { printf '### Memory at rest\n\n```\n'; cat "$tmp/table"; printf '```\n'; } >>"$GITHUB_STEP_SUMMARY"
    fi
    ;;
  run)
    shift
    interval=2
    if [ "${1:-}" = "-i" ]; then interval="$2"; shift 2; fi
    [ "${1:-}" = "--" ] || { echo "usage: measure-memory.sh run [-i SECONDS] -- COMMAND..." >&2; exit 2; }
    shift
    reading >"$tmp/idle"
    : >"$tmp/peak"
    host_reading >"$tmp/host"
    ( while :; do reading >>"$tmp/peak" || true; host_reading >>"$tmp/host"; sleep "$interval"; done ) &
    sampler=$!
    rc=0
    "$@" || rc=$?
    kill "$sampler" 2>/dev/null || true
    wait "$sampler" 2>/dev/null || true
    reading >>"$tmp/peak"
    host_reading >>"$tmp/host"
    { print_table "$tmp/idle" "$tmp/peak"; print_host "$tmp/host"; } | tee "$tmp/table"
    annotate "${MEASURE_TITLE:-$*}" "$tmp/table"
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      { printf '### Memory during: %s\n\n```\n' "${MEASURE_TITLE:-$*}"; cat "$tmp/table"; printf '```\n'; } >>"$GITHUB_STEP_SUMMARY"
    fi
    exit "$rc"
    ;;
  *)
    echo "usage: measure-memory.sh snapshot | run [-i SECONDS] -- COMMAND..." >&2
    exit 2
    ;;
esac
