"""The engine-lab dashboard of Superset (plan task 4.4), provisioned by provision.py on every `just up bi`.

What it creates, all idempotent and converged on every run:

* two virtual datasets on Trino, `bench_runs` and `bench_query_engine`, over the Delta table `bench.results` that
  the benchmark loader fills (through the read-only catalog `delta_ro`), limited to the scale factor 1 rounds;
* seven charts and one dashboard, "Engine lab", whose charts use the colours of the notebook
  (notebooks/examples/05_engine_lab.ipynb): the entity keeps its colour in every chart.

Which rows are charted (the same rule as the notebook): the LATEST complete `full-sf1` round of each scenario, that is
a round that finished (`round_complete`) and has validated runs whose scenario limits were confirmed
(`scenario_applied`). A run that failed is a result and is always kept; a validated run whose limits were not confirmed
is kept too but never charted as a time: the failures table lists it as "ok, scenario not confirmed". No round id is
written anywhere: when the rounds are deleted and run again, the dashboard follows. Smoke rounds are never charted.

The table may not exist when this runs (a fresh stack, or CI, where no round ever runs). So the datasets are created
WITHOUT reading the table: their columns come from the static lists below, never from `fetch_metadata`, and the SQL
is only run by Trino when a chart is drawn. Until the first round has been loaded, the charts show Trino's error "table
does not exist" (the dashboard says so in its first panel); the moment the loader creates the table they work, with no
second `just up bi`. The columns the SQL reads are the final ones of bench/flumendata_bench/load.py: the lists below
are checked against its COLUMNS by scripts/ci/check-bench-columns.py (part of `just lint`), so they cannot drift.

The form data of the charts, the layout and the native filter were written against Superset 6.1.0 (SUPERSET_VERSION
of versions.env); a newer Superset may rename a viz type or a control, so re-check this file on a bump (the object
tests of tests/test_10_superset.py export and re-import the dashboard through Superset's own importer).

Keep every Superset import inside a function: scripts/ci/check-bench-columns.py executes this module outside Superset.
"""

from __future__ import annotations

import json

TABLE = "delta_ro.bench.results"
DASHBOARD_TITLE = "Engine lab"
DASHBOARD_SLUG = "engine-lab"
DATASET_RUNS = "bench_runs"
DATASET_QUERY_ENGINE = "bench_query_engine"

# The palette of the notebook (same values, same order). Categorical slots are never cycled: at most three series.
SLOT1, SLOT2, SLOT3 = "#257de0", "#f47230", "#00b894"
SEQUENTIAL_SCHEME = "flumendata_blue"  # EXTRA_SEQUENTIAL_COLOR_SCHEMES of conf/superset/superset_config.py
CATEGORICAL_SCHEME = "flumendata_categorical"  # EXTRA_CATEGORICAL_COLOR_SCHEMES, the same file
# The colour follows the entity: 4x4 (the first scenario) and cold are slot 1, 4x8 and warm slot 2.
LABEL_COLORS = {"4x4": SLOT1, "4x8": SLOT2, "cold": SLOT1, "warm": SLOT2}

# The disclaimer of the TPC fair-use policy (plan decision D7), word for word, with the names filled in.
DISCLAIMER = (
    "The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC "
    "Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification."
)
SHORT_DISCLAIMER = "Derived from TPC-H; not comparable to published TPC-H results."

