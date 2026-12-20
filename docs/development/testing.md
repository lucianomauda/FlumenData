# Testing and CI

Two kinds of checks protect the repository: **smoke tests** that exercise the running stack (`just test`), and **static and reproducibility checks** (lint, version pins, documentation parity, image builds, vulnerability scan) that need no stack. CI runs both on every push; everything it runs can be run locally with the same pinned tools.

## Smoke tests

The suite lives in `tests/` and runs with pytest inside a container, against the stack that is up. It checks what a user depends on, through the same entry points a user has: Spark Connect, the S3 API and, with the `sql` profile, Trino's HTTP API (`http://trino:8080`), with `bi`, Superset's HTTP API (`http://superset:8088`) and, with `orchestration`, Airflow's HTTP API (`http://airflow:8080`).

| Module | What it covers |
|---|---|
| `test_01_storage.py` | The S3 API with the workload key: put, get, ranges, listing and pagination, multipart upload and abort, copy; the key is least-privilege; the stack's buckets exist; conditional writes (`If-None-Match: *`) on an existing key get 412 and keep the first object, for `PUT` and for `CompleteMultipartUpload`, and 8 writers racing for the same new key over 25 rounds give exactly one winner per round (what Delta 4.5 commits rely on, [ADR-003](../adr/0003-spark-delta-connect.md#amendment-2026-12-15)) |
| `test_02_connect.py` | The Spark Connect session: client and server versions agree, the server runs the configuration the design depends on, Python workers match the client interpreter, DataFrame round trips, a clean error for invalid SQL |
| `test_03_delta.py` | Delta Lake: create, insert, update, delete, merge, time travel by version and timestamp, restore, schema enforcement and evolution, path-based tables, `OPTIMIZE`, `VACUUM`, `REORG TABLE ... APPLY (PURGE)` on a table with deletion vectors, properties and CTAS; and a real commit was written by the conditional log store (`io.delta.storage.S3LogStore`) |
| `test_04_catalog.py` | The Hive Metastore through the Hive client shim: databases, partitions, views, statistics, rename, truncate, drop and re-create, with the metadata transformer off; plus three strict `xfail` tests that pin the [explicit-`LOCATION` limitation](../reference/known-limitations.md#explicit-location) |
| `test_05_cluster.py` | Executors and where they run: tasks run on every active worker, a shuffle across executors, S3 reads from executors, a Parquet overwrite; and two configuration checks: the executors get the 256 KiB cache chunk (`spark.storage.unrollMemoryThreshold`) and the executor log rolling size is a number of bytes |
| `test_06_isolation.py` | Network isolation seen from a client: Spark Connect and RustFS are reachable and nothing of the engine network is |
| `test_07_jupyter.py` | JupyterLab seen from a client: `/login` is public, everything else (the API, and the `/git` and `/nbdime` pages and endpoints) refuses unauthenticated requests (a browser is sent to the login page), a token login does not exist, the wrong password is refused, a websocket from another origin and a POST without the XSRF token are refused, and the full VS Code "existing Jupyter server" flow works (login with the XSRF cookie, kernelspecs, start a kernel, run a Spark Connect query over the websocket, shut the kernel down). It fails, not skips, when `jupyterlab` is unreachable: run `just up` first |
| `test_08_pipelines.py` | Spark Declarative Pipelines: the medallion tables written by `just pipeline-run` (the three layers, row counts, silver cleaning, gold figures, Delta format, default database location), skipped until that recipe has run; and a small pipeline written by the test and run twice from the tests container into a smoke database: a dry run writes nothing, the second run gives the same rows, the tables are Delta |
| `test_09_trino.py` | Trino (profile `sql`), skipped as a whole when `trino` is not among the running services (and failing, not skipping, when it is listed but unreachable): exactly the catalogs `delta`, `delta_ro`, `hive`, `hive_ro`, `system` and `tpch` (and no runtime `CREATE CATALOG`), Trino reading what Spark wrote (a partitioned table, after update, delete and merge, with deletion vectors, time travel), the `hive` and `delta` catalogs redirecting to each other (a Delta table through `hive`, a Parquet table through `delta`), Trino writing (insert, create table, CTAS) with Spark reading the result back, the catalogs the `superset` user sees, the management interface (the system-information endpoints `/v1/thread` and `/v1/announce` are denied to `superset` and readable by the smoke-test user, and shutdown is denied to everybody; `/v1/node` does not exist in Trino 484, so it answers 404 to every user and cannot test the rules), and the read-only catalogs `delta_ro` and `hive_ro` refusing every write, table procedure and `CALL` even from the ordinary smoke-test user, for a Delta and a Parquet table |
| `test_10_superset.py` | Superset (profile `bi`), skipped as a whole when `superset` is not among the running services (and failing, not skipping, when it is listed but unreachable): the API refuses anonymous calls and a wrong password, the admin logs in with the password of `.env` (through the API and through the browser's login form), the login page sends a Content-Security-Policy without third parties, framing and sniffing protection and an `HttpOnly`, `SameSite=Lax` session cookie, no CORS headers, self-registration is off (there is no `POST /register/form` route), the refresh token lasts 12 hours, a request with an unknown `Host` is refused, CSRF protection is on, the provisioned Trino connection (to the read-only catalog `delta_ro`) exists with DML off and no password in its URI, a SQL Lab query and a chart query through the API return rows of the sample datasets, a write is refused by Superset, and Trino itself refuses every write (including `ALTER TABLE ... EXECUTE` table procedures, also inside `EXECUTE IMMEDIATE`) of its user `superset` in the read-only catalogs `delta_ro` and `hive_ro`, and any access of that user to the writable `delta` and `hive` (a table procedure there is refused too, and so is the `SET SESSION` that would point a read-only catalog at a writable one), while other users keep their access. The engine-lab dashboard is checked as well: it is provisioned with its seven charts, the TPC fair-use disclaimer and the Scenario filter, whose scope is exactly the charts that have a scenario; its export imports back into Superset's own importer and leaves it unchanged; a `PUT` of its own metadata and the list of its datasets are accepted; its datasets hard-code no round and no table that must exist; and its charts load with or without `bench.results`. Also covered: the refusal of `SET SESSION AUTHORIZATION`, SQL Lab's Stop button (the user stops its own queries and not another user's), and the refusal of a write or a table procedure sent from SQL Lab (with "allow DML" off, and on for that one test). Failed logins are throttled (429 with the guard's own text, also for the right password and with a forged `X-Forwarded-For`; only real failures count, never successful logins or posts without a CSRF token). A loop of wrong passwords sent through the login form alone, without any API login, reaches the guard's own 429 as well. The login-throttling tests come last and wait until the lock lifts |
| `test_11_airflow.py` | Airflow (profile `orchestration`), skipped as a whole when `airflow` is not among the running services (and failing, not skipping, when it is listed, running or restarting, and does not answer): the health endpoint reports the metadata database, scheduler, DAG processor and triggerer healthy; anonymous calls and a wrong password are refused; the admin logs in through the API and through the browser's login form (HttpOnly cookies); no import errors and no example DAGs; the interactive API documentation is off; a DAG run (the paused DAG `fdsmoke_connect` of `tests/airflow-dags`) succeeds and reaches Spark Connect, with the admin password in neither the task log nor the container log (`scripts/ci/check-airflow-log.sh`, run by `just test` after pytest); the login guard of `conf/airflow/flumendata_auth.py` answers an unknown `Host` with 400, the four API documentation pages with 404, sets `X-Frame-Options` and `X-Content-Type-Options` on every answer, and allows at most four password checks at once (each of the four password routes answers 429 after FAB's limit of five attempts per 40 seconds, a burst of 60 wrong passwords gets about ten guesses through at most, a forged `X-Forwarded-For` changes nothing, the lock expires on its own); a token and a browser cookie issued before a password change, and a cookie after the logout, are refused (a temporary user that the test creates and deletes: the admin's password is never changed). The tests that lock the address come last and wait for the lock to expire, so a second `just test` right after the first passes. |
| `test_12_dags.py` | The example DAGs and the Docker socket proxy (profile `orchestration`), skipped as a whole when `airflow` is not running: the four DAGs are parsed without an import error, created paused and tagged `example`, every writing task is in the pool `fd_writer` (one slot) with no Airflow retry; the tables they write are checked when they exist; the proxy refuses every call that is not inspect, logs, start or stop of one of the two runner names (`flumendata-bench-runner-1` and `flumendata-bench-runner-2-1`), and cannot be reached from the client network; the benchmark DAG runs end to end only when no runner container exists, and then its two runner tasks and the loader are skipped with a message that names `just bench-create` (the tests never start a real round: a runner that exists makes the test skip) |
| `test_12_retry_helper.py` | The helpers of the DAGs (`dags/fd_lib/spark.py`) without Airflow: only Delta conflicts are repeated, at most three times, and the writer's session is released and waited for |
| `test_13_bench_data.py` | The engine-lab data (profile `bench`): the read-only benchmark key reads and lists `s3://bench/tpch/` and is refused everything else (this part runs on every `just test`); and, skipped until `just bench-data` has run, the manifest of the files matches the objects in RustFS read with that key, the external tables `bench_tpch_sf<N>.<table>` answer the row counts through Spark Connect and, when Trino runs, through Trino, and both agree on a sum |
| `test_14_bench_results.py` | The loader of the engine lab against Spark Connect and Delta, on a table of the run's own database and synthetic rounds: loading twice duplicates nothing, a round loaded before it finished is completed by the next load, a complete round is not read again unless asked, a column an older loader did not write stays null, a badly typed round or a failed merge is skipped and named while the next round loads; and the real `bench.results`, when it exists, has the expected columns and no duplicate key (it is only read) |
| `test_16_unity_catalog.py` | Unity Catalog (profile `uc`, experimental), skipped as a whole when `unity-catalog` is not running and failing when it is listed but unreachable: through Spark Connect, the catalog `uc` is listed, a managed Delta table is created, updated, read with time travel and dropped under `s3://lakehouse/uc/` in a schema `fdsmoke_<run id>`, and the default catalog is still `spark_catalog` ([Unity Catalog](../services/unity-catalog.md)) |
| `test_90_large_data.py` | Large payloads through the shared Connect driver: a 56 MB upload works, an upload above the limit is rejected cleanly, a 256 MB `toPandas()` and a million-row `collect()`; and a serialized cache of about 2.9 GB, larger than the executor's storage memory, spills to disk without losing an executor (it fills that memory, so it is `large` too) |

Files run in name order, cheap checks first and the large module last, so a failure there cannot hide the other results. Two markers are defined in `tests/pytest.ini`:

- `large` marks the module that loads the shared driver and fills the executor's storage memory; `-m "not large"` skips it.
- `scale` marks the test that needs the second worker; it is skipped unless `spark-worker-2` is running.

`tests/pytest.ini` also sets `--tb=short`: the default long traceback prints the arguments of every frame, which would show the Superset admin password (the login helpers of `test_10` receive it) in a failure log. A single run can ask for a longer one knowingly: `just test --tb=long`.

A healthy run on the core stack, after `just pipeline-run` has run once, ends with everything passed except the skipped tests (`scale`; the whole Trino module when neither `sql` nor `bi` is up; the whole Superset module when `bi` is not up, even with `sql` up; the two Airflow modules (`test_11_airflow.py` and `test_12_dags.py`) when `orchestration` is not up; the whole Unity Catalog module (`test_16_unity_catalog.py`) when `uc` is not up; with `bi`, `orchestration` and `uc` up, only the `scale` test skips, and the table test of `example_pyspark_job` too, until that DAG has run) and three `xfailed` tests. Without `just pipeline-run`, the five medallion tests of `test_08` are skipped too. The `xfail` markers are **strict**: if the stack ever fixes the limitation, the test starts passing and the run fails until the marker (and the [known-limitations](../reference/known-limitations.md#explicit-location) entry) is removed. A single test may take up to 10 minutes before pytest gives up, because Spark waits for executors to start.

### Safety on a stack with your data

Every object a test creates lives in a database named `fdsmoke_<8 hex>` (at `s3a://lakehouse/fdsmoke/<run id>/` or in the warehouse) or under the S3 prefix `fdsmoke/<run id>/`, and teardown removes only those. The Airflow module also creates temporary `fdsmoke_*` users and a DAG run in Airflow: it removes them, but nothing cleans them after a crashed run. `just test` also runs the probe DAG `fdsmoke_proxy` and `example_benchmark_trigger`, and leaves the latter paused even if it was on. Leftovers of a crashed earlier run are removed only when they match the strict name pattern, carry the marker database property `flumendata.smoke` and are over an hour old. Run it on an idle stack or with `-m "not large"` ([why](../reference/known-limitations.md#busy-stack-tests)). `just pipeline-run`, which CI runs before the tests, is not a test: it writes the example's three `medallion_*` databases and keeps them, outside `fdsmoke_*`.

### The tests container

`just test` builds the image `flumendata.local/tests:<SPARK_VERSION>` when the local one is not current (locked client libraries only) and runs `docker compose --profile test run --rm --no-deps tests pytest ...`. The container is a one-shot that exists only while the tests run, and it is built to be a plain client:

- profile `test` (never started by `just up`, which refuses it), client network only, no published port, so the engine network is unreachable from it by construction;
- a non-root user (uid 10003), read-only root filesystem, a 256 MB `/tmp`, `cap_drop: ALL`, `no-new-privileges`, a 2 GiB limit;
- `tests/` and `dags/` mounted read-only, so editing a test needs no rebuild;
- the workload S3 key, never the root account; the server is `sc://spark-connect:15002` (and `http://trino:8080` when `sql` or `bi` is up);
- `JUPYTER_URL` (`http://jupyterlab:8888`) and `JUPYTER_PASSWORD`, for `test_07_jupyter.py` only: the password is passed to this container's environment so the tests can log in, as the user would;
- `SUPERSET_URL` (`http://superset:8088`), `SUPERSET_ADMIN_USER` and `SUPERSET_ADMIN_PASSWORD`, for `test_10_superset.py` only, for the same reason. The password is the value of `.env`: a password changed only in the Superset UI fails the login test, so use `just superset-password`.
- `AIRFLOW_URL` (`http://airflow:8080`), `AIRFLOW_ADMIN_USER` and `AIRFLOW_ADMIN_PASSWORD`, for `test_11_airflow.py` and `test_12_dags.py`, for the same reason. The password is the value of `.env`: a password changed only in the Airflow UI fails the login tests, so use `just airflow-password`.

Run the container only through its Compose service `tests`, in one of three ways: `just test`; its Compose equivalent ([installation](../getting-started/installation.md), offline option 2); or the quickstart client exactly as written. Never add `-p`/`--service-ports`, `-v`/`--mount`, `--user`, `--cap-add`, `--privileged` or `--network` to `run`. An interactive session runs only your own code, which must not feed untrusted input to `sqlite3`, `infocmp` or Perl.

These conditions are hard condition **H7** of the [compatibility page](../reference/compatibility.md): the scanner's accepted findings for this image hold only while they are kept ([known limitations](../reference/known-limitations.md#tests-image-findings)).

### Running the tests

```bash
just up
just pipeline-run
just test
just test -m "not large"
just test -k delta
just test test_03_delta.py
```

Arguments go to pytest. `just test` reads which Spark workers are running and tells the suite to expect tasks on each; with `just up scale` it expects two. It also passes the names of every running or restarting service as `TEST_RUNNING_SERVICES` (next to `TEST_EXPECTED_WORKERS`, in `compose/tests.yaml`): `just up bi` (which also starts Trino) makes it run the Trino and Superset modules (`just up sql` only the Trino one, `just up orchestration` only the Airflow one, `just up uc` only the Unity Catalog one), and a service that is listed but does not answer fails the run instead of skipping. A plain `pytest` run, without the variable, expects nothing optional. After pytest it runs `scripts/ci/check-hms-log.sh` and, when `airflow` is listed, `scripts/ci/check-airflow-log.sh`, even when a test failed, because the log often explains the failure.

### Sizing the conditional-write race

`test_01_storage.py` runs a race of 8 writers over 25 rounds. `TEST_RACE_WRITERS` and `TEST_RACE_ROUNDS` (passed through `compose/tests.yaml`, defaults 8 and 25) change its size from the shell, for a heavier run:

```bash
TEST_RACE_WRITERS=32 TEST_RACE_ROUNDS=400 just test -k race
```

### The metastore log check

`scripts/ci/check-hms-log.sh [service...]` (default: `hive-metastore`) fails when the service's log since its container started contains `ClassNotFoundException` or `NoClassDefFoundError`. The Hive image removes the jars the metastore does not need, and a class that something still asks for shows up only when that code path runs, which the suite does. It also fails when the log has fewer than five lines, since an empty log proves nothing.

### Measuring memory

`scripts/ci/measure-memory.sh` reports per-service memory in MiB:

```bash
scripts/ci/measure-memory.sh snapshot
scripts/ci/measure-memory.sh run -- just test
```

`snapshot` is one reading (idle, once the stack settled). `run` samples every 2 seconds while the command runs and prints, for each service: idle, peak, the kernel's high-water mark (`cgroup`), swap, the limit, container restarts and OOM kills. A service whose peak is at or above 90% of its limit is flagged `NEAR LIMIT`, and restarts and OOM kills are listed under the table as `ATTENTION`. A full `just test` can flag `spark-worker-1`: the spill test of the `large` module fills its limit (see `spark-worker-N` in the [plan](../roadmap/v2-plan.md)). A last line, `HOST`, has the highest sampled memory and swap in use on the whole machine while the command ran. In GitHub Actions the `HOST` and `ATTENTION` lines are annotations of the job too, which can be read without a login. The exit status is the command's. The memory figures in the [plan](../roadmap/v2-plan.md) and in [Host setup](../getting-started/host-setup.md) come from it.

### Airflow cut-off scenarios {#airflow-cutoff}

`just test` cannot stop or kill the `airflow` container (the tests container has no Compose and no Docker), so what happens when a task or a benchmark round is cut off is checked by hand, on a running stack, by a script that is not part of CI:

```bash
just up orchestration sql && just bench-create smoke 4x4
scripts/ci/airflow-cutoff.sh          # pipeline, benchmark or all (the default)
```

The stack must not be in a benchmark scenario (the case that expects the runner to refuse a round needs the defaults; `just up` puts them back). The benchmark part runs the real runner with the `smoke` round, and `BENCH_HOLD_SECONDS`, a test hook of the runner, keeps its container up for some seconds after the round so that a cut has time to land; the script sets it itself, and it is never set for a real round. It takes about 35 minutes (`pipeline` about 20, `benchmark` about 15; the argument runs only that part). It cuts the medallion pipeline while it writes, three ways (`docker kill` of `airflow`, `docker compose stop` of it, and "mark the task failed and trigger a new run at once"). It also marks a run failed while it waits for the writer before it: that run must never start its pipeline. A case passes only when no commit of the old run lands after the new run started, there is one row per key and the row counts of `test_08_pipelines.py` still hold, the Variable `fd_writer_session` is gone after the clean run, and the 30 s wait shows in the log. The `stop` case usually shows that a stop cuts nothing short: the scheduler gives running tasks 18 s, a pipeline on a warm cluster ends inside them, and the script prints `NOTE`. `kill` and "mark failed" are the cases that cut. A FAIL on "the old run was really cut" means that the run ended before the cut: run it again. For the benchmark it stops and kills `airflow` in the middle of a round (the new try attaches to the running runner, and one round only runs), lets a round end while `airflow` is down, marks the task failed or clears it, passes the time limit, makes the runner refuse a round (exit code 2, because the stack is not in a scenario), removes the container in the middle, and stops the proxy for a minute. It prints `PASS` or `FAIL` for every check and leaves the stack as it found it, except the Variable `fd_writer_session`, which an interrupted script leaves on purpose for the next writer. It writes only the tables of `example_medallion_pipeline`, which its own scenarios rebuild, so run it on a stack where those tables hold nothing you need.

Run it after a bump of Spark, Delta or Airflow (the cut-off behaviour depends on how Airflow resets a task and on what Spark Connect does with an interrupted write), and after a change to `dags/fd_lib/` or to the Docker proxy.

## Static checks

- **`scripts/check-pins.sh`** guards the single source of versions and secure defaults on every `just init`, `just up`, `just config`, `just scale-on`, `just pipeline-run`, `just pipeline-dry-run`, `just jupyter-password`, `just superset-password`, `just airflow-password`, `just dag-run`, `just bench-create` and `just test`. It fails when `.env` or the shell defines a key that `versions.env` owns, when an image of the resolved configuration is not pinned by digest, when `LOCAL_BIND_ADDRESS` is not loopback, when `PUBLIC_HOST` or the CORS origins contain `*`, when the resolved configuration publishes a port wrongly (an unauthenticated service on a non-loopback address, or any of PostgreSQL, the metastore or the Spark RPC ports at all), when a bind mount comes from outside the repository and `DATA_DIR`, when a service other than `docker-socket-proxy` names the Docker socket, and when the proxy's command, its one mount (`DOCKER_SOCKET`: an absolute path ending in `.sock`), its `internal` network or its dropped capabilities differ from what the repository declares. It prints keys and verdicts, never values.
- **`scripts/check-bilingual.py [root]`** checks that every `docs/**/*.md` has its `.pt.md` twin (and `README.md` its `README_PT.md`) with the same structure: heading levels, table sizes, code block languages and lengths, and links. It uses only the standard library.
- **`scripts/ci/lint.sh [check...]`** runs the lint and consistency checks in pinned tool containers: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch` (every stage of an image Dockerfile that has a `RUN` declares `ARG SOURCE_DATE_EPOCH` before it, and in every stage no `COPY --from` of a stage that has a `RUN` (directly or through the stages it is built from or copies from) comes before the stage's own first `RUN`; `COPY --link --from` is rejected, as are `RUN --mount=type=cache`, a `# syntax=` directive and a heredoc that is never terminated (a heredoc starts only at a word beginning with `<<`); a `$` reference in `FROM` or `COPY --from` is checked against every local stage it could match, so it fails closed; and the Dockerfiles checked are those of the bake targets. A cached build then cannot keep the file times of an older build. `scripts/ci/check-dockerfile-epoch.sh` points at the line; it is a cheap guard that cannot see everything, and the weekly stale-cache test is the final authority), `versions` (format and cross-checks of `versions.env`), `bench-columns` (the columns of `bench.results` that the engine-lab notebook and dashboard list or read match `COLUMNS` of `bench/flumendata_bench/load.py`, in name and type, so that a column cannot be renamed in one place only), `docs-versions` (the compatibility page agrees with `versions.env`), `bilingual`, `trivyignore`, `renovate`, `pins` (tests of `check-pins.sh`), `conf` (no runtime-download settings in `conf/`), `relock` (every `uv.lock` reproduces) and `mkdocs` (`mkdocs build --strict`, with anchor validation). No argument runs them all.

## Scripts in `scripts/ci/`

| Script | What it does |
|---|---|
| `lint.sh` | Runs the lint and consistency checks listed above |
| `py.sh` | Runs a command in the CI tools image (mkdocs, ruff, the Python checks), built from `tools/ci/uv.lock` |
| `lib.sh` | Helpers sourced by the others: repository root, `versions.env` lookups, running a tool image |
| `load-versions.sh` | Exports named `versions.env` keys to a GitHub Actions job, so workflows never repeat a version |
| `lint-versions.py` | Lints `versions.env`: format, digests and checksums, duplicated values that must agree |
| `check-docs-versions.py` | Checks that the compatibility pages agree with `versions.env` |
| `check-bench-columns.py` | Checks that the lists of `bench.results` columns in `images/superset/provision_bench.py` and in the notebook `05_engine_lab` agree with `COLUMNS` of `bench/flumendata_bench/load.py` (names and types) |
| `check-pins-remote.sh` | Network checks of `versions.env` (checksums for both architectures, image digests and platforms, and the sha256 of the Airflow constraints file) |
| `check-checksums.py` | Downloads every artifact `versions.env` has a checksum for and verifies it; a jar comes from Maven Central, or from Google's mirror when Central refuses |
| `check-image-index.py` | Validates the manifests of every `*_IMAGE`: digest matches, multi-arch index, amd64 and arm64 |
| `lock-tools.sh` | Regenerates `tools/ci/uv.lock` |
| `gen-trivyignore.sh`, `gen-trivyignore.py` | Generate `.trivyignore.yaml` from the accepted-risk table of the compatibility page |
| `scan.sh` | Verifies Trivy with cosign and scans the built images |
| `verify-signatures.sh` | cosign verification of the pinned third-party images that publish signatures |
| `bake-images.py`, `image-list.sh` | List the images of the default bake group |
| `image-record.py`, `record-images.sh` | Record and compare the digests of the images built from a commit |
| `build-plan.sh` | The build itself: the epoch and revision of each image from the commits that changed its inputs, the `versions.env` keys it uses (`plan`, `keys`), the bake run (`bake`) and the skip-if-current logic of `just up` and `just test` (`ensure`) |
| `build-cached.sh` | `just build` with one local cache directory per image (`read` imports it; `write` also exports a new one that replaces it) and the exact buildx filesystem grants (`--allow`) for those directories; it takes the jars from a mirror of Maven Central on odd attempts and from Central on even ones (same checksums, same image), tries again after a pause (up to 5 attempts) when a download that BuildKit makes itself fails (`ADD`, base images; HTTP 429 or 5xx, a broken connection, or wrong bytes, which end the build when both sources send them), and fails at once on anything else, a failed `RUN` step included; used by the `bake`, `scan` and `stack` jobs |
| `check-dockerfile-epoch.sh` | The static check behind `just lint dockerfile-epoch`; it also rejects an `ADD --checksum` after a `RUN` of its stage (downloads belong in a `FROM scratch` stage, so a new epoch does not fetch them again), an `ADD` of a URL without a checksum, and a `COPY --from` of a download stage in the last stage (it would keep the server's file time) |
| `check-dockerfile-apt.sh` | The static check behind `just lint dockerfile-apt`: every `apt-get update` in a Dockerfile carries `-o APT::Update::Error-Mode=any` |
| `repro-check.sh` | Rebuilds with `--no-cache` and requires the same digests as the cached build |
| `stale-cache-check.sh` | Builds each image with the cache at a new epoch and without cache at the same epoch, proves with a cache-only probe that the cache is present, requires the same digests and writes tars instead of loading images |
| `check-buildkit.sh` | Asserts that the buildx builder uses the pinned BuildKit |
| `check-tools.sh` | Compares Docker, Buildx and Compose with the pins (a warning; an error with `CI_STRICT_TOOLS=1`) |
| `install-docker.sh` | Installs the pinned Docker Engine, Buildx and Compose on a CI runner, through `bootstrap-host.sh` |
| `install-just.sh` | Installs the pinned `just` with a checksum check |
| `test-bootstrap-host.sh`, `bootstrap-checks.sh` | Function tests of `bootstrap-host.sh` in clean distribution containers (the first starts them, the second runs inside), each as uid 0, uid 65534 (`nobody`) and uid 4242, which has no `passwd` entry |
| `test-check-pins.sh` | Tests of `check-pins.sh`, including every way of writing a setting that could bypass it |
| `changed.sh` | Decides whether an expensive job must run: on the weekly run, manually, or when given paths changed |
| `size-for-ci.sh` | Applies `CI_ENV_OVERRIDES` to `.env` (for example the shrunk executors of the `scale` run) |
| `mask-secrets.sh` | Masks the generated secrets in CI logs and redacts them in uploaded artifacts |
| `measure-memory.sh` | Memory per service, idle and peak (see above) |
| `annotate-tests.sh` | Runs a test command; if it fails in CI, publishes the names of the failed tests as an annotation of the job |
| `check-hms-log.sh` | The metastore log check (see above) |
| `airflow-cutoff.sh` | By hand, never in CI: the cut-off scenarios of the example DAGs on a running stack, with its helpers `airflow-api.py` and `airflow-cutoff-hist.py` ([Airflow cut-off scenarios](#airflow-cutoff)) |
| `check-airflow-log.sh` | The Airflow log check: neither the `airflow` nor the `airflow-init` log holds a credential of `.env`, and neither do the task logs (`just test` runs it when `airflow` is up) |
| `collect-logs.sh` | Collects states, logs (the Airflow task logs included) and the secret-free configuration of a failed stack job |

## CI jobs

The workflow is `.github/workflows/ci.yml`. It runs on a push to `main` or `v2`, on a pull request to those branches, manually, and on a weekly schedule (Monday 03:17 UTC). No job uses secrets, so pull requests from forks run the same pipeline. Tool versions are never written in the workflow: tools run as digest-pinned images from `versions.env`, and the GitHub Actions are pinned by commit SHA.

| Job | What it runs |
|---|---|
| `lint` | `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch`, `dockerfile-apt` |
| `versions` | `versions`, `bench-columns`, `trivyignore`, `renovate`, `pins`, `conf` and `relock` checks |
| `pins-remote` | `check-pins-remote.sh`, only when `versions.env` or a Dockerfile changed, and on the weekly and manual runs (it downloads hundreds of MB) |
| `docs` | `docs-versions`, `bilingual` and `mkdocs` |
| `bootstrap` | `bootstrap-host.sh` function tests, one matrix entry per supported distribution |
| `signatures` | cosign verification of the pinned third-party images |
| `bake` | Installs the pinned Docker, builds all images with `just build`, records their digests; on the weekly and manual runs, also a `--no-cache` rebuild that must give the same digests |
| `stale-cache` | Weekly and manual runs only, in parallel with `bake`: `stale-cache-check.sh`, a cached build at a new epoch must equal a clean build at that epoch |
| `scan` | Trivy scan of the images the `bake` job built |
| `stack` | `just init`, `just up`, `just pipeline-run` twice (the medallion example: the second run checks idempotency, and its tests then run instead of skipping), `just test` and `just test-notebooks` (the example notebooks run from scratch) on a runner, with memory measured around both, and `just down`. Matrix: `core`, `core + bi` (`just up bi` brings Trino and Superset, so that their tests run instead of being skipped; this entry runs `just test` without the `large` module and skips `just test-notebooks`, which the `core` entry runs) and `core + orchestration` (`just up orchestration` brings Airflow, so that `test_11_airflow.py` runs instead of being skipped; same two conditions as `bi`; after the two `just pipeline-run`, this entry also runs `just dag-run example_pyspark_job` twice, `example_medallion_pipeline` and `example_delta_maintenance`, and `just bench-data` before `just test`, so that the data tests of `test_13_bench_data.py` run instead of being skipped; after `just test` it runs `just bench-create smoke 4x4` and `just dag-run example_benchmark_trigger`, the real runner with the short `smoke` round, loaded into `bench.results` (the full rounds need a host of the scenario's size and are not run in CI): any DAG run that does not end with exit code 0 fails the job) on every run, each on its own runner in parallel; `core + sql` (Trino alone, where the Superset module skips), `core + uc` (the experimental Unity Catalog server next to the core: `just up uc` waits for the healthcheck, which requires the catalog `uc` that a `post_start` hook creates, and `just test -m "not large"` then runs `test_16_unity_catalog.py`; the notebooks are skipped, as for `bi`) and `core + scale` (two workers, executors shrunk to fit a hosted runner) on the weekly and manual runs only. `uc` does not run on pushes and pull requests, because the default lakehouse path does not use it; its image is still built and scanned on every push by the `bake` and `scan` jobs |

The `scan` and `stack` jobs rebuild the images from the bake job's cache and check that their digests equal the recorded ones, so the images scanned and the stack under test are the ones that were built. When `just test` or `just test-notebooks` fails, an annotation shows the failed tests or the last lines of the output (it can be read without a login). When a stack job fails, it uploads the logs of every service as an artifact.

On the weekly and manual runs two checks make sure the build cache hides nothing. At the end of the `bake` job, `repro-check.sh` rebuilds with `--no-cache` and compares the digests with the cached build of the same commit. The `stale-cache` job, a separate job with no `needs:` that runs in parallel with `bake` and allows 120 minutes, runs `stale-cache-check.sh`, which covers what that cannot see, because the cache is only dangerous across commits: for each image it builds without cache at an old epoch, then builds again with the cache at a new epoch, then without cache at the same new epoch, and requires the last two digests to be equal. That is what a commit that changes one input of an image does to a cache made by an older commit. Right after the first build, a probe re-runs it at the same epoch and revision with `output=type=cacheonly` (nothing is exported) and requires every `RUN` and `COPY` step to come from the cache; otherwise the test fails with "cache not exercised (build 1's cache is not present)", because a comparison that never used the cache proves nothing. It takes three builds and a cache-only probe per image (about 11 minutes on a developer machine with the downloads cached), and it writes the images to temporary tar files instead of loading them, so the images you built stay untouched. The `bake` job allows 120 minutes. The build cache of the CI jobs is saved under the key prefix `buildx-r2-`, hashed over `images/**`, `conf/**`, `versions.env` and `docker-bake.hcl`; the prefix is raised whenever the caches saved so far must never be restored again (`r2` dropped the ones made before the Dockerfile cache rule was fixed). To run the check by hand, on a machine with Docker and `just`, one image or all of them:

```bash
scripts/ci/stale-cache-check.sh hive
scripts/ci/stale-cache-check.sh
```

It uses the builder's own cache (do not point it at an external one) and needs no git history, because it forces its own epoch and revision.

## Running the same checks locally

| CI job | Locally |
|---|---|
| `lint`, `versions`, `docs` | `just lint` (all), or name the checks: `just lint mkdocs bilingual docs-versions` |
| `pins-remote` | `just pins-remote` |
| `bootstrap` | `just test-bootstrap` |
| `signatures` | `scripts/ci/verify-signatures.sh` |
| `bake` | `just build` (add `--metadata-file /tmp/bake-metadata.json` to record digests) |
| `scan` | `just scan` |
| `stack` | `just init`, `just up`, `just pipeline-run` (twice), `just test`, `just test-notebooks`, `just down`; for the `bi` entry, `just up bi` and `just test -m "not large"`; for the `orchestration` entry, `just up orchestration` and `just test -m "not large"`; for the `uc` entry, `just up uc` and `just test -m "not large"` |

To run the `bi` entry as CI does, no shrinking is needed: `just up bi`, then `just test -m "not large"` (the `large` module runs in the `core` entry, with `sql` and `bi` stopped). The `sql` entry is the same with `just up sql`, the `orchestration` entry with `just up orchestration` and the `uc` entry with `just up uc`.

To run the `scale` entry as CI does, shrink the executors first. The script edits `.env` in place, so use a throw-away checkout or revert the two lines afterwards:

```bash
CI_ENV_OVERRIDES="SPARK_EXECUTOR_MEMORY=2g SPARK_WORKER_MEM_LIMIT=3584m" scripts/ci/size-for-ci.sh
just up scale
just test
just test-notebooks
```
