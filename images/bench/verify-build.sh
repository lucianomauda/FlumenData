#!/bin/sh
# Build-time consistency checks for the engine-lab image (run by the Dockerfile).
# Inputs (environment): SPARK_VERSION PYTHON_VERSION HADOOP_VERSION HADOOP_AWS_VERSION AWS_SDK_BUNDLE_VERSION
# ANALYTICS_ACCELERATOR_S3_VERSION DUCKDB_VERSION RUNTIME_UID UV_LOCK. Any mismatch fails the build.
set -eu

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

: "${SPARK_VERSION:?}" "${PYTHON_VERSION:?}" "${HADOOP_VERSION:?}" "${HADOOP_AWS_VERSION:?}"
: "${DUCKDB_VERSION:?}" "${RUNTIME_UID:?}" "${UV_LOCK:?}"
: "${AWS_SDK_BUNDLE_VERSION:?}" "${ANALYTICS_ACCELERATOR_S3_VERSION:?}"
PY=/opt/python/bin/python

# BuildKit with tracing on (CI's builder) gives RUN steps its OTLP socket through OTEL_* variables
# (OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=unix:///dev/otel-grpc.sock). Daft panics at import when an OTLP
# endpoint is a unix:// URI, so the import check below would fail on such a builder only. The checks
# never need tracing: drop every OTEL_* variable first.
for v in $(env | sed -n 's/^\(OTEL_[A-Za-z0-9_]*\)=.*/\1/p'); do
    unset "$v"
done

# Daft phones home to daft.gateway.scarf.sh on import (daft/scarf_telemetry.py, 0.7.26) unless one of these is
# set; the build's import check runs before the image's ENV applies, so set them here too.
export DO_NOT_TRACK=true SCARF_NO_ANALYTICS=true DAFT_ANALYTICS_ENABLED=0

