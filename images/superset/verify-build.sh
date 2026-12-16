#!/bin/sh
# Build-time consistency checks for the Superset image (run by the Dockerfile, after the drivers
# are installed and pip is removed). Any mismatch fails the build.
# Inputs (environment): SUPERSET_VERSION SUPERSET_IMAGE UV_LOCK BASE_PACKAGES LIST_PACKAGES PYPROJECT.
set -eu

fail() { echo "BUILD CHECK FAILED: $*" >&2; exit 1; }

: "${SUPERSET_VERSION:?}" "${SUPERSET_IMAGE:?}" "${UV_LOCK:?}" "${BASE_PACKAGES:?}" "${LIST_PACKAGES:?}" "${PYPROJECT:?}"
PY=/app/.venv/bin/python
# -I: isolated; -B: no .pyc is written anywhere.
py() { "$PY" -I -B "$@"; }

# 1. Superset is the version in versions.env, and the interpreter is the Python of the image tag
#    (6.1.0-py312 means Python 3.12).
installed=$(py -c 'import importlib.metadata as m; print(m.version("apache-superset"))')
[ "$installed" = "$SUPERSET_VERSION" ] || fail "apache-superset $installed is installed but SUPERSET_VERSION is $SUPERSET_VERSION"
tag_py="${SUPERSET_IMAGE#*-py}"; tag_py="${tag_py%%@*}"
actual_py=$(py -c 'import sys; print("%d%d" % sys.version_info[:2])')
[ "$tag_py" = "$actual_py" ] || fail "Python is $actual_py but the SUPERSET_IMAGE tag says py$tag_py"
echo "ok: Superset $installed on Python $actual_py"

# 2. The drivers are the locked ones, and NOTHING else changed: every package of the base image is
#    at the version base-packages.txt records, and a package that is not in the base image is in
#    the lock at the installed version. (How: images/superset/Dockerfile.)
cat >/tmp/compare.py <<'EOF'
import re
import sys
import tomllib

lock_path, base_path, listing_path, pyproject_path = sys.argv[1:5]


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


with open(lock_path, "rb") as f:
    locked = {norm(p["name"]): p["version"] for p in tomllib.load(f)["package"] if "source" in p and p["source"].get("registry")}
base = {}
for line in open(base_path, encoding="utf-8"):
    line = line.strip()
    if line and not line.startswith("#"):
        name, version = line.split("==", 1)
        base[name] = version
now = {}
for line in open(listing_path, encoding="utf-8"):
    name, version = line.strip().split("==", 1)
    now[name] = version

with open(pyproject_path, "rb") as f:
    upgrades = dict(pin.split("==", 1) for pin in tomllib.load(f)["tool"]["flumendata"]["upgrades"])

def release(version):
    m = re.match(r"\d+(?:\.\d+)*", version)
    return tuple(int(p) for p in m.group().split(".")) if m else ()


def newer(version, other):
    a, b = release(version), release(other)
    width = max(len(a), len(b))
    return bool(a) and bool(b) and a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


errors = []
for name, version in upgrades.items():
    if name in base and not newer(version, base[name]):
        errors.append(f"upgrade {name}=={version} is not newer than the base version {base[name]} (a downgrade or no change)")
for name, version in base.items():
    want = upgrades.get(name, version)  # a package the image upgrades on purpose must be at that version
    if name not in now:
        errors.append(f"{name}=={version} of the base image is missing")
    elif now[name] != want:
        errors.append(f"{name}: base {version}, now {now[name]}, expected {want}")
    elif name in upgrades and locked.get(name) != want:
        errors.append(f"{name}: upgraded to {want} but the lock has {locked.get(name)!r}")
for name in upgrades:
    if name not in base:
        errors.append(f"upgrade {name} is not a package of the base image")
added = {n: v for n, v in now.items() if n not in base}
for name, version in added.items():
    if locked.get(name) != version:
        errors.append(f"{name}=={version} was added but the lock has {locked.get(name)!r}")
for name in ("trino",):
    if name not in now:
        errors.append(f"driver {name} is not installed")
    elif locked.get(name) != now[name]:
        errors.append(f"driver {name}: installed {now[name]}, locked {locked.get(name)}")
if errors:
    print("\n".join(errors), file=sys.stderr)
    sys.exit(1)
print(
    "ok: base packages unchanged (%d) except the %d upgrades (%s); added from the lock: %s"
    % (
        len(base),
        len(upgrades),
        ", ".join(f"{n}=={v}" for n, v in sorted(upgrades.items())),
        ", ".join(f"{n}=={v}" for n, v in sorted(added.items())),
    )
)
EOF
py "$LIST_PACKAGES" >/tmp/installed.txt
py /tmp/compare.py "$UV_LOCK" "$BASE_PACKAGES" /tmp/installed.txt "$PYPROJECT" || fail "package set differs from the base image, the upgrades and the lock"
rm -f /tmp/compare.py /tmp/installed.txt

# 3. The drivers import, and the dialects are registered.
check=$(mktemp)
cat >"$check" <<'EOF'
import psycopg2
import sqlalchemy
import trino
from sqlalchemy.dialects import registry

registry.load("trino")
registry.load("postgresql.psycopg2")
print("ok: imports (trino %s, psycopg2 %s, sqlalchemy %s)" % (trino.__version__, psycopg2.__version__.split()[0], sqlalchemy.__version__))
EOF
py "$check"
rm -f "$check"

