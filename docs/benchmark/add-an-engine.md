# Add an engine

The engine lab is built so that a tenth engine, or a different workload, is a small change: the budget, the scenarios, the rounds, the validation, the results table, the notebook and the dashboard do not know which engines exist. This page lists what an adapter must do, where to register it, which pins and tests it needs, and, in the last section, how to run the lab on your own data. Read the [methodology](methodology.md) first: an engine that does not follow its fairness rules is not comparable.

## The engine interface {#interface}

An engine is a class of `bench/flumendata_bench/engines/` that extends `Engine` (`bench/flumendata_bench/engine.py`). An engine that runs SQL extends `SqlEngine` and implements `execute_sql`; one that runs its own code (Polars, pandas) implements `run_query`.

| Member | What it does |
|---|---|
| `name` | The name used in round files, in `engines/__init__.py` and in the `engine` column |
| `setup()` | Starts the session, the connection or the in-process server. Must be safe to call `teardown` after a failure here |
| `load()` | Makes the eight tables queryable: registers the files, or reads them into memory. Timed apart from the queries (`setup_s`, `load_s`) |
| `run_query(n)` | Runs query `n` and returns the whole answer as a `Result` (column names and rows of Python values) |
| `teardown()` | Releases what `setup` started |
| `versions()` | The engine's version and the versions of the client libraries it runs through |
| `settings()` | The effective settings: thread count, memory cap, anything that decides how the engine ran |
| `data_access` | `lazy` if every query reads the files, `in_memory` if `load` reads them once |
| `money_type` | `decimal` if the engine computes on the input's types, `float64` if it cannot |
| `needs_stack` | `True` if the engine runs in another container (a cluster or a server) |
| `sql_dialect` | The directory under `bench/queries/sql/` that holds this engine's SQL variants, or none |

The life cycle of one engine in one process:

```python
engine = Engine(scenario, source)
engine.setup()
engine.load()
result = engine.run_query(1)
engine.teardown()
```

## Add the engine in five steps {#steps}

1. **Add the dependency.** Put the package in `images/bench/pyproject.toml`, run `just lock bench` to update `images/bench/uv.lock` (with hashes), and `just build bench`. Python libraries are pinned in that lock and nowhere else. A binary or an extension that is not a Python package needs a version and a checksum in `versions.env` and an `ADD --checksum` in the Dockerfile; only the version-researcher edits `versions.env`, with evidence. The harness package `bench/pyproject.toml` has no dependencies of its own on purpose, and `just lint` checks it. Add the module to the import check of `images/bench/verify-build.sh`, so the build fails if it does not import.
2. **Write the adapter** in `bench/flumendata_bench/engines/<name>_engine.py`. It must:
    - set the thread count from `self.scenario.cpus` in the engine's own setting (the thread environment variables are set before the import, but an engine may need more);
    - set a memory cap from `self.scenario.engine_memory_bytes` if the engine has one;
    - read the data through `self.source`, which carries the S3 endpoint and the read-only key; never print, log or put the key in an error (the harness scrubs output, but do not depend on it);
    - ask `self.scratch(name)` for spill directories; they are on the scratch volume and are removed afterwards;
    - report its real settings in `settings()`, so the row shows what ran, not what was asked.