# (name, Trino type) of EVERY column of the table, as bench/flumendata_bench/load.py writes them. The datasets are
# static (see the module docstring); scripts/ci/check-bench-columns.py compares this list with load.COLUMNS.
RESULT_COLUMNS: list[tuple[str, str]] = [
    ("round_id", "VARCHAR"), ("round_name", "VARCHAR"), ("round_started_at", "TIMESTAMP"),
    ("round_complete", "BOOLEAN"), ("run_id", "VARCHAR"), ("engine", "VARCHAR"), ("scale", "DOUBLE"),
    ("scenario", "VARCHAR"), ("query", "INTEGER"), ("rep", "INTEGER"), ("run_kind", "VARCHAR"),
    ("status", "VARCHAR"), ("stage", "VARCHAR"), ("error", "VARCHAR"), ("wall_s", "DOUBLE"), ("cpu_s", "DOUBLE"),
    ("peak_rss_mib", "DOUBLE"), ("cgroup_memory_peak_mib", "DOUBLE"), ("cgroup_memory_peak_scope", "VARCHAR"),
    ("rows", "BIGINT"), ("setup_s", "DOUBLE"), ("load_s", "DOUBLE"), ("scenario_applied", "BOOLEAN"),
    ("cpus", "INTEGER"), ("memory_bytes", "BIGINT"), ("engine_memory_bytes", "BIGINT"), ("data_access", "VARCHAR"),
    ("money_type", "VARCHAR"), ("query_variant", "VARCHAR"), ("source", "VARCHAR"), ("validation_status", "VARCHAR"),
    ("validation", "VARCHAR"), ("engine_versions", "VARCHAR"), ("settings", "VARCHAR"), ("harness_version", "VARCHAR"),
    ("queries_sha256", "VARCHAR"), ("package_sha256", "VARCHAR"), ("package_matches_creation", "BOOLEAN"),
    ("data_manifest_sha256", "VARCHAR"), ("data_reference_match", "BOOLEAN"), ("rustfs_mem_limit", "VARCHAR"),
    ("git_commit", "VARCHAR"), ("git_dirty", "BOOLEAN"), ("image", "VARCHAR"), ("image_revision", "VARCHAR"),
    ("round_file_sha256", "VARCHAR"), ("scenario_file_sha256", "VARCHAR"), ("host", "VARCHAR"),
    ("server_persistent", "BOOLEAN"),
    ("engine_wall_s", "DOUBLE"), ("engine_cpu_s", "DOUBLE"), ("engine_cgroup_peak_start_mib", "DOUBLE"),
    ("engine_cgroup_peak_end_mib", "DOUBLE"), ("engine_cgroup_peak_rose", "BOOLEAN"),
    ("server_jvm_used_peak_mib", "DOUBLE"), ("server_cgroup_peak_mib", "DOUBLE"), ("round_context", "VARCHAR"),
    ("engine_run", "VARCHAR"),
]
# The raw columns the SQL below reads (a subset of RESULT_COLUMNS). Checked by scripts/ci/check-bench-columns.py:
# every one is a column of load.COLUMNS, appears in the SQL, and no other column of load.COLUMNS appears in it.
REFERENCED_COLUMNS = (
    "round_name", "round_complete", "scenario", "scale", "round_id", "round_started_at", "scenario_applied", "status",
    "run_kind", "wall_s", "query", "engine", "server_persistent", "peak_rss_mib", "server_jvm_used_peak_mib",
    "server_cgroup_peak_mib",
)
# Columns computed by `bench_runs` on top of the table's own.
RUNS_EXTRA_COLUMNS: list[tuple[str, str]] = [
    ("kind", "VARCHAR"), ("unconfirmed", "BOOLEAN"), ("outcome", "VARCHAR"), ("process_rss_mib", "DOUBLE"),
    ("server_peak_mib", "DOUBLE"), ("server_label", "VARCHAR"),
]
QUERY_ENGINE_COLUMNS: list[tuple[str, str]] = [
    ("scenario", "VARCHAR"), ("scale", "DOUBLE"), ("engine", "VARCHAR"), ("query", "INTEGER"),
    ("query_label", "VARCHAR"), ("warm_s", "DOUBLE"), ("cold_s", "DOUBLE"), ("ratio_to_fastest", "DOUBLE"),
    ("log10_warm_s", "DOUBLE"), ("log10_ratio_to_fastest", "DOUBLE"), ("complete_engine", "VARCHAR"),
]


def log(message: str) -> None:
    print(f"superset-init: {message}", flush=True)


# ---- the SQL of the datasets ---------------------------------------------------------------------------------------

