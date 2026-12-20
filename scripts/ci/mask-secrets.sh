#!/usr/bin/env bash
# Keep the generated secrets of .env out of CI logs and artifacts.
#   mask-secrets.sh mask            emit `::add-mask::<value>` for every non-empty secret of
#                                   .env, so GitHub redacts it in the job log (run right
#                                   after `just init`)
#   mask-secrets.sh redact DIR      replace every secret value found in the files under DIR
#                                   with ***, because uploaded artifacts are NOT masked
# The secret keys are the ones scripts/gen-secrets.sh generates ("KEY:generator" entries),
# so a new generated secret is covered without touching this script.
#
# Usage: scripts/ci/mask-secrets.sh mask | redact DIR
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cd "$REPO_ROOT"

[ -f .env ] || { echo "mask-secrets: .env not found" >&2; exit 1; }
mapfile -t keys < <(sed -n 's/^[[:space:]]*"\([A-Z][A-Z0-9_]*\):[a-z0-9]*".*/\1/p' scripts/gen-secrets.sh)
[ "${#keys[@]}" -gt 0 ] || { echo "mask-secrets: no secret key found in scripts/gen-secrets.sh" >&2; exit 1; }

values=()
for k in "${keys[@]}"; do
  v="$(sed -n "s/^${k}=//p" .env | tail -n 1)"
  [ -z "$v" ] || values+=("$v")
done

case "${1:-}" in
  mask)
    for v in "${values[@]}"; do echo "::add-mask::$v"; done
    echo "mask-secrets: ${#values[@]} secret value(s) masked"
    ;;
  redact)
    dir="${2:?directory}"
    # One process that gets the values through its environment (newline-separated), never on a command line:
    # /proc/<pid>/cmdline of grep or sed would show them to every local user on a shared host. The directory is
    # an argument (not a secret). Files are rewritten in place only when they hold a value; symlinks are not followed.
    n="$(FD_REDACT_VALUES="$(printf '%s\n' ${values[@]+"${values[@]}"})" python3 -I -c '
import os, sys
vals = [v.encode() for v in os.environ.get("FD_REDACT_VALUES", "").split("\n") if v]
count = 0
for root, _dirs, files in os.walk(sys.argv[1]):
    for name in files:
        path = os.path.join(root, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        new = data
        for v in vals:
            if v in new:
                new = new.replace(v, b"***")
                count += 1
        if new != data:
            with open(path, "r+b") as fh:
                fh.write(new)
                fh.truncate()
print(count)
' "$dir")"
    echo "mask-secrets: redacted ${#values[@]} secret value(s) in $n file occurrence(s) under $dir"
    ;;
  *) echo "usage: $0 mask | redact DIR" >&2; exit 2 ;;
esac
