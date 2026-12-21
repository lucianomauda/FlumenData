#!/usr/bin/env bash
# Checks that versions.env still points at what it says, against the internet (task 1.8):
#   checksums  every artifact checksum, for both architectures (scripts/ci/check-checksums.py)
#   constraints the official Airflow constraints file named in `# source:` of images/airflow/pyproject.toml
#              is still served and still has the sha256 recorded there (written by gen-constraints.py)
#   images     every *_IMAGE digest is served by its registry, is a multi-arch index and lists
#              linux/amd64 and linux/arm64 (scripts/ci/check-image-index.py)
# Downloads a few hundred MB, so CI runs it only when versions.env or a Dockerfile changes and
# in the weekly schedule, not on every push.
#
# Usage: scripts/ci/check-pins-remote.sh [checksums] [images] [constraints]   (default: all)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker
cd "$REPO_ROOT"

check_images() {
  local dir key value failed=0
  dir="$(mktemp -d)"
  trap 'rm -rf "$dir"' RETURN
  while IFS='=' read -r key value; do
    if ! docker buildx imagetools inspect --raw "$value" >"$dir/$key.json" 2>"$dir/$key.err"; then
      echo "check-pins-remote: cannot fetch $key ($value): $(head -n 1 "$dir/$key.err")" >&2
      failed=1
    fi
  done < <(grep -E '^[A-Z][A-Z0-9_]*_IMAGE=' versions.env)
  [ "$failed" -eq 0 ] || return 1
  PY_DOCKER_ARGS="-v $dir:/idx:ro" scripts/ci/py.sh python scripts/ci/check-image-index.py /idx
}

check_constraints() {
  local url want got dir
  url="$(sed -n 's/^# source: //p' images/airflow/pyproject.toml | head -n 1)"
  want="$(sed -n 's/^# sha256 of that file: //p' images/airflow/pyproject.toml | head -n 1)"
  case "$url" in https://raw.githubusercontent.com/apache/airflow/constraints-*) ;; *)
    echo "check-pins-remote: images/airflow/pyproject.toml has no Airflow constraints '# source:' URL" >&2; return 1 ;; esac
  [ -n "$want" ] || { echo "check-pins-remote: no recorded sha256 in images/airflow/pyproject.toml" >&2; return 1; }
  dir="$(mktemp -d)"
  trap 'rm -rf "$dir"' RETURN
  curl -fsSL --retry 3 -o "$dir/constraints.txt" "$url" \
    || { echo "check-pins-remote: cannot download $url" >&2; return 1; }
  got="$(sha256sum "$dir/constraints.txt" | cut -d' ' -f1)"
  [ "$got" = "$want" ] || { echo "check-pins-remote: $url has sha256 $got, pyproject.toml records $want" >&2; return 1; }
  echo "constraints: ok ($url, sha256 $want)"
}

targets=("$@")
[ "${#targets[@]}" -gt 0 ] || targets=(checksums images constraints)
for t in "${targets[@]}"; do
  case "$t" in
    checksums) scripts/ci/py.sh python scripts/ci/check-checksums.py ;;
    images) check_images ;;
    constraints) check_constraints ;;
    *) echo "unknown target: $t" >&2; exit 2 ;;
  esac
done
