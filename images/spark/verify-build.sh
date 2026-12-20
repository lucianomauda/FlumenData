#!/bin/sh
# Build-time consistency checks for the Spark image (run by the Dockerfile).
# Inputs (environment): SPARK_VERSION SCALA_BINARY_VERSION PYTHON_VERSION
# HADOOP_VERSION HADOOP_AWS_VERSION HIVE_VERSION SPARK_HIVE_METASTORE_SHIM
# DELTA_VERSION DELTA_SPARK_ARTIFACT RUNTIME_UID UV_LOCK. Optional: SPARK_CONF (default
# /opt/spark/conf/spark-defaults.conf). Any mismatch fails the build.
set -eu

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

: "${SPARK_VERSION:?}" "${SCALA_BINARY_VERSION:?}" "${PYTHON_VERSION:?}" "${HADOOP_VERSION:?}"
: "${HADOOP_AWS_VERSION:?}" "${HIVE_VERSION:?}" "${SPARK_HIVE_METASTORE_SHIM:?}"
: "${DELTA_VERSION:?}" "${DELTA_SPARK_ARTIFACT:?}" "${RUNTIME_UID:?}" "${UV_LOCK:?}"
SPARK_CONF=${SPARK_CONF:-/opt/spark/conf/spark-defaults.conf}