# Scale factor 1 only (the dashboard shows SF1; the notebook shows every scale). A failed run may carry no
# `scenario_applied` flag (an init error, or a kill of the engine-level process, leaves it unset), so the flag is
# asked of the validated runs only to choose the round: a failed run is a result and must stay in the selection. A
# validated run whose scenario is not confirmed stays too, flagged `unconfirmed` by bench_runs and never timed.
SELECTION = f"""WITH reference AS (
  SELECT * FROM {TABLE}
  WHERE round_name = 'full-sf1' AND coalesce(round_complete, false)
), latest AS (
  SELECT scenario, scale, max_by(round_id, round_started_at) AS round_id
  FROM reference WHERE coalesce(scenario_applied, false) AND coalesce(status, '') = 'ok'
  GROUP BY scenario, scale
), selected AS (
  SELECT r.* FROM reference r
  JOIN latest l ON r.scenario = l.scenario AND r.scale = l.scale AND r.round_id = l.round_id
)"""


def runs_sql() -> str:
    return f"""{SELECTION},
flagged AS (
  SELECT s.*, (coalesce(status, '') = 'ok' AND NOT coalesce(scenario_applied, false)) AS unconfirmed FROM selected s
)
SELECT f.*,
  CASE WHEN run_kind = 'warm' THEN 'warm' ELSE 'cold' END AS kind,
  CASE WHEN coalesce(status, '') <> 'ok' THEN coalesce(status, 'unknown')
       WHEN unconfirmed THEN 'ok, scenario not confirmed' END AS outcome,
  CASE WHEN NOT coalesce(server_persistent, false) AND NOT unconfirmed THEN peak_rss_mib END AS process_rss_mib,
  CASE WHEN NOT unconfirmed THEN
    CASE engine WHEN 'trino' THEN server_jvm_used_peak_mib WHEN 'spark_connect' THEN server_cgroup_peak_mib END
  END AS server_peak_mib,
  CASE engine
    WHEN 'trino' THEN 'trino (JVM heap + non-heap, sampled)'
    WHEN 'spark_connect' THEN 'spark_connect (workers'' cgroups, cumulative; driver not counted)'
  END AS server_label
FROM flagged f"""


def query_engine_sql() -> str:
    # Per (scenario, scale, engine, query): the median of the warm runs and the cold run (repetition 1), of the runs
    # whose answer was validated (status ok) in a confirmed scenario. Median of n values: the mean of the two middle
    # ones (Trino arrays are 1-based).
    return f"""{SELECTION},
timed AS (
  SELECT scenario, scale, engine, query,
         CASE WHEN run_kind = 'warm' THEN 'warm' ELSE 'cold' END AS kind,
         array_sort(array_agg(wall_s)) AS a
  FROM selected WHERE coalesce(status, '') = 'ok' AND coalesce(scenario_applied, false) AND wall_s IS NOT NULL
  GROUP BY scenario, scale, engine, query, CASE WHEN run_kind = 'warm' THEN 'warm' ELSE 'cold' END
), med AS (
  SELECT scenario, scale, engine, query, kind, (a[(cardinality(a) + 1) / 2] + a[cardinality(a) / 2 + 1]) / 2 AS t
  FROM timed
), wide AS (
  SELECT scenario, scale, engine, query,
         max(CASE WHEN kind = 'warm' THEN t END) AS warm_s, max(CASE WHEN kind = 'cold' THEN t END) AS cold_s
  FROM med GROUP BY scenario, scale, engine, query
), n AS (
  SELECT scenario, scale, count(DISTINCT query) AS n_queries FROM selected GROUP BY scenario, scale
), ratios AS (
  SELECT w.*, n.n_queries,
         w.warm_s / min(w.warm_s) OVER (PARTITION BY w.scenario, w.scale, w.query) AS ratio_to_fastest,
         count(w.warm_s) OVER (PARTITION BY w.scenario, w.scale, w.engine) AS warm_n,
         count(w.cold_s) OVER (PARTITION BY w.scenario, w.scale, w.engine) AS cold_n
  FROM wide w JOIN n ON w.scenario = n.scenario AND w.scale = n.scale
)
SELECT scenario, scale, engine, query, format('Q%02d', query) AS query_label, warm_s, cold_s, ratio_to_fastest,
       log10(warm_s) AS log10_warm_s, log10(ratio_to_fastest) AS log10_ratio_to_fastest,
       CASE WHEN warm_n = n_queries AND cold_n = n_queries THEN 'yes' ELSE 'no' END AS complete_engine
FROM ratios"""


