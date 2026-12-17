#!/usr/bin/env python3
"""Write the official Airflow constraints into images/airflow/pyproject.toml (task 3.1).

`uv lock` has no option to read a constraints file, so the constraints that the Airflow project
publishes for this exact Airflow and Python version are copied into `constraint-dependencies` of
pyproject.toml, between the BEGIN/END markers. Run it (offline) with the file you downloaded:

    curl -fsSLo /tmp/constraints.txt \\
      https://raw.githubusercontent.com/apache/airflow/constraints-<AIRFLOW_VERSION>/constraints-<Python minor>.txt
    python3 images/airflow/gen-constraints.py /tmp/constraints.txt
    just lock airflow

The block records the sha256 of the file it came from, so a reviewer can fetch the same file and
compare. Nothing is fetched here and nothing is fetched at build time: the image installs from uv.lock.

OVERRIDES is the list of constraints that differ from the official file, each with its reason. It is
as small as it can be: a package is overridden only when the official pin makes `uv lock` fail or
breaks something this image needs, never to "update" it.
"""

from __future__ import annotations

import hashlib
import re
import sys
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).with_name("pyproject.toml")
BEGIN = "# BEGIN generated constraints (python3 images/airflow/gen-constraints.py)"
END = "# END generated constraints"

# name (normalised) -> the constraint that replaces the official one, and why.
OVERRIDES = {
    # The official file pins pandas 3.x (the newest, because nothing in Airflow caps it). PySpark 4.3
    # documents pandas >=2.2.0,<3.0.0, and images/jupyter and images/tests cap it the same way:
    # pandas 3 changes the Arrow/string behaviour that Spark Connect's toPandas() relies on. pandas is
    # not an Airflow dependency; it is here because pyspark-client requires it.
    "pandas": "pandas>=2.2.0,<3",
}

LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)==([A-Za-z0-9_.+!-]+)$")


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    (version,) = [d.split("==", 1)[1] for d in project["dependencies"] if d.startswith("apache-airflow==")]
    minor = project["requires-python"].removeprefix("==").removesuffix(".*")
    raw = Path(sys.argv[1]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    pins: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = LINE.match(line)
        if not m:
            print(f"unexpected line in the constraints file: {line!r}", file=sys.stderr)
            return 1
        pins[normalise(m.group(1))] = f"{m.group(1)}=={m.group(2)}"
    for name, replacement in OVERRIDES.items():
        if name not in pins:
            print(f"override for {name}, which the constraints file does not pin: remove it", file=sys.stderr)
            return 1
        pins[name] = replacement
    body = "\n".join(f'    "{pins[name]}",' for name in sorted(pins))
    block = (
        f"{BEGIN}\n"
        f"# source: https://raw.githubusercontent.com/apache/airflow/constraints-{version}/constraints-{minor}.txt\n"
        f"# sha256 of that file: {digest}\n"
        f"# {len(pins)} packages, {len(OVERRIDES)} overridden ({', '.join(sorted(OVERRIDES))}): "
        "see OVERRIDES in gen-constraints.py\n"
        f"constraint-dependencies = [\n{body}\n]\n"
        f"{END}"
    )
    text = PYPROJECT.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), re.S)
    if not pattern.search(text):
        print(f"{PYPROJECT} has no {BEGIN!r} ... {END!r} block", file=sys.stderr)
        return 1
    PYPROJECT.write_text(pattern.sub(lambda _m: block, text, count=1), encoding="utf-8")
    print(f"{PYPROJECT}: {len(pins)} constraints, sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
