#!/bin/sh
# Build-time consistency checks for the Airflow image (run by the Dockerfile, as the runtime user).
# Inputs (environment): AIRFLOW_VERSION PYTHON_VERSION SPARK_VERSION UV_LOCK PYPROJECT REQUIREMENTS PURGE_LIST.
#   REQUIREMENTS = the requirements file exported from uv.lock that the install used.
#   PURGE_LIST   = images/airflow/purge-packages.txt (the packages the Dockerfile removes).
# Any mismatch fails the build.
set -eu

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

: "${AIRFLOW_VERSION:?}" "${PYTHON_VERSION:?}" "${SPARK_VERSION:?}" "${UV_LOCK:?}" "${PYPROJECT:?}" "${REQUIREMENTS:?}" "${PURGE_LIST:?}"
VENV=/home/airflow/.local
# -B: no .pyc is written anywhere (-I ignores PYTHONDONTWRITEBYTECODE).
py() { "$VENV/bin/python" -B "$@"; }

# 1. The interpreter has the minor of PYTHON_VERSION (versions.env). Only the minor: the patch version belongs
# to the base image, and a patch bump of the `python` group must not wait for a new Airflow image.
actual=$(py -c 'import platform; print(platform.python_version())')
[ "${actual%.*}" = "${PYTHON_VERSION%.*}" ] || fail "Python minor is ${actual%.*} but PYTHON_VERSION is $PYTHON_VERSION"
echo "ok: Python $actual (minor ${actual%.*} as PYTHON_VERSION)"

# 2. Airflow, Spark client and the locked set. One script: the lock, the pyproject and the installed
# distributions are read the same way.
check=$(mktemp)
cat >"$check" <<'EOF'
import importlib.metadata as md
import os
import re
import sys
import tomllib

from packaging.requirements import Requirement

airflow_version, spark_version = os.environ["AIRFLOW_VERSION"], os.environ["SPARK_VERSION"]


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


with open(os.environ["UV_LOCK"], "rb") as f:
    lock = {norm(p["name"]): p["version"] for p in tomllib.load(f)["package"]}
with open(os.environ["PYPROJECT"], "rb") as f:
    declared = tomllib.load(f)["project"]["dependencies"]

# Airflow = AIRFLOW_VERSION, in the lock and as installed (apache-airflow and its two halves).
for name in ("apache-airflow", "apache-airflow-core", "apache-airflow-task-sdk"):
    installed = md.version(name)
    if name != "apache-airflow-task-sdk":
        assert installed == airflow_version, f"{name} {installed} is installed but AIRFLOW_VERSION is {airflow_version}"
    assert installed == lock[name], f"{name} {installed} is installed but uv.lock has {lock[name]}"
assert lock["apache-airflow"] == airflow_version, f"uv.lock pins apache-airflow {lock['apache-airflow']}, not {airflow_version}"
print(f"ok: Airflow {airflow_version} (locked {lock['apache-airflow']})")

# pyspark-client = SPARK_VERSION, in the lock and as installed; the full pyspark package (with its JARs)
# is not installed.
assert lock["pyspark-client"] == spark_version, f"uv.lock pins pyspark-client {lock['pyspark-client']}, not {spark_version}"
assert md.version("pyspark-client") == spark_version, f"pyspark-client {md.version('pyspark-client')} is installed, not {spark_version}"
try:
    md.version("pyspark")
except md.PackageNotFoundError:
    pass
else:
    sys.exit("the full pyspark package is installed (only pyspark-client belongs here)")
print(f"ok: pyspark-client {spark_version} (locked {lock['pyspark-client']}), no full pyspark")

# The providers are exactly the ones the pyproject declares: no other provider came with the base.
want = {norm(Requirement(d).name) for d in declared if d.startswith("apache-airflow-providers-")}
have = {norm(d.metadata["Name"]) for d in md.distributions() if d.metadata["Name"].startswith("apache-airflow-providers-")}
assert have == want, f"providers differ from pyproject.toml: installed-only {sorted(have - want)}, missing {sorted(want - have)}"
print(f"ok: {len(have)} providers: {', '.join(sorted(n.removeprefix('apache-airflow-providers-') for n in have))}")

