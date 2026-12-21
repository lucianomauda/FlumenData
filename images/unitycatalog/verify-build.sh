#!/bin/sh
# Build-time checks of the Unity Catalog image (run by the Dockerfile as root, before the runtime
# user takes over; the unprivileged checks run as that user through `su`-less file tests).
# Required: UNITYCATALOG_VERSION, RUNTIME_UID.
# Fails when the server jar is not the pinned version, when anything the runtime user could write
# is under /opt/unitycatalog or /usr/local/bin, when a setuid binary exists, or when the runtime
# user has a privileged group.
set -eu

: "${UNITYCATALOG_VERSION:?}" "${RUNTIME_UID:?}"
fail() { echo "verify-build.sh: $*" >&2; exit 1; }

[ -f "/opt/unitycatalog/lib/unitycatalog-server-${UNITYCATALOG_VERSION}.jar" ] ||
  fail "unitycatalog-server-${UNITYCATALOG_VERSION}.jar is not in /opt/unitycatalog/lib"
set -- /opt/unitycatalog/lib/unitycatalog-server-*.jar
[ "$#" -eq 1 ] || fail "more than one server jar in /opt/unitycatalog/lib"
echo "ok: server ${UNITYCATALOG_VERSION}"

n="$(find /opt/unitycatalog/lib -name '*.jar' | wc -l)"
[ "$n" -gt 100 ] || fail "only $n jars in /opt/unitycatalog/lib"
echo "ok: $n jars"

# classpath.txt (sha256 and name, in classpath order) lists exactly the jars of lib/, and each matches.
list=/opt/unitycatalog/classpath.txt
[ -f "$list" ] || fail "$list is missing"
sed 's/^[0-9a-f]*  //' "$list" | sort > /tmp/listed.txt
find /opt/unitycatalog/lib -type f -printf '%f\n' | sort > /tmp/present.txt
cmp -s /tmp/listed.txt /tmp/present.txt || fail "classpath.txt does not list exactly the files of /opt/unitycatalog/lib"
(cd /opt/unitycatalog/lib && sha256sum -c "$list" > /dev/null) || fail "a jar differs from classpath.txt"
rm -f /tmp/listed.txt /tmp/present.txt
echo "ok: classpath.txt lists exactly the $n jars, with their sha256"

# Every file of the server is owned by root and not writable by the runtime user.
bad="$(find /opt/unitycatalog /usr/local/bin/uc-entrypoint /usr/local/bin/uc-healthcheck /usr/local/bin/uc-bootstrap \
  \( ! -user 0 -o -perm /022 \) 2>/dev/null | head -n 5)"
[ -z "$bad" ] || fail "not root-owned or writable by others: $bad"
echo "ok: the server tree is root-owned and read-only for the runtime user"

[ "$(id -u uc)" = "$RUNTIME_UID" ] || fail "user uc is not uid $RUNTIME_UID"
[ "$(id -G uc)" = "$RUNTIME_UID" ] || fail "user uc has supplementary groups: $(id -G uc)"
setuid="$(find / -xdev -perm /6000 -type f 2>/dev/null | head -n 3)"
[ -z "$setuid" ] || fail "setuid/setgid binaries remain: $setuid"
echo "ok: runtime user uc ($RUNTIME_UID), no setuid binaries"
