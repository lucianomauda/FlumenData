#!/usr/bin/env bash
# Maintainer / version-researcher tool (like the other scripts/ci/ helpers; there is no `just` recipe for it).
#
# Regenerates BOTH lists of the Unity Catalog image, images/unitycatalog/classpath-amd64.txt and
# classpath-arm64.txt: the sha256 and file name of every jar of the server's classpath, in the order of the
# upstream image's server/target/classpath, without the native libraries of other platforms (the same filter
# as images/unitycatalog/flatten.sh). The two lists differ in one jar (the brotli4j native library of the
# platform), which is why there is one list per architecture; the image build picks one by TARGETARCH.
#
# Run it after a change of UNITYCATALOG_IMAGE in versions.env, and review the diff: it shows which jars the
# bump changed. It does not depend on the architecture of the machine and needs no emulation: for each
# platform it creates (never starts) a container of the pinned image, `docker create --platform linux/<arch>`,
# and copies the jars out with `docker cp`. The first run pulls the image of each platform (the pin is the
# digest of the multi-platform index, so both are fixed by versions.env). It creates containers: when other
# work shares the Docker host, run it under the same lock as the builds.
#
# Usage: scripts/uc-classpath.sh            writes images/unitycatalog/classpath-{amd64,arm64}.txt
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

image="$(sed -n 's/^UNITYCATALOG_IMAGE=//p' versions.env)"
[ -n "$image" ] || { echo "uc-classpath: UNITYCATALOG_IMAGE is not in versions.env" >&2; exit 1; }

work="$(mktemp -d)"
cid=""
cleanup() {
  [ -z "$cid" ] || docker rm -f "$cid" > /dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

for arch in amd64 arm64; do
  echo "uc-classpath: linux/$arch"
  cid="$(docker create --platform "linux/$arch" --network none "$image")"
  rm -rf "${work:?}/jars" && mkdir "$work/jars"
  docker cp "$cid:/home/unitycatalog/server/target/classpath" "$work/classpath"
  : > "$work/list.new"
  # The classpath file is one line of absolute paths separated by colons, with no final newline.
  tr ':' '\n' < "$work/classpath" | while IFS= read -r p || [ -n "$p" ]; do
    [ -n "$p" ] || continue
    name="${p##*/}"
    case "$name" in *-osx-* | *-macos* | *-windows-* | *-riscv64* | *-freebsd*) continue ;; esac
    docker cp -L "$cid:$p" "$work/jars/$name"
    printf '%s  %s\n' "$(sha256sum "$work/jars/$name" | cut -d' ' -f1)" "$name"
  done > "$work/list.new"
  docker rm -f "$cid" > /dev/null
  cid=""

  # Format check before the committed file is replaced.
  lines="$(wc -l < "$work/list.new")"
  [ "$lines" -gt 100 ] || { echo "uc-classpath: only $lines jars for $arch" >&2; exit 1; }
  if grep -qvE '^[0-9a-f]{64}  [^/ ]+\.jar$' "$work/list.new"; then
    echo "uc-classpath: a line of the $arch list is not '<sha256>  <jar name>'" >&2
    exit 1
  fi
  [ "$(cut -d' ' -f3 "$work/list.new" | sort | uniq -d | wc -l)" -eq 0 ] ||
    { echo "uc-classpath: two jars with the same name for $arch" >&2; exit 1; }
  mv "$work/list.new" "images/unitycatalog/classpath-$arch.txt"
  echo "uc-classpath: $lines jars written to images/unitycatalog/classpath-$arch.txt"
done