# The base image carries Airflow's constraints file (/home/airflow/constraints.txt; since 3.4.1 the core-only
# one: the base was built with it). The lock follows the FULL file of the same release, which was generated
# later and legitimately differs for a few third-party packages (with 3.4.1: 20 of the 129 pins differ in the
# full file, 19 of those packages are installed, all newer). So the check cannot demand equality; it demands that no package the base names is OLDER than its pin
# (a lock resolved against the constraints of an older release would downgrade the base), and that the
# documented overrides ("overridden (...)" in the comment gen-constraints.py wrote into pyproject.toml) are the
# only packages allowed to be older. The newer ones are printed. lint-versions.py ties the block to AIRFLOW_VERSION.
from packaging.version import Version

with open(os.environ["PYPROJECT"], encoding="utf-8") as f:
    m = re.search(r"^# [0-9]+ packages, [0-9]+ overridden \(([^)]*)\)", f.read(), re.M)
assert m, "pyproject.toml has no 'overridden (...)' line of gen-constraints.py"
overridden = {norm(n) for n in m.group(1).split(",") if n.strip()}
base_pins = {}
for line in open("/home/airflow/constraints.txt", encoding="utf-8"):
    line = line.strip()
    if line and not line.startswith("#") and "==" in line:
        name, version = line.split("==", 1)
        base_pins[norm(name)] = version
now = {norm(d.metadata["Name"]): d.version for d in md.distributions()}
older = {n: (v, now[n]) for n, v in base_pins.items() if n in now and Version(now[n]) < Version(v) and n not in overridden}
assert not older, f"packages older than the pins of the base's constraints.txt (name: pin, installed): {older}"
newer = sorted(n for n, v in base_pins.items() if n in now and Version(now[n]) > Version(v))
print(f"ok: none of the {sum(n in now for n in base_pins)} installed packages named by the base's constraints.txt is older "
      f"than its pin ({len(newer)} are newer, as the full constraints file of the release has them)")

