"""Which code produced a result: digests of the query files and of the harness package.

Every JSON line carries `queries_sha256` (all of `bench/queries/**`) and `package_sha256` (the `flumendata_bench`
package), next to `harness_version`, so that two results can be compared knowing whether the same query text and the
same harness ran. The digest is over the sorted relative paths and the bytes of every `.py` and `.sql` file.
"""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path

from flumendata_bench.catalogue import QUERIES_DIR

PACKAGE_DIR = Path(__file__).resolve().parent


def tree_digest(root: Path, suffixes: tuple[str, ...] = (".py", ".sql")) -> str:
    """sha256 over the relative paths and contents of the files of `root` with one of `suffixes`."""
    digest = hashlib.sha256()
    files = (p for p in root.rglob("*") if p.is_file() and p.suffix in suffixes and "__pycache__" not in p.parts)
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


@cache
def provenance() -> dict[str, str]:
    return {
        "queries_sha256": tree_digest(Path(QUERIES_DIR)),
        "package_sha256": tree_digest(PACKAGE_DIR),
    }
