"""Static check: the columns of bench.results that the engine-lab analysis reads are the columns the loader writes.

Three hand-kept lists describe the table outside bench/flumendata_bench/load.py (its COLUMNS is the source of truth):

* images/superset/provision_bench.py: RESULT_COLUMNS (every column, with its Trino type), REFERENCED_COLUMNS (the raw
  columns its SQL reads) and the SQL itself;
* notebooks/examples/05_engine_lab.ipynb: WANTED, NUMBERS and FLAGS (the columns the notebook reads).

This check fails when they drift: a name that is not in load.COLUMNS, a type that differs, a column that
load.COLUMNS has and RESULT_COLUMNS lacks, or a SQL that reads a column that REFERENCED_COLUMNS does not list
(or the reverse).
Standard library only (run by `just lint` through scripts/ci/py.sh).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # importing provision_bench must leave no __pycache__ in images/superset

ROOT = Path(__file__).resolve().parents[2]
SPARK_TO_TRINO = {"string": "VARCHAR", "double": "DOUBLE", "int": "INTEGER", "bigint": "BIGINT", "boolean": "BOOLEAN",
                  "timestamp": "TIMESTAMP"}


def literal_assignment(tree: ast.AST, name: str):
    for node in ast.walk(tree):
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        if isinstance(target, ast.Name) and target.id == name and node.value is not None:
            return ast.literal_eval(node.value)
    raise SystemExit(f"check-bench-columns: {name} not found")


def info_columns(tree: ast.AST) -> set[str]:
    """The names in `info = [k for k in ("a", "b", ...) if k in sel]` of the notebook."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "info" and isinstance(node.value, ast.ListComp)):
            return set(ast.literal_eval(node.value.generators[0].iter))
    raise SystemExit("check-bench-columns: the notebook's `info` list was not found")


def trino_type(kind: str, name: str, problems: list[str]) -> str | None:
    if kind not in SPARK_TO_TRINO:
        problems.append(f"load.COLUMNS types {name} as {kind!r}, which this check has no Trino type for "
                        "(add it to SPARK_TO_TRINO)")
        return None
    return SPARK_TO_TRINO[kind]


def main() -> int:
    problems: list[str] = []
    load = ast.parse((ROOT / "bench/flumendata_bench/load.py").read_text(encoding="utf-8"))
    columns = dict(literal_assignment(load, "COLUMNS"))

    spec = importlib.util.spec_from_file_location("provision_bench", ROOT / "images/superset/provision_bench.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    result_columns = dict(module.RESULT_COLUMNS)
    for name, kind in module.RESULT_COLUMNS:
        if name not in columns:
            problems.append(f"provision_bench.RESULT_COLUMNS has {name}, which load.COLUMNS does not")
        else:
            expected = trino_type(columns[name], name, problems)
            if expected is not None and expected != kind:
                problems.append(f"provision_bench.RESULT_COLUMNS types {name} as {kind}, load.COLUMNS says "
                                f"{columns[name]}")
    for name in columns:
        if name not in result_columns:
            problems.append(f"load.COLUMNS has {name}, provision_bench.RESULT_COLUMNS does not")

    referenced = set(module.REFERENCED_COLUMNS)
    for name in sorted(referenced - set(columns)):
        problems.append(f"provision_bench.REFERENCED_COLUMNS has {name}, which load.COLUMNS does not")
    used: set[str] = set()
    for sql in (module.runs_sql(), module.query_engine_sql()):
        words = set(re.findall(r"[a-z_][a-z_0-9]*", re.sub(r"'[^']*'", "''", sql)))
        used |= words & set(columns)
    for name in sorted(used - referenced):
        problems.append(f"the dataset SQL reads {name}, which provision_bench.REFERENCED_COLUMNS does not list")
    for name in sorted(referenced - used):
        problems.append(f"provision_bench.REFERENCED_COLUMNS lists {name}, which the dataset SQL does not read")

    notebook = json.loads((ROOT / "notebooks/examples/05_engine_lab.ipynb").read_text(encoding="utf-8"))
    source = "\n".join("".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code")
    tree = ast.parse(source)
    wanted = set(literal_assignment(tree, "WANTED"))
    for list_name in ("WANTED", "NUMBERS", "FLAGS"):
        for name in literal_assignment(tree, list_name):
            if name not in columns:
                problems.append(f"the notebook's {list_name} has {name}, which load.COLUMNS does not")
    # The notebook also names columns outside those lists: SERVER_COLUMN (a dict) and `info` (a comprehension over a
    # tuple). They must be columns of load.COLUMNS, and the notebook must read them (WANTED).
    named = {"SERVER_COLUMN": set(literal_assignment(tree, "SERVER_COLUMN").values()), "info": info_columns(tree)}
    for source_name, names in named.items():
        for name in sorted(names):
            if name not in columns:
                problems.append(f"the notebook's {source_name} names {name}, which load.COLUMNS does not")
            elif name not in wanted:
                problems.append(f"the notebook's {source_name} names {name}, which its WANTED list does not read")

    if problems:
        print("check-bench-columns: FAILED", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print(f"check-bench-columns: ok ({len(columns)} columns in load.COLUMNS; dataset SQL reads {len(used)}; "
          "the notebook's lists are subsets)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