# The installed distributions are exactly the lock for this platform (the requirements the install used,
# markers evaluated), at the locked versions: nothing from the base differs, nothing extra, nothing missing.
required = {}
for line in open(os.environ["REQUIREMENTS"], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith(("#", "--")):
        continue
    req = Requirement(line.split(" --hash=")[0].rstrip(" \\"))
    if req.marker is None or req.marker.evaluate():
        (version,) = [s.version for s in req.specifier]
        required[norm(req.name)] = version
installed = {norm(d.metadata["Name"]): d.version for d in md.distributions()}
extra = sorted(set(installed) - set(required))
missing = sorted(set(required) - set(installed))
wrong = sorted(f"{n} {installed[n]} != {required[n]}" for n in set(installed) & set(required) if installed[n] != required[n])
assert not (extra or missing or wrong), f"installed != uv.lock: extra {extra}, missing {missing}, different {wrong}"
print(f"ok: {len(installed)} installed packages are exactly the {len(required)} of uv.lock")

# What the service and the DAGs import.
import airflow.providers.fab.auth_manager.fab_auth_manager  # noqa: E402,F401
import airflow.providers.postgres.hooks.postgres  # noqa: E402,F401
import grpc  # noqa: E402,F401
import pandas  # noqa: E402
import psycopg2  # noqa: E402,F401
import pyarrow  # noqa: E402
import pyspark.sql.connect.session  # noqa: E402,F401

assert int(pandas.__version__.split(".")[0]) < 3, f"pandas {pandas.__version__}: PySpark {spark_version} documents pandas < 3"
table = pyarrow.Table.from_pandas(pandas.DataFrame({"a": [1, 2], "b": ["x", "y"]}))  # the Arrow path of toPandas()
assert table.to_pandas().shape == (2, 2)
print(f"ok: imports (FAB auth manager, PostgresHook, pyspark.sql.connect, pandas {pandas.__version__})")
# Airflow creates no container (the benchmark DAG calls docker-socket-proxy over HTTP): neither the Docker provider
# nor the Docker SDK may be here. (The providers check above already fails on the provider; this names the SDK.)
for name in ("docker", "apache-airflow-providers-docker"):
    try:
        md.version(name)
    except md.PackageNotFoundError:
        continue
    sys.exit(f"{name} is installed: Airflow must not carry a Docker client")
print("ok: no Docker provider, no Docker SDK")
EOF
UV_LOCK="$UV_LOCK" PYPROJECT="$PYPROJECT" REQUIREMENTS="$REQUIREMENTS" py -I "$check" || fail "package checks"
rm -f "$check"

# 3. The CLI loads every provider and the configuration (in a scratch AIRFLOW_HOME, so nothing is written to
# /opt/airflow). The auth manager and the executor are NOT checked here: they are set in conf/airflow/airflow.cfg,
# which compose mounts, and the smoke tests (tests/test_11_airflow.py) prove them on the running service.
export AIRFLOW_HOME=/tmp/airflow-verify
mkdir -p "$AIRFLOW_HOME"
cli="$VENV/bin/airflow"
[ "$("$cli" version)" = "$AIRFLOW_VERSION" ] || fail "airflow version is not $AIRFLOW_VERSION"
"$cli" providers list -o json >"$AIRFLOW_HOME/providers.json" 2>"$AIRFLOW_HOME/providers.err" \
  || { cat "$AIRFLOW_HOME/providers.err" >&2; fail "airflow providers list"; }
py -I -c '
import json, sys
names = {p["package_name"] for p in json.load(open(sys.argv[1]))}
need = {"apache-airflow-providers-" + n for n in ("fab", "postgres", "standard", "common-sql")}
assert need <= names, f"providers not loaded by Airflow: {sorted(need - names)}"
' "$AIRFLOW_HOME/providers.json" || fail "providers are not loaded by 'airflow providers list'"
rm -rf "$AIRFLOW_HOME"
echo "ok: airflow CLI, providers load"

# 4. No Java and no Spark distribution (the Spark client is pure Python), no package installer left.
for j in java javac jshell; do
  command -v "$j" >/dev/null 2>&1 && fail "$j is on the PATH: the image must have no Java"
done
javas=$(find / -xdev -type f \( -name java -o -name 'libjvm.so' -o -name '*.jar' \) -not -path '/proc/*' -print 2>/dev/null | head -n 5)
[ -z "$javas" ] || fail "Java files found: $javas"
[ ! -e /opt/spark ] || fail "/opt/spark exists: the image must not carry a Spark distribution"
echo "ok: no Java, no Spark distribution"
for f in "$VENV/bin/pip" "$VENV/bin/uv" /usr/python/bin/pip /usr/python/bin/pip3; do
  [ ! -e "$f" ] || fail "$f is still installed"
done
py -I -c 'import pip' 2>/dev/null && fail "pip is still importable"
/usr/python/bin/python -I -B -c 'import pip' 2>/dev/null && fail "the base Python can still import pip"
# (/opt/uv/uv is the build-time mount of the pinned uv: it exists during this RUN only and is not part of the image.)
tools=$(find / -xdev -path /opt/uv -prune -o \( -name pip -o -name 'pip3*' -o -name uv -o -name uvx -o -name prek \) \( -type f -o -type l \) -print 2>/dev/null || true)
[ -z "$tools" ] || fail "package installers are left: $tools"
echo "ok: no pip, no uv"

# 5. The package database is the one of dpkg (a stale second copy would make a scanner report packages that were
# purged, see the Dockerfile), and what the Dockerfile purges is gone.
[ ! -e /var/lib/dpkg/status.d ] || fail "/var/lib/dpkg/status.d exists: it is a stale copy of the package records"
# Every name of the purge list, one by one. The pattern is ?i*: the first letter is the wanted state (i install,
# h hold: the two Python -dev packages were on hold), the second is the state in the database (i installed).
# (dpkg-query -W exits 0 for a package it only knows by name, so the status abbreviation is what counts.)
names=$(mktemp)
sed -e 's/#.*//' -e 's/[[:space:]]//g' -e '/^$/d' "$PURGE_LIST" > "$names"
purged=0
while read -r p; do
  case "$(dpkg-query -W -f='${db:Status-Abbrev}' "$p" 2>/dev/null || true)" in
    ?i*) fail "package $p is installed: purge-packages.txt lists it" ;;
  esac
  purged=$((purged + 1))
