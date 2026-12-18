"""Build-time step of images/bench/Dockerfile: install the DuckDB extensions from a local repository.

Usage: install-duckdb-extensions.py <repository> <extension directory> <name>...

<repository> is laid out like extensions.duckdb.org (<repository>/v<version>/<platform>/<name>.duckdb_extension.gz)
and holds files whose sha256 the Dockerfile has already verified (ADD --checksum). Autoinstall and autoload are
off, so DuckDB cannot reach the network; the decompressed extensions end up in <extension directory>, where the
runtime finds them with `SET extension_directory`. The signature is checked later, by LOAD (verify-build.sh).
"""

import sys

import duckdb

repository, directory, *names = sys.argv[1:]
if not names:
    sys.exit("usage: install-duckdb-extensions.py <repository> <extension directory> <name>...")
con = duckdb.connect(
    config={
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "extension_directory": directory,
    }
)
for name in names:
    if not name.isidentifier():
        sys.exit(f"invalid extension name: {name!r}")
    con.execute(f"INSTALL {name} FROM '{repository}'")
    print(f"installed {name} from {repository}")