# 1. hadoop-aws == Hadoop bundled with Spark == HADOOP_VERSION.
set -- /opt/spark/jars/hadoop-client-api-*.jar
[ "$#" -eq 1 ] && [ -f "$1" ] || fail "expected exactly one hadoop-client-api jar, found: $*"
bundled=${1##*/hadoop-client-api-}
bundled=${bundled%.jar}
[ "$bundled" = "$HADOOP_VERSION" ] ||
    fail "Hadoop bundled with Spark is $bundled but HADOOP_VERSION is $HADOOP_VERSION"
[ "$bundled" = "$HADOOP_AWS_VERSION" ] ||
    fail "Hadoop bundled with Spark is $bundled but hadoop-aws is $HADOOP_AWS_VERSION (they must be equal)"
[ -f "/opt/spark/jars/hadoop-aws-$bundled.jar" ] || fail "hadoop-aws-$bundled.jar is missing"
echo "ok: hadoop-aws $HADOOP_AWS_VERSION == bundled Hadoop $bundled"

# 2. The only Python is CPython PYTHON_VERSION; no other interpreter anywhere.
actual=$(/opt/python/bin/python -c 'import platform; print(platform.python_version())')
want_minor=${PYTHON_VERSION%.*}
actual_minor=${actual%.*}
[ "$actual_minor" = "$want_minor" ] ||
    fail "Python minor is $actual_minor but PYTHON_VERSION is $PYTHON_VERSION"
[ "$actual" = "$PYTHON_VERSION" ] || fail "Python is $actual but PYTHON_VERSION is $PYTHON_VERSION"
others=$(find / -xdev -path /opt/python -prune -o -path /proc -prune -o \
    \( -name python -o -name 'python[0-9]*' \) \( -type f -o -type l \) -print)
[ -z "$others" ] || fail "another Python interpreter exists: $others"
echo "ok: Python $actual is the only interpreter"

# 3. PySpark shipped in the image and the locked pyspark-client equal SPARK_VERSION.
shipped=$(sed -n "s/^__version__[^=]*= *[\"']\([^\"']*\)[\"'].*/\1/p" /opt/spark/python/pyspark/version.py)
[ "$shipped" = "$SPARK_VERSION" ] || fail "pyspark in /opt/spark/python is '$shipped' but SPARK_VERSION is $SPARK_VERSION"
locked=$(/opt/python/bin/python -B -I -c '
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    lock = tomllib.load(f)
print(",".join(p["version"] for p in lock["package"] if p["name"] == "pyspark-client"))
' "$UV_LOCK")
[ "$locked" = "$SPARK_VERSION" ] || fail "uv.lock pins pyspark-client '$locked' but SPARK_VERSION is $SPARK_VERSION"
echo "ok: pyspark $shipped, locked pyspark-client $locked"

# 4. Scala suffix and Delta artifact agree with the Spark in the image.
spark_minor=${SPARK_VERSION%.*}
[ "$DELTA_SPARK_ARTIFACT" = "delta-spark_${spark_minor}_${SCALA_BINARY_VERSION}" ] ||
    fail "DELTA_SPARK_ARTIFACT is $DELTA_SPARK_ARTIFACT, expected delta-spark_${spark_minor}_${SCALA_BINARY_VERSION}"
[ -f "/opt/spark/jars/spark-core_${SCALA_BINARY_VERSION}-${SPARK_VERSION}.jar" ] ||
    fail "/opt/spark/jars/spark-core_${SCALA_BINARY_VERSION}-${SPARK_VERSION}.jar is missing (Scala suffix or Spark version differ from the base image)"
[ -f "/opt/spark/jars/${DELTA_SPARK_ARTIFACT}-${DELTA_VERSION}.jar" ] ||
    fail "${DELTA_SPARK_ARTIFACT}-${DELTA_VERSION}.jar is missing"
echo "ok: Spark ${SPARK_VERSION} (Scala ${SCALA_BINARY_VERSION}) with ${DELTA_SPARK_ARTIFACT} ${DELTA_VERSION}"

# 4b. Unity Catalog connector (inert unless a session declares a catalog with it): the artifact
#     suffix is this Spark's minor and Scala version, and the UC client and hadoop jars that
#     Delta needs ARE the ones the connector needs (same version, same sha256: one set of files).
: "${UNITYCATALOG_VERSION:?}" "${UNITYCATALOG_SPARK_ARTIFACT:?}" "${DELTA_UNITYCATALOG_VERSION:?}"
: "${UNITYCATALOG_CLIENT_SHA256:?}" "${UNITYCATALOG_HADOOP_SHA256:?}"
: "${DELTA_UNITYCATALOG_CLIENT_SHA256:?}" "${DELTA_UNITYCATALOG_HADOOP_SHA256:?}"
[ "$UNITYCATALOG_SPARK_ARTIFACT" = "unitycatalog-spark_${spark_minor}_${SCALA_BINARY_VERSION}" ] ||
    fail "UNITYCATALOG_SPARK_ARTIFACT is $UNITYCATALOG_SPARK_ARTIFACT, expected unitycatalog-spark_${spark_minor}_${SCALA_BINARY_VERSION}"
[ "$DELTA_UNITYCATALOG_VERSION" = "$UNITYCATALOG_VERSION" ] ||
    fail "Delta needs Unity Catalog $DELTA_UNITYCATALOG_VERSION but the connector is $UNITYCATALOG_VERSION"
[ "$DELTA_UNITYCATALOG_CLIENT_SHA256" = "$UNITYCATALOG_CLIENT_SHA256" ] &&
[ "$DELTA_UNITYCATALOG_HADOOP_SHA256" = "$UNITYCATALOG_HADOOP_SHA256" ] ||
    fail "the Unity Catalog client/hadoop jars of Delta and of the connector are not the same files"
for j in unitycatalog-client unitycatalog-hadoop "$UNITYCATALOG_SPARK_ARTIFACT"; do
    [ -f "/opt/spark/jars/${j}-${UNITYCATALOG_VERSION}.jar" ] || fail "${j}-${UNITYCATALOG_VERSION}.jar is missing"
done
echo "ok: Unity Catalog connector ${UNITYCATALOG_SPARK_ARTIFACT} ${UNITYCATALOG_VERSION}"

# 5. Hive Metastore client: jars of HIVE_VERSION, shim supported by this Spark,
#    shim configured in spark-defaults.conf, and the shim major equals the Hive major.
[ "${HIVE_VERSION%%.*}" = "${SPARK_HIVE_METASTORE_SHIM%%.*}" ] ||
    fail "Hive major ${HIVE_VERSION%%.*} differs from the shim major ${SPARK_HIVE_METASTORE_SHIM%%.*}"
[ -f "/opt/hive-metastore-client/hive-metastore-${HIVE_VERSION}.jar" ] ||
    fail "/opt/hive-metastore-client has no hive-metastore-$HIVE_VERSION.jar"
configured=$(awk '$1 == "spark.sql.hive.metastore.version" { print $2 }' "$SPARK_CONF")
[ "$configured" = "$SPARK_HIVE_METASTORE_SHIM" ] ||
    fail "$SPARK_CONF sets spark.sql.hive.metastore.version '$configured' but SPARK_HIVE_METASTORE_SHIM is $SPARK_HIVE_METASTORE_SHIM"
shim_class="org/apache/spark/sql/hive/client/Shim_v$(echo "$SPARK_HIVE_METASTORE_SHIM" | tr . _).class"
/opt/python/bin/python -B -I -c '
import sys, zipfile
jar, cls = sys.argv[1], sys.argv[2]
sys.exit(0 if cls in zipfile.ZipFile(jar).namelist() else 1)
' "/opt/spark/jars/spark-hive_${SCALA_BINARY_VERSION}-${SPARK_VERSION}.jar" "$shim_class" ||
    fail "$shim_class is not in spark-hive_${SCALA_BINARY_VERSION}-${SPARK_VERSION}.jar: this Spark has no shim $SPARK_HIVE_METASTORE_SHIM"
echo "ok: Hive client jars $HIVE_VERSION through shim $SPARK_HIVE_METASTORE_SHIM"

# 6. The locked executor libraries import with the interpreter.
/opt/python/bin/python -B -I -c 'import numpy, pandas, pyarrow, grpc, google.protobuf; print("ok: numpy", numpy.__version__, "pandas", pandas.__version__, "pyarrow", pyarrow.__version__)'

# 6b. Interpreter runs during the build must leave no bytecode behind: the only .pyc
#     files are the ones compiled deliberately into site-packages (reproducibility).
stray=$(find /opt/python -name '*.pyc' -not -path '*/site-packages/*' | head -n 3)
[ -z "$stray" ] || fail "stray .pyc outside site-packages: $stray"
echo "ok: no stray .pyc outside site-packages"

# 7. Runtime user and writability. The user that runs Spark must not be able to
#    change Spark, Python, the metastore client jars or the entrypoint scripts,
#    must hold no privileged group, and no setuid/setgid file may exist.
[ "$RUNTIME_UID" != 0 ] && [ "$RUNTIME_UID" != 185 ] || fail "RUNTIME_UID $RUNTIME_UID is root or the owner of /opt/spark"
entry=$(getent passwd "$RUNTIME_UID") || fail "no user with uid $RUNTIME_UID"
user=${entry%%:*}
shell=${entry##*:}
[ "$shell" = /usr/sbin/nologin ] || fail "user $user has shell $shell, expected /usr/sbin/nologin"
for g in $(id -G "$user"); do
    [ "$g" != 0 ] && [ "$g" != 185 ] || fail "user $user is in group $g"
done
[ "$(id -G "$user")" = "$(id -g "$user")" ] || fail "user $user has supplementary groups: $(id -G "$user")"
loose=$(find /opt/spark /opt/python /opt/hive-metastore-client /opt/entrypoint.sh /opt/decom.sh ! -type l -perm /022 ! -path '/opt/spark/work-dir*' -print)
[ -z "$loose" ] || fail "group- or world-writable files outside work-dir: $loose"
setid=$(find / -xdev -perm /6000 -type f -print)
[ -z "$setid" ] || fail "setuid/setgid files exist: $setid"
writable=$(setpriv --reuid="$RUNTIME_UID" --regid="$RUNTIME_UID" --clear-groups find / \( -path /opt/spark/work-dir -o -path /tmp -o -path /var/tmp -o -path /run -o -path /var/lock -o -path /dev -o -path /proc -o -path /sys \) -prune -o ! -type l -writable -print 2>/dev/null || true)
[ -z "$writable" ] || fail "writable by uid $RUNTIME_UID outside work-dir and the temporary directories: $writable"
echo "ok: runtime user $user ($RUNTIME_UID) owns nothing but work-dir, has no privileged group, nothing else is writable, no setuid files"

# 8. The Hadoop identity is pinned (the compose services must not override it).
[ "${HADOOP_USER_NAME:-}" = spark ] || fail "HADOOP_USER_NAME is '${HADOOP_USER_NAME:-}', expected spark"
echo "ok: HADOOP_USER_NAME=spark"

# 9. The compose healthchecks need curl with HTTP/2 (the Spark Connect check speaks
#    gRPC through `curl --http2-prior-knowledge`).
command -v curl >/dev/null || fail "curl is missing (the compose healthchecks need it)"
curl -V | grep -qw HTTP2 || fail "curl has no HTTP2 support (the Spark Connect healthcheck needs it)"
echo "ok: curl with HTTP2"

# 10. No runtime dependency resolution in the baked configuration (rule 2).
bad=$(grep -E '^[[:space:]]*(spark\.jars\.packages|spark\.jars\.repositories|spark\.jars\.ivy|spark\.jars\.ivySettings)[[:space:]]|^[[:space:]]*spark\.sql\.hive\.metastore\.jars[[:space:]]+maven' "$SPARK_CONF" || true)
[ -z "$bad" ] || fail "$SPARK_CONF resolves dependencies at runtime: $bad"
echo "ok: no spark.jars.packages / repositories / metastore.jars=maven in $SPARK_CONF"