# ---- charts ----------------------------------------------------------------------------------------------------------


def metric(expression: str, label: str) -> dict:
    return {"expressionType": "SQL", "sqlExpression": expression, "label": label, "hasCustomLabel": True,
            "optionName": "metric_" + label.lower().replace(" ", "_")}


def where(expression: str) -> dict:
    return {"expressionType": "SQL", "sqlExpression": expression, "clause": "WHERE"}


def bar_form(dataset_id: int, *, x_axis: str, metrics: list[dict], groupby: list[str], filters: list[dict],
             x_title: str, y_title: str, sort_by_value: bool = True) -> dict:
    # A horizontal bar chart with the entity (engine) on the categorical axis; thin bars; one measure on the value axis.
    return {
        "datasource": f"{dataset_id}__table", "viz_type": "echarts_timeseries_bar", "x_axis": x_axis,
        "x_axis_sort": metrics[0]["label"] if sort_by_value else None, "x_axis_sort_asc": True,
        "x_axis_sort_series": "sum", "x_axis_sort_series_ascending": True,
        "metrics": metrics, "groupby": groupby, "adhoc_filters": filters, "orientation": "horizontal",
        "row_limit": 1000, "color_scheme": CATEGORICAL_SCHEME, "label_colors": LABEL_COLORS,
        "show_legend": len(groupby) > 0 or len(metrics) > 1, "legendType": "plain", "legendOrientation": "top",
        "show_value": False, "stack": None, "rich_tooltip": True, "zoomable": False, "truncateXAxis": False,
        "y_axis_format": "SMART_NUMBER", "logAxis": False, "minorTicks": False, "xAxisLabelRotation": 0,
        "x_axis_title": x_title, "y_axis_title": y_title, "x_axis_title_margin": 30, "y_axis_title_margin": 30,
        "y_axis_title_position": "Left", "bar_stacked": False, "forecastEnabled": False, "extra_form_data": {},
    }


def heatmap_form(dataset_id: int, *, value: dict, filters: list[dict]) -> dict:
    # Query on the vertical axis, engine on the horizontal one; one hue, light (fast) to dark (slow). The value is a
    # base-10 logarithm because the heatmap has no log scale and the times differ by orders of magnitude.
    return {
        "datasource": f"{dataset_id}__table", "viz_type": "heatmap_v2", "x_axis": "engine", "groupby": "query_label",
        "metric": value, "adhoc_filters": filters, "row_limit": 10000, "normalize_across": "heatmap",
        "legend_type": "continuous", "linear_color_scheme": SEQUENTIAL_SCHEME, "xscale_interval": 1,
        "yscale_interval": 1, "show_values": False, "show_percentage": False, "show_legend": True,
        "sort_x_axis": "alpha_asc", "sort_y_axis": "alpha_asc", "y_axis_format": "SMART_NUMBER",
        "left_margin": "auto", "bottom_margin": "auto", "extra_form_data": {},
    }


def table_form(dataset_id: int, *, columns: list[str], filters: list[dict]) -> dict:
    return {
        "datasource": f"{dataset_id}__table", "viz_type": "table", "query_mode": "raw", "all_columns": columns,
        "adhoc_filters": filters, "row_limit": 1000, "order_desc": True, "page_length": 25,
        "table_timestamp_format": "smart_date", "include_search": True, "show_cell_bars": False,
        "color_pn": False, "extra_form_data": {},
    }


