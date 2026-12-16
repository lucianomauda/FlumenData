#!/usr/bin/env bash
# Run a test command; when it fails in GitHub Actions, publish what failed as an annotation.
# Reading a job log needs a login, an annotation does not, so a failure can be read without one.
# The text is pytest's own short summary (the FAILED and ERROR lines of `-ra`) and the lines of
# check-hms-log.sh; when there is neither (a notebook, a check before pytest), the last lines of
# the output. Run it inside `measure-memory.sh run --`, not around it: that script prints its table
# after the command, and the table would then be the last lines.
#
# Secrets: the runner masks the values that `mask-secrets.sh mask` registered in annotations too, but
# not a value that the cut below splits. So the copy of the output is redacted first, and nothing is
# published when that fails.
#
# Usage: scripts/ci/annotate-tests.sh COMMAND...   (the exit status is the command's)
set -euo pipefail
[ "$#" -gt 0 ] || { echo "usage: $0 COMMAND..." >&2; exit 2; }
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dir="$(mktemp -d)"
log="$dir/output"
trap 'rm -rf "$dir"' EXIT

set +e
"$@" 2>&1 | tee "$log"
rc="${PIPESTATUS[0]}" # the command's status, also when tee fails
set -e

if [ "$rc" -ne 0 ] && [ "${GITHUB_ACTIONS:-}" = true ]; then
  # The newline first: output that ended in the middle of a line would hide the command.
  if ! "$here/mask-secrets.sh" redact "$dir" >/dev/null; then
    printf '\n::error title=tests failed (exit status %s)::the output could not be redacted, so it is not shown here\n' "$rc"
    exit "$rc"
  fi
  # Colour codes and carriage returns would hide the start of a line.
  plain="$(sed -E 's/\x1b\[[0-9;]*[A-Za-z]//g; s/\r$//' "$log")"
  text="$(grep -aE '^(FAILED|ERROR) |^check-hms-log: .*(line\(s\) with|nothing to check)' <<<"$plain" | head -n 20 || true)"
  [ -n "$text" ] || text="$(tail -n 15 <<<"$plain")"
  [ -n "$text" ] || text="the command printed nothing"
  text="$(cut -c1-400 <<<"$text")"
  text="${text//%/%25}"
  text="${text//$'\r'/%0D}"
  printf '\n::error title=tests failed (exit status %s)::%s\n' "$rc" "${text//$'\n'/%0A}"
fi
exit "$rc"