# 3b. What Superset uses of the upgraded packages (pyproject.toml, [tool.flumendata]) still works:
#     Superset 6.1.0 declares ranges that exclude some of them (cryptography<47, Pillow<13), so the
#     declared ranges prove nothing and each use is exercised here. JWT is the one that matters most:
#     the API login and the refresh tokens (flask-jwt-extended on PyJWT).
check=$(mktemp)
cat >"$check" <<'EOF'
import io

import brotli
import certifi
import dns.name
import flask
import flask_compress  # noqa: F401
import flask_jwt_extended as fje
import jwt
import mako.template
import paramiko  # noqa: F401  (imported at start-up through sshtunnel)
import requests  # noqa: F401
import selenium.webdriver  # noqa: F401
import sshtunnel  # noqa: F401
import urllib3
from cryptography.fernet import Fernet
from OpenSSL import SSL
from PIL import Image
from pyasn1.codec.der import decoder, encoder
from pyasn1.type import univ
from sqlalchemy import String
from sqlalchemy_utils.types.encrypted.encrypted_type import AesEngine, AesGcmEngine, StringEncryptedType

app = flask.Flask("smoke")
app.config.update(JWT_SECRET_KEY="k" * 48, JWT_ACCESS_TOKEN_EXPIRES=60)
fje.JWTManager(app)
with app.app_context():
    access = fje.decode_token(fje.create_access_token(identity="1"))
    refresh = fje.decode_token(fje.create_refresh_token(identity="1"))
    assert access["sub"] == "1" and access["type"] == "access" and refresh["type"] == "refresh"
try:
    jwt.decode(jwt.encode({"a": 1}, "k" * 48, algorithm="HS256"), "x" * 48, algorithms=["HS256"])
    raise SystemExit("a token signed with another key was accepted")
except jwt.InvalidSignatureError:
    pass
token = Fernet.generate_key()
assert Fernet(token).decrypt(Fernet(token).encrypt(b"x")) == b"x"
for engine in (AesEngine, AesGcmEngine):
    column = StringEncryptedType(String, lambda: "secret-key", engine)
    assert column.process_result_value(column.process_bind_param("p4ss", None), None) == "p4ss"
image = Image.new("RGB", (4, 4), (1, 2, 3))
buffer = io.BytesIO()
image.save(buffer, "PNG")
assert Image.open(io.BytesIO(buffer.getvalue())).getpixel((0, 0)) == (1, 2, 3)
assert brotli.decompress(brotli.compress(b"x" * 100)) == b"x" * 100
assert certifi.where()
assert dns.name.from_text("example.com.").labels
assert mako.template.Template("${x}").render(x=7) == "7"
assert urllib3.PoolManager() is not None
assert SSL.Context(SSL.TLS_METHOD) is not None
assert decoder.decode(encoder.encode(univ.Integer(5)))[0] == 5
print("ok: the upgraded packages work (JWT, Fernet, encrypted columns, Pillow, brotli, TLS context, ...)")
EOF
py "$check"
rm -f "$check"

# 4. No pip, no uv: nothing can install anything at run time.
for f in /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/uv /usr/local/bin/uvx; do
  [ ! -e "$f" ] || fail "$f is still in the image"
done
if py -c 'import pip' 2>/dev/null || /usr/local/bin/python3 -I -c 'import pip' 2>/dev/null || /usr/local/bin/python3 -I -c 'import uv' 2>/dev/null; then
  fail "pip or uv is still importable"
fi
echo "ok: no pip, no uv"

# 5. The runtime user the Dockerfile switches to is not root.
uid=$(id -u superset) || fail "no user superset"
[ "$uid" != 0 ] || fail "user superset is root"
echo "ok: runtime user superset ($uid)"

# 6. No setuid/setgid file (the Dockerfile removes the bits), and no dpkg-source and no Dpkg/Source
#    Perl module: the accepted row for CVE-2026-91094 in docs/reference/compatibility.md rests on
#    their absence (dpkg-dev and libdpkg-perl are not installed). CHECK_ROOT is for trying these
#    checks on a directory that must fail; the build leaves it unset (the whole file system).
root="${CHECK_ROOT:-/}"
setid=$(find "$root" -xdev -perm /6000 -type f -print)
[ -z "$setid" ] || fail "setuid/setgid files exist: $setid"
dpkgsrc=$(find "$root" -xdev \( -name dpkg-source -o -path '*/Dpkg/Source' -o -path '*/Dpkg/Source.pm' \) -print)
[ -z "$dpkgsrc" ] || fail "dpkg-source or a Dpkg/Source module exists: $dpkgsrc"
# No SQLite command-line shell and no .recover code: the accepted row for CVE-2026-119586 in
# docs/reference/compatibility.md rests on both (the flaw is in the shell's .recover command, built from
# shell.c and ext/recover, which Debian's libsqlite3.so.0 does not contain).
sqlitecli=$(find "$root" -xdev -name sqlite3 ! -type d -print)
[ -z "$sqlitecli" ] || fail "a sqlite3 command-line shell exists: $sqlitecli"
# The content search reads every file above 100 kB, so it also sees a renamed or embedded copy of the
# shell. The string is the name of a table of that code; it is in Debian's own sqlite3 binary (trixie and
# bookworm), which is stripped and so does not show the name of a function.
recover=$(find "$root" -xdev -type f -size +100k -exec grep -qaF sqlite_dbdata {} \; -print)
[ -z "$recover" ] || fail "the SQLite .recover code exists in: $recover"
echo "ok: no setuid/setgid file, no dpkg-source, no sqlite3 shell"
