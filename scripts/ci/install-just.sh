#!/usr/bin/env bash
# Install the pinned `just` (JUST_VERSION, JUST_SHA256_* of versions.env) into a
# directory without root, verifying the release tarball's sha256 before extracting;
# the same release and checksums scripts/bootstrap-host.sh uses. In GitHub Actions
# the directory is added to PATH.
#
# Usage: scripts/ci/install-just.sh [directory]   (default: $RUNNER_TEMP/bin or ~/.local/bin)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd curl
require_cmd sha256sum

dest="${1:-${RUNNER_TEMP:+$RUNNER_TEMP/bin}}"
dest="${dest:-$HOME/.local/bin}"
version="$(ver JUST_VERSION)"
case "$(uname -m)" in
  x86_64) target=x86_64-unknown-linux-musl; sha="$(ver JUST_SHA256_X86_64)" ;;
  aarch64 | arm64) target=aarch64-unknown-linux-musl; sha="$(ver JUST_SHA256_AARCH64)" ;;
  *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
asset="just-${version}-${target}.tar.gz"
curl --fail --silent --show-error --location --retry 3 --proto '=https' --proto-redir '=https' --tlsv1.2 \
  --output "$work/$asset" "https://github.com/casey/just/releases/download/${version}/${asset}"
printf '%s  %s\n' "$sha" "$work/$asset" | sha256sum --check --strict --quiet -
tar -xzf "$work/$asset" -C "$work" --no-same-owner just
mkdir -p "$dest"
install -m 0755 "$work/just" "$dest/just"
[ "$("$dest/just" --version | awk '{ print $2 }')" = "$version" ] || { echo "just reports another version" >&2; exit 1; }
echo "just $version installed in $dest"
if [ -n "${GITHUB_PATH:-}" ]; then echo "$dest" >>"$GITHUB_PATH"; fi