done < "$names"
rm -f "$names"
[ "$purged" -gt 0 ] || fail "the purge list is empty"
# No file of the system links a library that the purge removed: every ELF file resolves all its libraries.
# (_tkinter of the unused Debian python3.13 needs Tk, which the base never had.)
missing=$(find /usr /home/airflow/.local /opt -xdev -type f \( -perm -u+x -o -name '*.so*' \) -print 2>/dev/null | while read -r f; do
  case "$f" in *_tkinter*) continue ;; esac
  [ "$(head -c4 "$f" 2>/dev/null | tail -c3)" = ELF ] || continue
  r=$(ldd "$f" 2>/dev/null | grep 'not found' || true); [ -z "$r" ] || echo "$f: $r"
done)
[ -z "$missing" ] || fail "libraries are missing for: $missing"
# The accepted rows of docs/reference/compatibility.md for dpkg (CVE-2026-91094) and SQLite (CVE-2026-119586) rest on
# the absence of the vulnerable code: no dpkg-source and no Dpkg/Source Perl module, no SQLite command-line shell and
# no .recover code (the flaw is in the shell's .recover command, built from shell.c and ext/recover, which Debian's
# libsqlite3.so.0 does not contain). CHECK_ROOT is for trying these checks on a directory that must fail; the build
# leaves it unset (the whole file system). Run as the airflow user, find cannot enter a few root-only directories.
root="${CHECK_ROOT:-/}"
dpkgsrc=$(find "$root" -xdev \( -name dpkg-source -o -path '*/Dpkg/Source' -o -path '*/Dpkg/Source.pm' \) -print 2>/dev/null || true)
[ -z "$dpkgsrc" ] || fail "dpkg-source or a Dpkg/Source module exists: $dpkgsrc"
sqlitecli=$(find "$root" -xdev -name sqlite3 ! -type d -print 2>/dev/null || true)
[ -z "$sqlitecli" ] || fail "a sqlite3 command-line shell exists: $sqlitecli"
# The content search reads every file above 100 kB, so it also sees a renamed or embedded copy of the shell. The string
# is the name of a table of that code; it is in Debian's own sqlite3 binary, which is stripped.
recover=$(find "$root" -xdev -type f -size +100k -exec grep -qaF sqlite_dbdata {} \; -print 2>/dev/null || true)
[ -z "$recover" ] || fail "the SQLite .recover code exists in: $recover"
echo "ok: $purged packages of the purge list are absent, no missing library, no dpkg-source, no SQLite shell"

# 6. Runtime user and setuid files.
[ "$(id -u)" != 0 ] || fail "the build check runs as root: the image must run as the airflow user"
[ "$(id -un)" = airflow ] || fail "the user is $(id -un), not airflow"
# Run as the airflow user, find cannot enter a few root-only directories (hence 2>/dev/null); the Dockerfile
# strips the bits as root and checks the whole file system there, this is the second look.
setid=$(find / -xdev -perm /6000 -type f -print 2>/dev/null || true)
[ -z "$setid" ] || fail "setuid/setgid files exist: $setid"
echo "ok: user airflow ($(id -u)), no setuid files"
# Importing airflow recreates the scratch AIRFLOW_HOME: nothing of this check stays in /tmp.
rm -rf "$AIRFLOW_HOME"
