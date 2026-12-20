#!/bin/sh
# Build-time consistency checks for the JupyterLab image (run by the Dockerfile).
# Inputs (environment): SPARK_VERSION PYTHON_VERSION RUNTIME_UID UV_LOCK.
# Any mismatch fails the build.
set -eu

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

: "${SPARK_VERSION:?}" "${PYTHON_VERSION:?}" "${RUNTIME_UID:?}" "${UV_LOCK:?}"
# -B: no .pyc is written anywhere (-I ignores PYTHONDONTWRITEBYTECODE).
py() { /opt/venv/bin/python -B "$@"; }

# 1. The interpreter is CPython PYTHON_VERSION (versions.env), the minor included.
actual=$(py -c 'import platform; print(platform.python_version())')
[ "${actual%.*}" = "${PYTHON_VERSION%.*}" ] || fail "Python minor is ${actual%.*} but PYTHON_VERSION is $PYTHON_VERSION"
[ "$actual" = "$PYTHON_VERSION" ] || fail "Python is $actual but PYTHON_VERSION is $PYTHON_VERSION"
echo "ok: Python $actual"

# 2. pyspark-client equals SPARK_VERSION, in the lock and as installed.
locked=$(py -I -c '
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    lock = tomllib.load(f)
print(",".join(p["version"] for p in lock["package"] if p["name"] == "pyspark-client"))
' "$UV_LOCK")
[ "$locked" = "$SPARK_VERSION" ] || fail "uv.lock pins pyspark-client '$locked' but SPARK_VERSION is $SPARK_VERSION"
installed=$(py -I -c 'import importlib.metadata as m; print(m.version("pyspark-client"))')
[ "$installed" = "$SPARK_VERSION" ] || fail "pyspark-client $installed is installed but SPARK_VERSION is $SPARK_VERSION"
echo "ok: pyspark-client $installed (locked $locked)"

# 3. No Java and no Spark distribution: the full "pyspark" package (which carries the JARs)
# is not installed, there is no JVM, and no SPARK_HOME.
py -I -c 'import importlib.metadata as m
try:
    m.version("pyspark")
except m.PackageNotFoundError:
    raise SystemExit(0)
raise SystemExit(1)' || fail "the full pyspark package is installed (only pyspark-client belongs here)"
for j in java javac jshell; do
  command -v "$j" >/dev/null 2>&1 && fail "$j is on the PATH: the image must have no Java"
done
javas=$(find / -xdev -type f \( -name java -o -name 'libjvm.so' -o -name '*.jar' \) -not -path '/proc/*' -print 2>/dev/null | head -n 5)
[ -z "$javas" ] || fail "Java files found: $javas"
[ ! -e /opt/spark ] || fail "/opt/spark exists: the image must not carry a Spark distribution"
echo "ok: no Java, no Spark distribution"

# 4. The libraries import with the interpreter, JupyterLab and its extensions are registered
# (a script file, not `-c`: pyspark.sql.connect takes a main module without __file__).
check=$(mktemp)
cat >"$check" <<'EOF'
import deltalake, duckdb, grpc, ipywidgets, jupyterlab, jupyterlab_git, matplotlib, numpy, pandas, polars, pyarrow
import pyspark.sql.connect.session
import notebook_shim  # noqa: F401  (jupyterlab dependency)
major = int(jupyterlab.__version__.split(".")[0])
assert major == 4, f"JupyterLab {jupyterlab.__version__} is not 4.x"
print("ok: imports, JupyterLab", jupyterlab.__version__)
EOF
# matplotlib wants a writable config/cache directory: a throwaway one, removed right after.
mplconfig=$(mktemp -d)
MPLCONFIGDIR="$mplconfig" py -I "$check"
rm -rf "$check" "$mplconfig"
HOME=/tmp /opt/venv/bin/jupyter server extension list 2>&1 | grep -q 'jupyterlab_git.*enabled' \
  || fail "the jupyterlab_git server extension is not enabled"
HOME=/tmp /opt/venv/bin/jupyter labextension list 2>&1 | grep -q '@jupyterlab/git.*enabled' \
  || fail "the @jupyterlab/git lab extension is not enabled"
git --version >/dev/null || fail "git is missing (jupyterlab-git needs it)"
echo "ok: jupyterlab-git, git $(git --version | cut -d' ' -f3)"
if [ -e /usr/local/bin/pip ] || py -I -c 'import pip' 2>/dev/null; then fail "pip is still installed"; fi
echo "ok: no pip"

# 5. Runtime user, setuid files and writability.
[ "$RUNTIME_UID" != 0 ] || fail "RUNTIME_UID is root"
entry=$(getent passwd "$RUNTIME_UID") || fail "no user with uid $RUNTIME_UID"
user=${entry%%:*}
[ "${entry##*:}" = /usr/sbin/nologin ] || fail "user $user has a login shell"
[ "$(id -G "$user")" = "$(id -g "$user")" ] || fail "user $user has supplementary groups: $(id -G "$user")"
setid=$(find / -xdev -perm /6000 -type f -print)
[ -z "$setid" ] || fail "setuid/setgid files exist: $setid"
# No dpkg-source and no Dpkg/Source Perl module: the accepted row for CVE-2026-91094 in
# docs/reference/compatibility.md rests on their absence (dpkg-dev and libdpkg-perl are not installed;
# git pulls perl, not them). CHECK_ROOT is for trying this check on a directory that must fail; the
# build leaves it unset (the whole file system).
dpkgsrc=$(find "${CHECK_ROOT:-/}" -xdev \( -name dpkg-source -o -path '*/Dpkg/Source' -o -path '*/Dpkg/Source.pm' \) -print)
[ -z "$dpkgsrc" ] || fail "dpkg-source or a Dpkg/Source module exists: $dpkgsrc"
# No SQLite command-line shell and no .recover code: the accepted row for CVE-2026-119586 in
# docs/reference/compatibility.md rests on both (the flaw is in the shell's .recover command, built from
# shell.c and ext/recover, which Debian's libsqlite3.so.0 does not contain). Same CHECK_ROOT rule as above.
sqliteroot="${CHECK_ROOT:-/}"
sqlitecli=$(find "$sqliteroot" -xdev -name sqlite3 ! -type d -print)
[ -z "$sqlitecli" ] || fail "a sqlite3 command-line shell exists: $sqlitecli"
# The content search reads every file above 100 kB, so it also sees a renamed or embedded copy of the
# shell. The string is the name of a table of that code; it is in Debian's own sqlite3 binary (trixie and
# bookworm), which is stripped and so does not show the name of a function.
recover=$(find "$sqliteroot" -xdev -type f -size +100k -exec grep -qaF sqlite_dbdata {} \; -print)
[ -z "$recover" ] || fail "the SQLite .recover code exists in: $recover"
loose=$(find /opt/venv ! -type l -perm /022 -print)
[ -z "$loose" ] || fail "group- or world-writable files in /opt/venv: $loose"
writable=$(setpriv --reuid="$RUNTIME_UID" --regid="$RUNTIME_UID" --clear-groups find / \( -path /tmp -o -path /var/tmp -o -path /run -o -path /var/lock -o -path /dev -o -path /proc -o -path /sys \) -prune -o ! -type l -writable -print 2>/dev/null || true)
[ -z "$writable" ] || fail "writable by uid $RUNTIME_UID outside the temporary directories: $writable"
echo "ok: runtime user $user ($RUNTIME_UID), no setuid files, nothing writable outside /tmp"
