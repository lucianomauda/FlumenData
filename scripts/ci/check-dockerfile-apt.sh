#!/usr/bin/env bash
# Static check of the apt rule of the image Dockerfiles (plan task 1.8): every
# `apt-get update` (or `apt update`) must carry `-o APT::Update::Error-Mode=any`.
#
# Why: `apt-get update` exits 0 when the archive cannot be reached (no network, DNS or connection
# failure): it prints a warning and keeps the old lists, which in a fresh image are empty. The
# `apt-get install --only-upgrade` that follows then says "already the newest version" and
# exits 0 too, so a network fault gives an image without its security upgrades and no
# failed build. With the option any failed index download is an error (exit 100), on apt
# 2.4 (jammy), 2.6 (bookworm), 2.8 (noble) and 3.0 (trixie), the bases in use
# (docs/reference/compatibility.md, "Reproducible apt").
#
# Continued lines are joined, comment lines are skipped (also inside a continued RUN), and
# every command of a RUN is looked at (`a && apt-get update; b`). The option has to be given
# on the command line of the update itself, as `-o APT::Update::Error-Mode=any` or
# `-oAPT::Update::Error-Mode=any`, before or after the word `update`: a configuration file would
# hide it from this check. The exec form (`RUN ["apt-get", ...]`) is rejected.
#
# Usage: scripts/ci/check-dockerfile-apt.sh [Dockerfile...]
#   (default: every Dockerfile and *.Dockerfile of the repository)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

files=("$@")
if [ "${#files[@]}" -eq 0 ]; then
  mapfile -t files < <(find . \( -path ./.git -o -path ./data -o -path ./tools/ci/.venv \) -prune -o \
    \( -name Dockerfile -o -name '*.Dockerfile' \) -type f -print | sed 's|^\./||' | sort)
fi
if [ "${#files[@]}" -eq 0 ] || [ ! -e "${files[0]}" ]; then
  echo "check-dockerfile-apt: no Dockerfile found" >&2
  exit 1
fi

prog="$(cat <<'AWK'
function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t]+$/, "", s); return s }
function check(text, line,   rest, seg, tail) {
  rest = text
  if (rest ~ /["\047\/]apt(-get)?["\047][ \t]*,/) {
    printf "%s:%d: apt in the exec form is not checked here: write it in the shell form\n", file, line > "/dev/stderr"
    bad = 1
  }
  # `apt-get` or `apt`, options, then the word `update`, all inside one command (no ; & | between).
  while (match(rest, /(^|[^A-Za-z0-9_.-])apt(-get)?[ \t]+([^;&|]*[ \t])?update([ \t;&|)"\047]|$)/)) {
    seg = substr(rest, RSTART, RLENGTH)
    rest = substr(rest, RSTART + RLENGTH - 1)
    tail = rest; sub(/[;&|].*$/, "", tail)
    seg = seg tail
    nupd++
    if (seg !~ /-o[ \t]*["\047]?APT::Update::Error-Mode=any(["\047 \t;&|)]|$)/) {
      printf "%s:%d: (instruction that starts here) apt-get update without -o APT::Update::Error-Mode=any (it exits 0 when the archive cannot be reached)\n", file, line > "/dev/stderr"
      bad = 1
    }
  }
}
{
  l = $0; sub(/\r$/, "", l)
  if (cont) {
    if (l ~ /^[ \t]*#/ || l ~ /^[ \t]*$/) next
  } else if (l ~ /^[ \t]*#/ || l ~ /^[ \t]*$/) next
  if (!cont) start = NR
  t = trim(l)
  if (t ~ /\\$/) { sub(/\\$/, "", t); cur = cur " " t; cont = 1; next }
  cur = cur " " t
  check(cur, start)
  cur = ""; cont = 0
}
END {
  if (cont) check(cur, start)
  printf "%s: %d apt-get update\n", file, nupd > "/dev/stderr"
  exit bad
}
AWK
)"

rc=0 total=0
for f in "${files[@]}"; do
  out="$(awk -v file="$f" "$prog" "$f" 2>&1 >/dev/null)" || rc=1
  n="$(printf '%s\n' "$out" | sed -n 's/^.*: \([0-9][0-9]*\) apt-get update$/\1/p')"
  total=$((total + ${n:-0}))
  printf '%s\n' "$out" | grep -v ' apt-get update$' >&2 || true
done

if [ "$rc" -ne 0 ]; then
  echo "check-dockerfile-apt: add -o APT::Update::Error-Mode=any to the apt-get update above (the rule is written at the top of this script)" >&2
  exit 1
fi
echo "check-dockerfile-apt: ok (${#files[@]} Dockerfiles, $total apt-get update, all with Error-Mode=any)"