def query_context(dataset_id: int, form: dict) -> dict:
    """The query context stored with a chart (what GET /api/v1/chart/<id>/data/ runs), built from its form data:
    the same columns, metrics and filters, without the presentation post-processing the browser adds."""
    filters = form.get("adhoc_filters", [])
    wheres = [f["sqlExpression"] for f in filters if f.get("expressionType") == "SQL"]
    if form["viz_type"] == "table":
        columns, metrics = list(form["all_columns"]), []
    elif form["viz_type"] == "heatmap_v2":
        columns, metrics = [form["x_axis"], form["groupby"]], [form["metric"]]
    else:
        columns, metrics = [form["x_axis"], *form.get("groupby", [])], list(form["metrics"])
    query = {
        "filters": [], "extras": {"having": "", "where": " AND ".join(f"({w})" for w in wheres)},
        "applied_time_extras": {}, "columns": columns, "metrics": metrics, "annotation_layers": [],
        "row_limit": form["row_limit"], "series_limit": 0, "order_desc": True, "url_params": {},
        "custom_params": {}, "custom_form_data": {},
    }
    return {"datasource": {"id": dataset_id, "type": "table"}, "force": False, "queries": [query],
            "form_data": form, "result_format": "json", "result_type": "full"}


# ---- Superset objects ------------------------------------------------------------------------------------------------


def ensure_dataset(db, database, owner, name: str, sql: str, columns: list[tuple[str, str]], description: str):
    """A virtual dataset whose columns are given, not read from Trino (the table may not exist)."""
    from superset.connectors.sqla.models import SqlaTable, TableColumn

    dataset = db.session.query(SqlaTable).filter_by(database_id=database.id, table_name=name, schema=None).one_or_none()
    created = dataset is None
    if created:
        dataset = SqlaTable(table_name=name, schema=None, database=database)
        db.session.add(dataset)
    dataset.sql = sql
    dataset.description = description
    if owner is not None and owner not in dataset.owners:
        dataset.owners = [*dataset.owners, owner]
    have = {c.column_name: c for c in dataset.columns}
    for column_name, column_type in columns:
        column = have.get(column_name)
        if column is None:
            dataset.columns.append(TableColumn(column_name=column_name, type=column_type, groupby=True,
                                               filterable=True, is_dttm=column_type == "TIMESTAMP"))
        else:
            column.type = column_type
    wanted = {name_ for name_, _ in columns}
    for column_name, column in have.items():
        if column_name not in wanted:
            db.session.delete(column)
    db.session.commit()
    log(f"dataset '{name}' {'created' if created else 'refreshed'} ({len(columns)} columns, none read from Trino)")
    return dataset


def ensure_chart(db, owner, dataset, name: str, form: dict, description: str):
    from superset.models.slice import Slice

    chart = (db.session.query(Slice)
             .filter_by(slice_name=name, datasource_id=dataset.id, datasource_type="table").one_or_none())
    created = chart is None
    if created:
        chart = Slice(slice_name=name, datasource_id=dataset.id, datasource_type="table")
        db.session.add(chart)
        db.session.flush()
    form = {**form, "slice_id": chart.id}
    chart.viz_type = form["viz_type"]
    chart.params = json.dumps(form)
    chart.query_context = json.dumps(query_context(dataset.id, form))
    chart.description = f"{description} {SHORT_DISCLAIMER}"
    if hasattr(chart, "query_context_generation"):
        chart.query_context_generation = True
    if owner is not None and owner not in chart.owners:
        chart.owners = [*chart.owners, owner]
    db.session.commit()
    return chart


