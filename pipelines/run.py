"""Entry point of the `pipeline` container: prepare the databases, then run spark-pipelines.

    run.py run     --spec /pipelines/<name>/spark-pipeline.yml [spark-pipelines options]
    run.py dry-run --spec /pipelines/<name>/spark-pipeline.yml

Spark Declarative Pipelines (in the Spark of SPARK_VERSION, as of task 2.2) creates tables
and materialized views but not the databases that hold them: a missing database stops the
run with SCHEMA_NOT_FOUND. A pipeline therefore lists its databases in `setup.sql`, next to
its spec, and this script creates them (through Spark Connect, like everything else) before
the CLI starts.

Rules of the example, enforced here: a statement in setup.sql must be exactly
`CREATE DATABASE IF NOT EXISTS <name> [COMMENT '<text>']`. Anything else, in particular a
LOCATION, is refused. A managed table of a database with an explicit LOCATION does not
work with this stack's Hive Metastore (docs/reference/known-limitations.md#explicit-location),
so pipelines keep the default place, the warehouse (s3a://lakehouse/warehouse/<name>.db).
This guards against mistakes in a pipeline you wrote; it is not a security boundary (the
Spark Connect session can run any SQL).

pyspark comes from one of two places, so that no version number is written in a compose file:
  * the Spark image (/opt/spark/python), when that directory exists (the `pipeline` container):
    this script puts it and the py4j zip on sys.path itself;
  * otherwise the pyspark that is installed in this interpreter (the Airflow image, which has
    `pyspark-client`, the same version as the server).
If neither exists the script stops. The CLI is `pyspark.pipelines.cli`, the module
bin/spark-pipelines starts, without the JVM launcher in front of it: the Connect server does the work.

SPARK_REMOTE may carry a `;session_id=<uuid>` parameter (the Airflow DAG sets one, so that the next writer
can cancel what this one left running on the server). The CLI uses it as it is, and
stops its session at the end; the setup statements use a connection of their own, without the
parameter, so that stopping it does not close the session id.
"""

import argparse
import glob
import importlib.util
import os
import re
import sys
from pathlib import Path

SPARK_PYTHON = "/opt/spark/python"


def _setup_path() -> None:
    if not Path(SPARK_PYTHON).is_dir():
        if importlib.util.find_spec("pyspark") is None:
            sys.exit(f"neither {SPARK_PYTHON} nor an installed pyspark found")
        return  # the installed pyspark (pyspark-client of the Airflow image)
    zips = glob.glob(f"{SPARK_PYTHON}/lib/py4j-*-src.zip")
    if len(zips) != 1:
        sys.exit(f"expected exactly one {SPARK_PYTHON}/lib/py4j-*-src.zip, found {zips}")
    sys.path[:0] = [SPARK_PYTHON, zips[0]]


_setup_path()

import pyspark  # noqa: E402
from pyspark.pipelines.cli import main  # noqa: E402
from pyspark.sql import SparkSession  # noqa: E402

# The COMMENT text may not contain a quote, a backslash or `$` (no ${...} substitution).
ALLOWED = re.compile(
    r"^CREATE\s+DATABASE\s+IF\s+NOT\s+EXISTS\s+[A-Za-z_][A-Za-z0-9_]*(\s+COMMENT\s+'[^'\\$]*')?$",
    re.IGNORECASE | re.ASCII,
)


def statements(path: Path) -> list[str]:
    lines = [line.split("--", 1)[0] for line in path.read_text().splitlines()]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def prepare(spec: Path) -> None:
    setup = spec.parent / "setup.sql"
    todo = statements(setup) if setup.is_file() else []
    for statement in todo:
        if not ALLOWED.match(" ".join(statement.split())):
            sys.exit(
                f"{setup}: refused: {statement!r} "
                "(only CREATE DATABASE IF NOT EXISTS <name> [COMMENT '...'], never a LOCATION)"
            )
    # A connection of its own: without a session_id, because spark.stop() below closes the session and the
    # server never accepts a closed session id again (the CLI that follows needs it).
    builder = SparkSession.builder
    remote = os.environ.get("SPARK_REMOTE", "")
    if ";session_id=" in remote:
        builder = builder.remote(re.sub(r";session_id=[^;]*", "", remote))
    spark = builder.getOrCreate()
    try:
        if pyspark.__version__ != spark.version:
            sys.exit(
                f"run.py: pyspark {pyspark.__version__} here is not the Spark {spark.version} of the Connect server: "
                "rebuild the image (`just build`) and recreate the containers"
            )
        for statement in todo:
            print(f"setup: {' '.join(statement.split())}", flush=True)
            spark.sql(statement)
    finally:
        spark.stop()


def parse(argv: list[str]) -> tuple[str, Path, list[str]]:
    """Return (command, spec, extra CLI options). Exactly one --spec, spelled in full."""
    parser = argparse.ArgumentParser(prog="run.py", allow_abbrev=False)
    parser.add_argument("command", choices=["run", "dry-run"])
    parser.add_argument("--spec", required=True)
    known, rest = parser.parse_known_args(argv)
    spec_tokens = [a for a in argv if a == "--spec" or a.startswith("--spec=")]
    if len(spec_tokens) != 1:
        sys.exit("run.py: give --spec exactly once")
    # The CLI's own parser accepts abbreviations: refuse any that would reach it as a second spec.
    for token in rest:
        name = token.split("=", 1)[0]
        if len(name) >= 3 and name.startswith("--") and "--spec".startswith(name):
            sys.exit(f"run.py: {token!r} is an abbreviation of --spec; write --spec in full, once")
    spec = Path(known.spec)
    if not spec.is_file():
        sys.exit(f"run.py: spec not found: {spec}")
    return known.command, spec, rest


if __name__ == "__main__":
    command, spec_file, extra = parse(sys.argv[1:])
    prepare(spec_file)
    # The spec whose setup.sql was just validated is the one the CLI runs.
    sys.argv = ["spark-pipelines", command, "--spec", str(spec_file), *extra]
    main()