3. **Register it** in `ENGINES` of `bench/flumendata_bench/engines/__init__.py`, and put its name in `ORDER` of `bench/flumendata_bench/rounds.py` (engines inside the runner first, servers last; a name missing from `ORDER` runs last). A round file that lists a name missing from `ENGINES` is refused.
4. **Give it the queries.** An engine that speaks SQL uses the common files in `bench/queries/sql/`; where it cannot run one, add a variant `bench/queries/sql/<dialect>/qNN.sql` and set `sql_dialect`; the variant is named in `query_variant` on every row of that query, and the difference stays visible in the repository. An engine with its own code adds `bench/queries/<name>_q.py` with one function per query, as Polars and pandas do.
5. **List it in a round file** (next section), and add the tests ([Tests](#tests)).

If the engine runs in another container, set `needs_stack = True` and give the runner a check that the server is at the scenario's budget, in `bench/flumendata_bench/cluster.py` and the preflight of `bench/flumendata_bench/runner.py`, beside the ones for Spark and Trino. A server that cannot be checked is not a fair participant and the round must refuse it.

## A round file {#round-file}

A round is a YAML file in `bench/rounds/`. The DAG and `just bench` name the same file, so they run the same thing; nobody who can trigger the DAG can change what a round does.

```yaml
description: all engines, 22 queries, SF1, three repetitions
scales: [1]
engines: [duckdb, polars, spark_connect]
queries: 1-22
reps: 3
timeout_s: 900
only_scales:
  polars: [1]
```

| Key | Meaning |
|---|---|
| `description` | Text for people |
| `scales` | The scale factors: 1 or 10; each must exist in RustFS (`just bench-data`) |
| `engines` | The engines to run, from the registered names |
| `queries` | The queries: `1-22`, or a list such as `"1,3,6"` |
| `reps` | Repetitions of each query in one child process; at least 3 unless the round is a smoke round |
| `timeout_s` | Seconds one query child may run, all repetitions together; a killed child is a result |
| `only_scales` | Engines that run only at some scales (an engine with `data_access = in_memory` must be listed here when a larger scale is present) |
| `smoke` | `true` for a short round for tests; fewer than 3 repetitions are allowed |

The scenario is not in the file: it is the budget of the container that runs the round.

## Validation {#validation}

An adapter writes nothing for validation. The harness compares every answer with the reference read from the answer sets of DuckDB's `tpch` extension, with the tolerance and tie rules of the [methodology](methodology.md#validation). If the new engine returns a different shape, fix the adapter, not the comparison: an engine that needs a looser comparison needs an argument in a review first. The `agree` command of the harness runs two engines and shows how each compares with the official answer and with the other, which is the way to find out why one differs.

## Tests {#tests}

- **Unit and engine tests** run in the engine-lab image, at scale factor 0.01 and with no network: `bench/tests/test_engines_local.py` runs each engine that needs no server against all 22 official answers, `bench/tests/test_units.py` covers the harness pieces that need no engine (scenarios, the query catalogue, validation, the CLI, the secret scrubbing), `bench/tests/test_rounds.py` the rounds, the checks that refuse a round and the loader's mapping with the servers faked, and `bench/tests/test_dataframe_queries.py` the Polars and pandas translations against the official answers. Add the new engine to the first, and a test that its adapter reports honest `settings()` and never prints the key.
- **Server engines** are covered by the stack tests: a `smoke-servers` round through `just bench`, `tests/test_13_bench_data.py` (the data, the read-only key and the external tables through Spark Connect and Trino) and `tests/test_14_bench_results.py` (the loader against a real Delta table). CI also runs the `smoke` round through the benchmark DAG.
- **Run the unit tests** from the repository root, in the image with the limits of a runner and a scratch volume that allows executables (the native libraries of the JVM are loaded from it). Tests that start a JVM or a Rust server carry the `slow` marker:

```bash
SPARK_VERSION="$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
docker run --rm --network none --cpus 4 --memory 4g --user 10004:10004 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:size=1g,mode=1777 -v /data -e FD_BENCH_SCRATCH=/data \
  -v "$PWD/bench:/work/bench:ro" -w /work/bench "flumendata.local/bench:${SPARK_VERSION}" \
  /opt/python/bin/python -m pytest -q tests
```

- **`just lint`** checks the pins, the formats and the bilingual docs; run it before you send the change.

## Pins and updates {#pins}

Everything the new engine needs is pinned like the rest of the stack: Python packages in `images/bench/uv.lock` with hashes, binaries by checksum in `versions.env`, nothing downloaded when a container runs. Renovate proposes updates of the packages in `images/bench/pyproject.toml`; when the new engine ties its version to something else (as DuckDB ties the Python package to the extension build, and Daft caps pyarrow), add a rule to `renovate.json` with the reason. See [Compatibility](../reference/compatibility.md) for the pinned versions and the security conditions of the runner, and [ADR-009](../adr/0009-engine-benchmark.md) for the decisions.

## Benchmarking your own data {#own-data}

The lab is a tool for building data projects, not only for TPC-H. A real public dataset, such as the Auxílio Brasil payments of the Brazilian Portal da Transparência, can be run through it. No code for that exists in v2; this section says what you would replace and what already works.

**What to replace**

- **The data and its manifest.** Convert the files to Parquet, put them under a prefix of the `bench` bucket, register them as tables in the metastore, and write a manifest with the sha256 of every file, so a round can refuse changed data. The generator `images/bench/datagen.py` and its reference manifests are the model. The read-only key is limited to `bench/tpch/`; a different prefix means widening that policy in `storage-init`, which is a change to the security conditions and gets the review of one.
- **The queries.** Write the SQL files (and the DataFrame functions) of your workload. The harness numbers queries as integers from 1 to 22 (`bench/flumendata_bench/catalogue.py`), and the results table has an integer `query` column; a workload with other names or more queries needs a mapping, or a change to the catalogue and the table.
- **The validation of answers.** There is no official answer set for your data. Compute the reference with two independent engines that must agree (the `agree` command does this), and keep the answers out of the repository if the data is not yours to redistribute. A row without a reference is stored as `unvalidated`, which the notebook shows.

**What works as it is**

- The runner with the same budget for every engine, the scenarios `4x4` and `4x8`, the checks that refuse a round, cold and warm runs, the failures as results.
- The round files, `just bench`, `just bench-create` with the DAG, the loader and `just bench-export`.
- The results table `bench.results` with all its provenance fields.
- The notebook and the dashboard, which read the table. They select rounds named `full-sf1` and `full-sf10` by default; for a round with another name, set `ROUND_IDS` in the notebook, and extend the selection of the dashboard.

Check the licence and the privacy rules of any dataset before you load it: public data can still contain personal data.

## Related pages {#related}

- [Methodology](methodology.md): the rules your engine has to follow.
- [ADR-009: engine benchmark](../adr/0009-engine-benchmark.md): why the lab is built this way.
- [Commands](../configuration/commands.md): `just bench`, `just bench-data`, `just bench-scenario` and the rest.
