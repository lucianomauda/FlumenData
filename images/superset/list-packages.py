"""The package list of the pinned Superset image, and the constraints derived from it.

Without arguments: print the Python distributions installed in the running interpreter, one
`name==version` per line, names normalized (lower case, runs of `-_.` as one `-`) and sorted. Used in
two places, so that they cannot disagree:
- the build (Dockerfile, verify-build.sh) compares it with base-packages.txt before and after the
  drivers are installed;
- base-packages.txt itself is generated with it from the pinned base image.

`--write-constraints`: rewrite `constraint-dependencies` in pyproject.toml from base-packages.txt (both
next to this file), without the two packages that the lock must not constrain (apache-superset and
apache-superset-core, installed from the source tree of the image) and without the packages that
pyproject.toml upgrades on purpose (`[tool.flumendata] upgrades`). Standard library only; run it on the
host. scripts/ci/lint-versions.py checks that the two files agree.

Regeneration, when SUPERSET_IMAGE changes (the same text is in the header of base-packages.txt):
  1. docker run --rm --network none -v "$PWD/images/superset:/x:ro" \\
       --entrypoint /app/.venv/bin/python <SUPERSET_IMAGE> -I -B /x/list-packages.py
     and replace the lines of base-packages.txt below its header with the output;
  2. python3 images/superset/list-packages.py --write-constraints
  3. just lock superset
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Installed from the source tree of the image: not constraints of the driver lock.
UNCONSTRAINED = {"apache-superset", "apache-superset-core"}


def installed() -> None:
    found: dict[str, str] = {}
    for dist in md.distributions():
        name = dist.metadata["Name"]
        if name:
            found[re.sub(r"[-_.]+", "-", name).lower()] = dist.version
    for name in sorted(found):
        print(f"{name}=={found[name]}")


def write_constraints() -> None:
    base = HERE / "base-packages.txt"
    pyproject = HERE / "pyproject.toml"
    pins = [ln.strip() for ln in base.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert len(pins) > 100 and all("==" in p for p in pins), "base-packages.txt does not look right"
    text = pyproject.read_text()
    # The security upgrades ([tool.flumendata] upgrades) are pinned as dependencies instead.
    upgraded = {u.split("==")[0] for u in tomllib.loads(text).get("tool", {}).get("flumendata", {}).get("upgrades", [])}
    body = "".join(f'    "{p}",\n' for p in pins if p.split("==")[0] not in UNCONSTRAINED | upgraded)
    pattern = r"constraint-dependencies = \[\n.*?\n\]\n"
    new, count = re.subn(pattern, lambda _: f"constraint-dependencies = [\n{body}]\n", text, flags=re.S)
    assert count == 1, "constraint-dependencies not found in pyproject.toml"
    pyproject.write_text(new)
    print(f"pyproject.toml: {body.count(chr(10))} constraints written")


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-constraints"]:
        write_constraints()
    elif len(sys.argv) == 1:
        installed()
    else:
        sys.exit("usage: list-packages.py [--write-constraints]")