# 1. hadoop-aws == Hadoop bundled with Spark == HADOOP_VERSION (Spark local mode reads s3a://).
set -- /opt/spark/jars/hadoop-client-api-*.jar
[ "$#" -eq 1 ] && [ -f "$1" ] || fail "expected exactly one hadoop-client-api jar, found: $*"
bundled=${1##*/hadoop-client-api-}
bundled=${bundled%.jar}
[ "$bundled" = "$HADOOP_VERSION" ] ||
    fail "Hadoop bundled with Spark is $bundled but HADOOP_VERSION is $HADOOP_VERSION"
[ "$bundled" = "$HADOOP_AWS_VERSION" ] ||
    fail "Hadoop bundled with Spark is $bundled but hadoop-aws is $HADOOP_AWS_VERSION (they must be equal)"
[ -f "/opt/spark/jars/hadoop-aws-$bundled.jar" ] || fail "hadoop-aws-$bundled.jar is missing"
# The three S3A jars have exactly the names the pins give (and nothing else of the kind is there).
for jar in "hadoop-aws-$HADOOP_AWS_VERSION" "bundle-$AWS_SDK_BUNDLE_VERSION" \
    "analyticsaccelerator-s3-$ANALYTICS_ACCELERATOR_S3_VERSION"; do
    [ -f "/opt/spark/jars/$jar.jar" ] || fail "/opt/spark/jars/$jar.jar is missing"
done
set -- /opt/spark/jars/bundle-*.jar
[ "$#" -eq 1 ] || fail "expected exactly one AWS SDK bundle jar, found: $*"
set -- /opt/spark/jars/analyticsaccelerator-s3-*.jar
[ "$#" -eq 1 ] || fail "expected exactly one analytics accelerator jar, found: $*"
echo "ok: hadoop-aws $HADOOP_AWS_VERSION == bundled Hadoop $bundled, with the AWS SDK bundle and the analytics accelerator"

# 2. The only Python is CPython PYTHON_VERSION; no other interpreter anywhere.
actual=$($PY -c 'import platform; print(platform.python_version())')
[ "${actual%.*}" = "${PYTHON_VERSION%.*}" ] || fail "Python minor is ${actual%.*} but PYTHON_VERSION is $PYTHON_VERSION"
[ "$actual" = "$PYTHON_VERSION" ] || fail "Python is $actual but PYTHON_VERSION is $PYTHON_VERSION"
others=$(find / -xdev -path /opt/python -prune -o -path /proc -prune -o \
    \( -name python -o -name 'python[0-9]*' \) \( -type f -o -type l \) -print)
[ -z "$others" ] || fail "another Python interpreter exists: $others"
echo "ok: Python $actual is the only interpreter"

# 3. PySpark of the image (/opt/spark/python, found through the .pth file) and the locked
#    pyspark-client equal SPARK_VERSION; the locked DuckDB equals DUCKDB_VERSION.
shipped=$(sed -n "s/^__version__[^=]*= *[\"']\([^\"']*\)[\"'].*/\1/p" /opt/spark/python/pyspark/version.py)
[ "$shipped" = "$SPARK_VERSION" ] || fail "pyspark in /opt/spark/python is '$shipped' but SPARK_VERSION is $SPARK_VERSION"
locked() { # locked <package>: the version(s) of a package in uv.lock
    $PY -B -I -c '
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    lock = tomllib.load(f)
print(",".join(p["version"] for p in lock["package"] if p["name"] == sys.argv[2]))
' "$UV_LOCK" "$1"
}
[ "$(locked pyspark-client)" = "$SPARK_VERSION" ] ||
    fail "uv.lock pins pyspark-client '$(locked pyspark-client)' but SPARK_VERSION is $SPARK_VERSION"
[ "$(locked duckdb)" = "$DUCKDB_VERSION" ] || fail "uv.lock pins duckdb '$(locked duckdb)' but DUCKDB_VERSION is $DUCKDB_VERSION"
$PY -B -I -c '
import sys
import pyspark
assert pyspark.__file__.startswith("/opt/spark/python/"), pyspark.__file__
assert pyspark.__version__ == sys.argv[1], (pyspark.__version__, sys.argv[1])
import duckdb
assert duckdb.__version__ == sys.argv[2], (duckdb.__version__, sys.argv[2])
' "$SPARK_VERSION" "$DUCKDB_VERSION" || fail "PySpark or DuckDB imported from the wrong place or at the wrong version"
echo "ok: pyspark $shipped, locked pyspark-client $SPARK_VERSION, duckdb $DUCKDB_VERSION"

# 4. DuckDB extensions: the installed files are the decompressed, checksum-verified downloads; with autoinstall and autoload off, LOAD httpfs and tpch from the extension
#    directory. DuckDB checks the signature of every extension it loads (allow_unsigned_extensions is
#    off), so this proves that the baked files are the official builds for this DuckDB.
#    /tmp/duckdb-repo is the repository the Dockerfile mounts for this step (ADD --checksum verified it).
for name in httpfs tpch; do
    set -- /opt/duckdb/extensions/v*/*/"$name".duckdb_extension
    [ "$#" -eq 1 ] && [ -f "$1" ] || fail "expected exactly one installed $name extension, found: $*"
    set -- /tmp/duckdb-repo/v"$DUCKDB_VERSION"/*/"$name".duckdb_extension.gz
    [ "$#" -eq 1 ] && [ -f "$1" ] || fail "expected exactly one $name.gz in the repository, found: $*"
    want=$(gzip -dc "$1" | sha256sum | cut -d' ' -f1)
    have=$(sha256sum /opt/duckdb/extensions/v*/*/"$name".duckdb_extension | cut -d' ' -f1)
    [ "$want" = "$have" ] || fail "the installed $name extension ($have) is not the verified download ($want)"
done
echo "ok: the installed httpfs and tpch files equal the checksum-verified downloads"
$PY -B -I -c '
import duckdb
con = duckdb.connect(config={
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "extension_directory": "/opt/duckdb/extensions",
})
for name in ("httpfs", "tpch"):
    con.execute("LOAD " + name)
loaded = {r[0] for r in con.execute("SELECT extension_name FROM duckdb_extensions() WHERE loaded").fetchall()}
assert {"httpfs", "tpch", "parquet"} <= loaded, loaded
assert con.execute("SELECT count(*) FROM tpch_answers()").fetchone()[0] > 0
print("ok: duckdb", duckdb.__version__, "loaded", ", ".join(sorted(loaded & {"httpfs", "tpch", "parquet"})))
' || fail "DuckDB could not load httpfs and tpch from /opt/duckdb/extensions"

# 5. Every engine and helper imports, and tpchgen-cli runs.
$PY -B -I -c '
import importlib
for name in ("polars", "pandas", "numpy", "pyarrow", "datafusion", "daft", "pysail", "trino", "psutil"):
    module = importlib.import_module(name)
    print("ok:", name, getattr(module, "__version__", "(no __version__)"))
import pyarrow.fs
assert hasattr(pyarrow.fs, "S3FileSystem")
pyarrow.fs.S3FileSystem  # the S3 filesystem of pyarrow is part of the wheel
' || fail "an engine does not import"
[ -x /opt/python/bin/tpchgen-cli ] || fail "/opt/python/bin/tpchgen-cli is missing"
/opt/python/bin/tpchgen-cli --help >/dev/null || fail "tpchgen-cli --help failed"
echo "ok: tpchgen-cli runs"

# 6. Interpreter runs during the build must leave no bytecode behind: the only .pyc files are
#    the ones compiled deliberately into site-packages (reproducibility).
stray=$(find /opt/python /opt/duckdb /usr/local/bin -name '*.pyc' -not -path '*/site-packages/*' | head -n 3)
[ -z "$stray" ] || fail "stray .pyc outside site-packages: $stray"
echo "ok: no stray .pyc outside site-packages"

# 7. Runtime user and writability. The user that runs the lab must not be able to change Spark,
#    Python, the DuckDB extensions or the scripts, must hold no privileged group, and no
#    setuid/setgid file may exist.
[ "$RUNTIME_UID" != 0 ] && [ "$RUNTIME_UID" != 185 ] || fail "RUNTIME_UID $RUNTIME_UID is root or the owner of /opt/spark"
entry=$(getent passwd "$RUNTIME_UID") || fail "no user with uid $RUNTIME_UID"
user=${entry%%:*}
shell=${entry##*:}
[ "$shell" = /usr/sbin/nologin ] || fail "user $user has shell $shell, expected /usr/sbin/nologin"
for g in $(id -G "$user"); do
    [ "$g" != 0 ] && [ "$g" != 185 ] || fail "user $user is in group $g"
done
[ "$(id -G "$user")" = "$(id -g "$user")" ] || fail "user $user has supplementary groups: $(id -G "$user")"
loose=$(find /opt/spark /opt/python /opt/duckdb /usr/local/bin ! -type l -perm /022 ! -path '/opt/spark/work-dir*' -print)
[ -z "$loose" ] || fail "group- or world-writable files outside work-dir: $loose"
setid=$(find / -xdev -perm /6000 -type f -print)
[ -z "$setid" ] || fail "setuid/setgid files exist: $setid"
writable=$(setpriv --reuid="$RUNTIME_UID" --regid="$RUNTIME_UID" --clear-groups find / \( -path /opt/bench -o -path /data -o -path /scratch -o -path /results -o -path /tmp -o -path /var/tmp -o -path /run -o -path /var/lock -o -path /dev -o -path /proc -o -path /sys \) -prune -o ! -type l -writable -print 2>/dev/null || true)
[ -z "$writable" ] || fail "writable by uid $RUNTIME_UID outside /opt/bench, /data, /scratch, /results and the temporary directories: $writable"
echo "ok: runtime user $user ($RUNTIME_UID) owns nothing but /opt/bench, /data, /scratch and /results, has no privileged group, nothing else is writable, no setuid files"

# 8. Nothing is left in /tmp but the files this build step mounts (they vanish with it).
extra=$(find /tmp -mindepth 1 -maxdepth 1 ! -name verify-build.sh ! -name uv.lock ! -name datagen.py \
    ! -name install-duckdb-extensions.py ! -name duckdb-repo -print)
[ -z "$extra" ] || fail "files left in /tmp: $extra"
echo "ok: nothing left in /tmp"
