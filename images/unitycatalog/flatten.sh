#!/bin/bash
# Build stage helper (runs inside the pinned upstream UNITYCATALOG_IMAGE, which is Alpine with bash):
# copies the jars of the server's classpath into ONE flat directory, /out/lib, instead of the upstream's
# 296 absolute paths into a Coursier cache. The runtime does not use a wildcard: the entrypoint builds
# `-cp` from classpath.txt, in the upstream order (see below).
#
# The upstream image is a source checkout that sbt built: server/target/classpath holds the jars the
# server runs with (the server jar and, as absolute paths, its dependencies in the build cache).
# Which jars those are is therefore decided by the digest of UNITYCATALOG_IMAGE, which is the pin;
# nothing is downloaded here. Left out: the native libraries of other operating systems and of
# riscv64 (netty, tcnative, quic). Both Linux architectures are kept (netty), and the image is built
# for amd64 and arm64: the list that is checked is the one of the architecture being built.
#
# Fails if a classpath entry is not a jar or is missing, if two entries have the same file name, if
# the server jar of UNITYCATALOG_VERSION is not there, or if the PostgreSQL driver or Flyway's
# PostgreSQL support is missing (the metadata database is PostgreSQL).
set -euo pipefail

: "${UNITYCATALOG_VERSION:?}"
root=/home/unitycatalog
list="$root/server/target/classpath"
out=/out/lib

fail() { echo "flatten.sh: $*" >&2; exit 1; }

[ -f "$list" ] || fail "$list is missing"
[ -f "$root/server/target/unitycatalog-server-${UNITYCATALOG_VERSION}.jar" ] ||
  fail "unitycatalog-server-${UNITYCATALOG_VERSION}.jar is missing: the image is not ${UNITYCATALOG_VERSION}"

mkdir -p "$out"
IFS=: read -r -a entries < "$list" || true
[ "${#entries[@]}" -gt 100 ] || fail "the classpath has only ${#entries[@]} entries"

kept=0
dropped=0
for p in "${entries[@]}"; do
  case "$p" in
    /*.jar) ;;
    *) fail "classpath entry is not an absolute jar path: $p" ;;
  esac
  [ -f "$p" ] || fail "classpath entry does not exist: $p"
  b="${p##*/}"
  case "$b" in
    *-osx-* | *-macos* | *-windows-* | *-riscv64* | *-freebsd*)
      dropped=$((dropped + 1))
      continue
      ;;
  esac
  [ ! -e "$out/$b" ] || fail "two classpath entries named $b"
  cp -p "$p" "$out/$b"
  kept=$((kept + 1))
done
echo "flatten.sh: $kept jars kept, $dropped native libraries of other platforms left out"

# The committed list of this architecture (images/unitycatalog/classpath-<arch>.txt, path in
# CLASSPATH_LIST: sha256 and file name, in the order of the upstream classpath) must describe exactly
# what was copied, in the same order. A bump of UNITYCATALOG_IMAGE that changes a jar therefore fails
# here until the lists are reviewed and regenerated (scripts/uc-classpath.sh).
list_file="${CLASSPATH_LIST:?}"
[ -f "$list_file" ] || fail "$list_file (images/unitycatalog/classpath-<arch>.txt) is missing"
for p in "${entries[@]}"; do
  b="${p##*/}"
  case "$b" in *-osx-* | *-macos* | *-windows-* | *-riscv64* | *-freebsd*) continue ;; esac
  printf '%s\n' "$b"
done > /tmp/kept-names.txt
sed 's/^[0-9a-f]*  //' "$list_file" | cmp -s - /tmp/kept-names.txt ||
  fail "the jars of the classpath differ from ${list_file##*/} (names or order)"
(cd "$out" && sha256sum -c "$list_file" > /dev/null) || fail "a jar differs from the sha256 in ${list_file##*/}"
echo "flatten.sh: the $kept jars match ${list_file##*/} (names, order, sha256)"

set -- "$out"/postgresql-*.jar
[ -f "$1" ] || fail "no PostgreSQL JDBC driver on the classpath"
set -- "$out"/flyway-database-postgresql-*.jar
[ -f "$1" ] || fail "no Flyway PostgreSQL module on the classpath"
set -- "$out"/unitycatalog-server-"${UNITYCATALOG_VERSION}".jar
[ -f "$1" ] || fail "the server jar is not in the output"

# Normalize modes (the runtime user only reads) and give the directory a fixed time; the file times
# are the upstream's, which the pinned digest fixes.
chmod -R a+rX,go-w /out
touch -d "@${SOURCE_DATE_EPOCH:?}" /out /out/lib