def layout(rows: list[list[tuple]]) -> dict:
    """The dashboard grid. A row is a list of ("chart", chart, width, height) or ("markdown", text, width, height)."""
    grid = {"DASHBOARD_VERSION_KEY": "v2", "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
            "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
            "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": DASHBOARD_TITLE}}}
    for r, row in enumerate(rows, start=1):
        row_id = f"ROW-{r}"
        grid["GRID_ID"]["children"].append(row_id)
        children = []
        for c, (kind, payload, width, height) in enumerate(row, start=1):
            node_id = f"{kind.upper()}-{r}-{c}"
            children.append(node_id)
            if kind == "chart":
                # `uuid`: what Superset's importer matches a layout node to its chart with (without it, an exported and
                # imported dashboard gets a second, random node for every chart).
                meta = {"width": width, "height": height, "chartId": payload.id, "sliceName": payload.slice_name,
                        "uuid": str(payload.uuid)}
                node_type = "CHART"
            else:
                meta = {"width": width, "height": height, "code": payload}
                node_type = "MARKDOWN"
            grid[node_id] = {"type": node_type, "id": node_id, "children": [],
                             "parents": ["ROOT_ID", "GRID_ID", row_id], "meta": meta}
        grid[row_id] = {"type": "ROW", "id": row_id, "children": children, "parents": ["ROOT_ID", "GRID_ID"],
                        "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    return grid


INTRO = f"""## FlumenData engine lab

Nine engines (DuckDB, DataFusion, Polars, Sail, Daft, pandas, Spark local, Spark Connect, Trino) on data and queries
derived from TPC-H at scale factor 1, in one scenario of CPU and memory (`4x4` or `4x8`: CPUs x GiB). This dashboard
shows **SF1**; the notebook shows every scale. The charts show the **latest complete `full-sf1` round** of each
scenario; smoke rounds are never charted.

**{DISCLAIMER}** Read it as a comparison between engines on one machine, never as TPC-H results.

**Deviations from the specification.** The data is generated by `tpchgen-cli` (an open-source reimplementation of
TPC-H's `dbgen`) as Parquet files that every engine reads from RustFS (S3). The SQL engines run one common SQL text,
which differs from the specification only in portable forms (date literals instead of interval arithmetic, `substr`, a
CTE instead of Q15's view, and column names in Q13 and Q18); Daft runs rewritten SQL for Q15, Q21 and Q22; pandas and
Polars run hand-written DataFrame translations of the 22 queries. The queries use the fixed validation substitution
parameters of the specification (no QGen-generated parameters). There are no refresh functions, no throughput metric
and every query runs in a process of its own.

**Which charts follow the Scenario filter** (required; the first scenario in name order, `4x4` before `4x8`, when
nothing is picked): the two grids and "Cold against warm". "Total warm time" and both memory charts show both
scenarios side by side (blue `4x4`, orange `4x8`); the failures table lists both without colours. Heatmap values are
base-10 logarithms (0 = 1 s or the fastest engine, 1 = ten times more), light is fast and dark is slow; an empty cell
is a query with no validated warm time in a confirmed scenario (see the table at the bottom).

**How to read it.** *Warm* is the median of repetitions 2 and 3. *Cold* is repetition 1: for the engines inside the
runner, a fresh process; for Spark Connect and Trino, the first run of the query from a new client session on a
server that has already run SQL (the runner sends it one untimed warm-up statement right before its turn). What a new
session sets up again, and what the query's first run prepares that its repetitions reuse (its generated code), is in
the cold time, so for the servers the line shows what a new client session and a query's first run cost: compare it
with the other server, not with the engines in the runner.
On every host cold means a fresh process, not an empty cache, and on WSL2 even the first read can come from the
Windows host's cache. Only validated answers have a time. A failed, timed-out (`error` with `stage = process`),
invalid or unvalidated run is a result, and so is an `ok` run whose scenario limits were not confirmed: all of them
are in the table at the bottom. pandas and Daft hold the tables in memory and compute money as float64. Memory is the
peak resident set of the process tree (sampled every 50 ms) for the engines inside the runner, and a different figure
for each server (Trino: sampled JVM heap + non-heap; Spark: the workers' cumulative cgroup peaks, page cache
included, so a bar at the worker's limit means the cgroup was full; the Spark driver, the spark-connect container, is
not counted).

**This dashboard is rebuilt on every `just up bi`**: edits to its charts and datasets, calculated columns and charts you
add to it are lost. Use "Save as" or duplicate a chart or the dashboard to keep a change. Chart data is cached for 5
minutes: refresh the dashboard after a new round. If the charts say that the table does not exist, no round has been
run yet: `just bench-data 1`, `just bench-scenario 4x4`, `just bench full-sf1 4x4`. The notebook
`examples/05_engine_lab.ipynb` in JupyterLab shows the same data in more detail."""


def ensure_dashboard(db, owner, charts: dict, dataset_ids: dict):
    from superset.models.dashboard import Dashboard

    dashboard = db.session.query(Dashboard).filter_by(slug=DASHBOARD_SLUG).one_or_none()
    created = dashboard is None
    if created:
        dashboard = Dashboard(dashboard_title=DASHBOARD_TITLE, slug=DASHBOARD_SLUG)
        db.session.add(dashboard)
    rows = [
        [("markdown", INTRO, 12, 62)],
        [("chart", charts["time"], 6, 62), ("chart", charts["ratio"], 6, 62)],
        [("chart", charts["total"], 6, 40), ("chart", charts["cold_warm"], 6, 40)],
        [("chart", charts["mem_runner"], 6, 40), ("chart", charts["mem_server"], 6, 40)],
        [("chart", charts["failed"], 12, 50)],
    ]
    # The scenario filter does not apply to the charts that put the scenarios side by side, nor to the failures table.
    unfiltered = [charts[k].id for k in ("total", "mem_runner", "mem_server", "failed")]
    filtered = [charts[k].id for k in ("time", "ratio", "cold_warm")]
    scenario_filter = {
        "id": "NATIVE_FILTER-scenario", "name": "Scenario", "filterType": "filter_select", "type": "NATIVE_FILTER",
        "description": "The CPU x memory scenario of the round (4x4 or 4x8); the first one when nothing is picked.",
        "targets": [{"datasetId": dataset_ids[DATASET_QUERY_ENGINE], "column": {"name": "scenario"}}],
        # sortAscending: the first scenario is the smallest one in the order of the names (4x4 before 4x8).
        "controlValues": {"multiSelect": False, "enableEmptyFilter": True, "defaultToFirstItem": True,
                          "inverseSelection": False, "searchAllOptions": False, "sortAscending": True},
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": unfiltered},
        "chartsInScope": filtered,
    }
    dashboard.position_json = json.dumps(layout(rows))
    dashboard.json_metadata = json.dumps({
        "color_scheme": CATEGORICAL_SCHEME, "label_colors": LABEL_COLORS, "shared_label_colors": [],
        "map_label_colors": LABEL_COLORS, "color_scheme_domain": [], "refresh_frequency": 0,
        "expanded_slices": {str(chart.id): True for chart in charts.values()},
        "timed_refresh_immune_slices": [], "default_filters": "{}", "chart_configuration": {},
        "native_filter_configuration": [scenario_filter], "filter_scopes": {},
    })
    dashboard.description = "Results of the engine lab (Delta table bench.results), derived from TPC-H."
    dashboard.published = True
    dashboard.slices = list(charts.values())
    if owner is not None and owner not in dashboard.owners:
        dashboard.owners = [*dashboard.owners, owner]
    db.session.commit()
    log(f"dashboard '{DASHBOARD_TITLE}' {'created' if created else 'refreshed'} with {len(charts)} charts")
    return dashboard


def provision(db, database, owner) -> None:
    """Datasets, charts and the dashboard of the engine lab. Nothing here needs bench.results to exist."""
    runs = ensure_dataset(
        db, database, owner, DATASET_RUNS, runs_sql(), RESULT_COLUMNS + RUNS_EXTRA_COLUMNS,
        "Every run of the latest complete full-sf1 round of each scenario (bench.results).")
    per_query = ensure_dataset(
        db, database, owner, DATASET_QUERY_ENGINE, query_engine_sql(), QUERY_ENGINE_COLUMNS,
        "Warm and cold time per scenario, engine and query, and the ratio to the fastest engine.")
    complete = where("complete_engine = 'yes'")
    charts = {
        "time": ensure_chart(
            db, owner, per_query, "Warm time per query and engine",
            heatmap_form(per_query.id, value=metric("MAX(log10_warm_s)", "log10 of warm time (s)"), filters=[]),
            "For the scenario picked in the filter. Colour: base-10 logarithm of the warm time in seconds (0 = 1 s, "
            "-1 = 0.1 s, 1 = 10 s). Light is fast, dark is slow; an empty cell is a query with no validated warm "
            "time in a confirmed scenario (see the table at the bottom)."),
        "ratio": ensure_chart(
            db, owner, per_query, "Ratio to the fastest engine",
            heatmap_form(per_query.id, value=metric("MAX(log10_ratio_to_fastest)", "log10 of ratio to fastest"),
                         filters=[]),
            "For the scenario picked in the filter. Colour: base-10 logarithm of the warm time divided by the "
            "fastest engine's time on that query (0 = the fastest, 1 = ten times slower)."),
        "total": ensure_chart(
            db, owner, per_query, "Total warm time by engine",
            bar_form(per_query.id, x_axis="engine", metrics=[metric("SUM(warm_s)", "total warm time (s)")],
                     groupby=["scenario"], filters=[complete], x_title="engine",
                     y_title="seconds (sum of all queries)"),
            "Sum of the warm times of every query, only for engines that answered all of them; the two scenarios "
            "side by side (blue 4x4, orange 4x8). An engine with no bar did not answer every query."),
        "cold_warm": ensure_chart(
            db, owner, per_query, "Cold against warm",
            bar_form(per_query.id, x_axis="engine",
                     metrics=[metric("SUM(cold_s)", "cold"), metric("SUM(warm_s)", "warm")], groupby=[],
                     filters=[complete], x_title="engine", y_title="seconds (sum of all queries)"),
            "For the scenario picked in the filter. Cold (blue) is repetition 1: a fresh process for the engines in "
            "the runner; for Spark Connect and Trino, the first run from a new client session on a server that has "
            "already run SQL (an untimed warm-up statement right before its turn); what a new session sets up again, "
            "and what the query's first run prepares that its repetitions reuse (its generated code), is in the cold "
            "time. Warm (orange) is the median of repetitions 2 and 3."),
        "mem_runner": ensure_chart(
            db, owner, runs, "Memory: engines inside the runner",
            bar_form(runs.id, x_axis="engine", metrics=[metric("MAX(process_rss_mib)", "peak resident memory (MiB)")],
                     groupby=["scenario"], filters=[where("process_rss_mib IS NOT NULL")], x_title="engine",
                     y_title="MiB (largest over the runs)"),
            "Both scenarios side by side (blue 4x4, orange 4x8). Largest resident set of the engine's process tree, "
            "sampled every 50 ms, over its runs."),
        "mem_server": ensure_chart(
            db, owner, runs, "Memory: servers",
            bar_form(runs.id, x_axis="server_label",
                     metrics=[metric("MAX(server_peak_mib)", "server memory peak (MiB)")],
                     groupby=["scenario"], filters=[where("server_peak_mib IS NOT NULL")], x_title="server",
                     y_title="MiB (the instrument differs per bar)"),
            "Both scenarios side by side (blue 4x4, orange 4x8). The figure the table keeps for each server: Trino's "
            "sampled JVM heap and non-heap; the sum of the Spark workers' cgroup peaks, cumulative since they "
            "started, page cache included (a bar at the worker's limit means the cgroup was full). The Spark driver "
            "(the spark-connect container) is not counted."),
        "failed": ensure_chart(
            db, owner, runs, "Failed, timed-out and invalid runs",
            table_form(runs.id, columns=["scenario", "engine", "query", "rep", "outcome", "stage", "error",
                                         "scenario_applied"],
                       filters=[where("outcome IS NOT NULL")]),
            "Runs without a validated time: error (a timeout or a kill, such as out of memory, is an error with "
            "stage process), invalid, unvalidated, and ok runs whose scenario limits were not confirmed. They are "
            "results, not omissions."),
    }
    ensure_dashboard(db, owner, charts, {DATASET_QUERY_ENGINE: per_query.id, DATASET_RUNS: runs.id})
