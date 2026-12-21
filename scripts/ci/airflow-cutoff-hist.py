"""The tables of the medallion pipeline, for scripts/ci/airflow-cutoff.sh (runs in the tests container).

  airflow-cutoff-hist.py snapshot            prints one line, `SNAPSHOT {"table": version, ...}`
  airflow-cutoff-hist.py check '<snapshot>' <epoch of the first action of the new run>
                                             lists the commits made after the snapshot, tells the old run from
                                             the new one, and prints `RESULT PASS` or `RESULT FAIL <why>`

A cut-off run is followed by a complete new run. The new run starts at the given second (the first line of its task
log: `setup: CREATE DATABASE ...`, after the wait of the new writer). Per table, the commits from then on must be
exactly `[TRUNCATE,] WRITE` of the new run, in version order; the TRUNCATE is missing when the table was empty
(TRUNCATE of an empty table makes no commit). Any other commit in that window is an old commit that landed after
the new run started. Commit stamps have a resolution of one second (the mtime of the commit file), so the window
starts one second early.

PASS needs both: (1) no such late old commit (an old append that lands after the new TRUNCATE doubles rows);
(2) the figures of tests/test_08_pipelines.py hold: 312, 294, 31 and 30 rows, and one row per key.
"""

import json
import sys
from datetime import UTC, datetime

from pyspark.sql import SparkSession

#: table -> (rows, key columns or None); the figures of tests/test_08_pipelines.py
EXPECTED = {
    "medallion_bronze.orders_raw": (312, None),
    "medallion_silver.orders": (294, ["order_id"]),
    "medallion_gold.daily_sales": (31, ["order_date"]),
    "medallion_gold.sales_by_country_product": (30, ["country", "product"]),
}

spark = SparkSession.builder.remote("sc://spark-connect:15002").getOrCreate()


def history(table):
    rows = spark.sql(f"DESCRIBE HISTORY {table}").selectExpr("version", "unix_millis(timestamp) AS ms", "operation")
    return sorted((r["version"], r["ms"] // 1000, r["operation"]) for r in rows.collect())


if sys.argv[1] == "snapshot":
    print("SNAPSHOT", json.dumps({t: history(t)[-1][0] for t in EXPECTED}))
    sys.exit(0)

before = json.loads(sys.argv[2])
start = int(float(sys.argv[3])) - 1 if len(sys.argv) > 3 else None
commits = []  # (stamp second, table, version, operation, who)
for table in EXPECTED:
    mine = [c for c in history(table) if c[0] > before[table] and c[2] in ("TRUNCATE", "WRITE")]
    # The new run starts at second `start` (the first line of its task log). What was committed before that is the
    # old run's. In the window of the new run a table gets exactly: [TRUNCATE,] WRITE. The TRUNCATE is missing when
    # the table is empty (the old run truncated it and was cut before its append: TRUNCATE of an empty table makes
    # no commit). Anything else in the window is an old commit that landed after the new run started.
    window = [c for c in mine if start is not None and c[1] >= start]
    two = len(window) > 1 and window[-2][2] == "TRUNCATE" and window[-1][2] == "WRITE"
    expected = window[-2:] if two else window[-1:]
    for version, second, op in mine:
        who = "new" if (version, second, op) in expected else ("late" if (version, second, op) in window else "old")
        commits.append((second, table, version, op, who))
commits.sort()
problems = []
for second, table, version, op, who in commits:
    if who == "late":
        problems.append(f"old commit {table} v{version} {op} at second {second}, after the new run started")
    mark = "  <-- LATE: an old commit after the new run started" if who == "late" else ""
    print(f"COMMIT {datetime.fromtimestamp(second, UTC):%H:%M:%S} {who} {table} v{version} {op}{mark}")
for table, (want, key) in EXPECTED.items():
    frame = spark.table(table)
    n = frame.count()
    distinct = frame.select(*key).distinct().count() if key else n
    ok = n == want and distinct == n
    print(f"FIGURE {table}: {n} rows (expected {want}), {distinct} distinct keys {'ok' if ok else 'WRONG'}")
    if not ok:
        problems.append(f"{table}: {n} rows, {distinct} distinct keys, expected {want}")
print("RESULT PASS" if not problems else "RESULT FAIL " + "; ".join(problems))
sys.exit(1 if problems else 0)
