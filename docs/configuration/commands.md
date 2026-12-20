# Commands

The `justfile` in the repository root is the command-line interface of FlumenData. Every recipe is a thin wrapper over `docker compose` or over a script in `scripts/`, and every one runs from the repository root in bash, on WSL2, bare-metal Linux or a LAN server alike. `just` (no arguments) lists the recipes. Two private recipes (`_env`, `_conf_perms`) guard the others: the first stops with a clear message when `.env` is missing, the second when a file under `conf/`, `tests/`, `notebooks/`, `pipelines/` or `dags/` is not world-readable (see `init`).

| Recipe | What it does |
|---|---|
| `just init` | Creates `.env` with random secrets and the data directories |
| `just build [target...]` | Builds the project images with `docker buildx bake` |
| `just lock <image> [args...]` | Regenerates the `uv.lock` of an image |
| `just up [profile...]` | Builds what the stack needs, starts it and waits until it is healthy |
| `just down` | Removes containers and networks; keeps volumes and data |
| `just ps` | Lists the containers |
| `just logs [service...]` | Follows the logs |
| `just health` | One line per service: state and health |
| `just config [--full] [profile...]` | Validates the configuration |
| `just psql [args...]` | Opens `psql` as the PostgreSQL superuser |
| `just trino [args...]` | Opens the Trino CLI in the `trino` container (profile `sql` or `bi`) |
| `just scale-on`, `just scale-off` | Starts or stops Spark worker 2 |
| `just gateway-on`, `just gateway-off` | Turns the gateway mode (profile `gateway` and its compose file) on or off in `.env` |
| `just gateway-ca` | Exports the gateway's root certificate and prints its SHA-256 fingerprint |
| `just urls` | Prints the addresses of the stack for the current mode |
| `just pipeline-run [name]`, `just pipeline-dry-run [name]` | Runs or validates a Spark Declarative Pipeline (default `medallion`) |
| `just test [pytest args...]` | Runs the smoke tests against the running stack |
| `just test-notebooks [name...]` | Runs the example notebooks headless in the `jupyterlab` container |
| `just jupyter-password` | Chooses or changes the JupyterLab password; recreates only `jupyterlab` |
| `just superset-password` | Chooses or changes the Superset `admin` password, in Superset and in `.env` |
| `just airflow-password` | Chooses or changes the Airflow `admin` password, in Airflow's database and in `.env` |
| `just dag-run <dag_id> [--timeout <s>]` | Runs one Airflow DAG to the end and prints the result |
| `just bench-data [sf]` | Generates the benchmark data (TPC-H derived, Parquet) into the `bench` bucket of RustFS |
| `just bench-create [round] [scenario]` | Creates the benchmark runner container of a round and scenario, for the benchmark DAG to start |
| `just bench-scenario <scenario>` | Gives RustFS, the Spark cluster and Trino the budget of a benchmark scenario (`4x4` or `4x8`) |
| `just bench [round] [scenario]` | Runs a benchmark round without Airflow and loads the results into `bench.results` |
| `just bench-load` | Loads the result rows of the results volume into `bench.results` (idempotent) |
| `just bench-export` | Writes `bench.results` as a CSV under `$DATA_DIR/bench/results/` |
| `just bench-reset` | Deletes the benchmark results (table and results volume), after a confirmation |
| `just clean [--yes] [--data]` | Removes containers and networks, and with `--data` also the data |
| `just lint [check...]` | Runs the CI lint and consistency checks |
| `just pins-remote [checksums] [images] [constraints]` | Checks `versions.env` against the internet |
| `just trivyignore` | Regenerates `.trivyignore.yaml` |
| `just lock-ci` | Regenerates the lock of the CI tools |
| `just scan [image...]` | Scans the built images and the Caddy gateway image with Trivy |
| `just scan-upstream` | Reports (never fails on) the HIGH and CRITICAL findings of PostgreSQL, RustFS, Trino and the Docker socket proxy |
| `just test-bootstrap [image key...]` | Tests `scripts/bootstrap-host.sh` in clean distro containers |

## Everyday use

### init

```bash
just init
```

First-time setup, safe to repeat. It checks that `conf/`, `tests/`, `notebooks/`, `pipelines/` and `dags/` are world-readable (the containers run as other uids; a umask 027 or 077 checkout fails here with the fix `chmod -R a+rX conf tests notebooks pipelines dags`; for the same reason never put a credential in `conf/`, which is world-readable by design: secrets live in `.env`), runs `scripts/gen-secrets.sh`, creates `$DATA_DIR/rustfs`, `$DATA_DIR/notebooks` and `$DATA_DIR/gateway` with mode 700 and the marker `$DATA_DIR/.flumendata-data`, prints the resolved data directory and runs `scripts/check-pins.sh`.

`scripts/gen-secrets.sh` creates `.env` from `.env.example` only when `.env` does not exist, fills every empty secret with a random value, sets `HOST_UID` and `HOST_GID`, and never overwrites a value that is already set (so a `JUPYTER_PASSWORD` you chose stays). `scripts/gen-secrets.sh --set KEY` writes one key from standard input into `.env`, atomically and keeping `.env` a symlink if it is one; `just jupyter-password`, `just superset-password`, `just airflow-password` and `just gateway-on` use it. `scripts/gen-secrets.sh --clear KEY` removes the `COMPOSE_PROFILES` or `COMPOSE_FILE` line (an empty `COMPOSE_FILE=` is an error of Compose, so the line has to go); `just gateway-off` uses it. Run it again after an upgrade to add keys a newer version needs: an older `.env` lacks keys such as `SPARK_AUTH_SECRET`, `JUPYTER_PASSWORD`, `TRINO_SHARED_SECRET`, the Superset and Airflow ones and `BENCH_S3_ACCESS_KEY` and `BENCH_S3_SECRET_KEY` (the read-only key of the benchmark runner), and because Compose reads them even for profiles that are off, every recipe stops with a message to run `just init` until they exist. It does not run as root.

### up

```bash
just up
just up scale
WAIT_TIMEOUT=900 just up scale
```

Starts the core plus the profiles you name, in this order: the permissions check, `scripts/check-pins.sh`, `scripts/ci/build-plan.sh ensure <images>` (the locally built images, `flumendata.local/<name>`, of the services that Compose selects with the profiles you name and `COMPOSE_PROFILES`, from `docker compose config --images`; it builds an image only when the local one is not current), then `docker compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}"`. `--wait` returns only when every long-running service is healthy and every one-shot (`postgres-init`, `storage-init`) has exited 0, so when `just up` finishes the stack is ready. The first run builds the images and takes a while. Later runs skip every image whose local copy carries the revision of its inputs (a clean commit; see [build](#build)), so they need neither internet access nor the build cache, and print `build-plan: <target>: up to date (<first 12 characters of the revision>), build skipped`; an image whose inputs changed, or have uncommitted changes, is rebuilt first. Profiles can also be set permanently with `COMPOSE_PROFILES` in `.env`; `scale`, `sql`, `bi`, `orchestration` and `gateway` exist now (`just up bi` also starts Trino and builds the Superset image; `just up orchestration` starts Airflow and builds its image), and so does the experimental `uc` (`just up uc` starts the Unity Catalog server and builds its image, about 1 GiB more of limit; see [Unity Catalog](../services/unity-catalog.md)). `just up test` is refused: the `test` profile belongs to `just test`. So is `just up bench`: the runner container is created by `just bench-create` and started by the benchmark DAG. Raise the timeout with `WAIT_TIMEOUT=900 just up` (see [Environment variables](environment.md)). The profiles of `COMPOSE_PROFILES` are added to the ones you name (Compose would otherwise ignore the variable as soon as one `--profile` is given), so `just up bi` in gateway mode still starts the gateway; `just up gateway` is refused unless `just gateway-on` has turned the mode on.

### down

```bash
just down
```

Runs `docker compose --profile '*' down --remove-orphans`: stops and removes every container (all profiles, the benchmark runner included) and the networks. Named volumes (PostgreSQL, Spark work directories, Airflow task logs) and `DATA_DIR` stay, so `just up` brings the same data back.

### ps

```bash
just ps
```

`docker compose ps -a` for all profiles, including one-shots that already exited.

### logs

```bash
just logs
just logs spark-connect hive-metastore
```

Follows the last 100 lines and new output of every service, or of the ones you name. Press Ctrl-C to stop.

### health

```bash
just health
```

A table of service, state and status. Healthy services show `(healthy)`; the one-shots show `Exited (0)`.

### config

```bash
just config
just config scale
just config --full
```

Runs `scripts/check-pins.sh` and validates the Compose configuration for all profiles, or only the ones you name, without printing it, so secrets stay hidden. `--full` prints the interpolated file, which **contains passwords and keys from `.env`**: do not paste it into an issue.

### psql

```bash
just psql
just psql -d metastore
just psql -d metastore -c '\dt'
```

Opens `psql` inside the PostgreSQL container as the superuser (`POSTGRES_USER`). Arguments go to `psql`. PostgreSQL is never published to the host, so this is the way in. More in [PostgreSQL](../services/postgres.md).

### trino

```bash
just trino
just trino --execute "SHOW CATALOGS"
just trino --catalog delta --execute "SHOW SCHEMAS"
```

Runs the Trino command-line client inside the `trino` container. Without arguments it opens a SQL shell; arguments go to the client. It needs the `sql` or `bi` profile to be running (`just up sql`). Trino has no password, and a client on your computer connects to port 8082 ([Trino](../services/trino.md)).

### pipeline-run and pipeline-dry-run

```bash
just pipeline-run
just pipeline-run medallion --full-refresh-all
just pipeline-dry-run
```

`pipeline-run` runs a Spark Declarative Pipeline from `pipelines/<name>/` (default `medallion`) through Spark Connect, in a one-shot `pipeline` container on the client network, and needs a stack that is up and a healthy Spark Connect (`just up`). Running it again gives the same tables: the example creates `medallion_bronze`, `medallion_silver` and `medallion_gold` databases (managed tables, no explicit `LOCATION`). Extra arguments go to `spark-pipelines run`. `pipeline-dry-run` validates the pipeline on the server without writing a table; it still runs the pipeline's `setup.sql`, so it creates the (empty) databases. The `pipeline` profile is started by these recipes only: `just up pipeline` is refused. Real data belongs in S3, not in `pipelines/`.

### jupyter-password

```bash
just jupyter-password
```

Asks twice, with a hidden prompt, for the JupyterLab password (at least 16 characters, because JupyterLab has no login throttle; no spaces, no quotes, `$`, `#`, backslash or backtick), writes it to `.env` and recreates only `jupyterlab` if it is running (otherwise the new password applies at the next `just up`). The password is never printed and never appears on a command line. Open sessions and kernels end when the container is recreated.

### superset-password

```bash
just superset-password
```

Needs Superset running (`just up bi`). Asks twice, with a hidden prompt, for the new password of the Superset user `admin` (same rules as `jupyter-password`, except the length: at least 12 characters, no spaces, no quotes, `$`, `#`, backslash or backtick). It sets the password inside the running application through Superset's own security manager, then writes it to `.env` as `SUPERSET_ADMIN_PASSWORD`, because the smoke tests log in with that value. The password travels on standard input only and is never printed. The change is immediate and needs no restart; open sessions stay valid. The Superset UI (the **Settings** menu, top right, then **Info** under **User**, then "Reset my password") changes the password too, but leaves `.env` with the old value.

### airflow-password

```bash
just airflow-password
```

Needs PostgreSQL running (any `just up`), not Airflow itself. Asks twice, with a hidden prompt, for the new password of the Airflow user `admin` (same rules as `jupyter-password`, except the length: at least 12 characters, no spaces, no quotes, `$`, `#`, backslash or backtick). It builds the Airflow image if the local one is not current, sets the password in Airflow's database through the FAB security manager in a short-lived container of `airflow-init`, then writes it to `.env` as `AIRFLOW_ADMIN_PASSWORD`, because the smoke tests log in with that value. The password travels on standard input only and is never printed. The new password works at once; every browser session and API token issued before it ends within about 2 seconds. The Airflow UI (the user menu, "Reset my password") changes the password too, but leaves `.env` with the old value. More in [Airflow](../services/airflow.md#password).

## Airflow DAGs

### dag-run

```bash
just dag-run example_pyspark_job
just dag-run example_delta_maintenance --timeout 900
```

Needs `just up orchestration` (otherwise it stops with exit code 1 and says so). Runs one DAG to the end: it unpauses the DAG if it is paused (a run of a paused DAG does not start), triggers one run, waits, prints each task as it changes state and the result, and puts the pause back as it found it, also on failure and on Ctrl-C. Everything happens in one process, in a short-lived container of `airflow-init` that signs in as `admin` with the password of `.env` (so a password changed only in the Airflow UI makes it fail: use `just airflow-password`); the `airflow` command-line tool is not used, because every call to it would cost about 146 MiB inside the 1.5 GiB of the service. The only option is `--timeout <seconds>` (default 3600). The DAGs are in [Airflow](../services/airflow.md#example-dags).

| Exit code | Meaning |
|---|---|
| `0` | The run succeeded: every task succeeded (a task the DAG itself skipped next to tasks that succeeded does not change that: the benchmark DAG skips the runner of the scenario that has no container) |
| `1` | A task failed (the tail of its log is printed), or Airflow is not running |
| `2` | The recipe could not do its job: unknown DAG, an import error in the DAG file, a sign-in or API error (an unknown DAG gives it only after two minutes, because the recipe waits for the file to be read), or the run did not end within `--timeout` (then the DAG stays unpaused, because the run goes on; the message says how to pause it) |
| `3` | Nothing failed, but every task was skipped: the DAG did not do its work (for example `example_benchmark_trigger` before `just bench-create`) |

### bench-data, bench-create, bench-scenario, bench, bench-load, bench-export and bench-reset {#bench}

```bash
just bench-data [sf]                    # 1 (default) or 10
just bench-create [round] [scenario]    # default: full-sf1 4x4
just bench-scenario <4x4|4x8>
just bench [round] [scenario]
just bench-load
just bench-export
just bench-reset [--dry-run] [--yes]
```

The scenarios are budgets of CPUs and memory that every engine gets: `4x4` (4 CPUs, 4 GiB, intended for 16 GB hosts; measured on a 24 GiB host) and `4x8` (4 CPUs, 8 GiB, a host of about 24 GB). The numbers of each are in `bench/scenarios/<scenario>.env`. The rules of the comparison, the order of the commands and how to read the results are in the [benchmark methodology](../benchmark/methodology.md); to run your own engine or your own data, see [Add an engine](../benchmark/add-an-engine.md).

`bench-data` generates the TPC-H derived data at scale factor 1 or 10 as Parquet into the `bench` bucket of RustFS (it needs `just up` first) and takes about 15 seconds at scale 1 on an NVMe disk. `bench-export` writes `bench.results` as `results-<UTC time>.csv` under `$DATA_DIR/bench/results/` and prints the path.

`bench-create` creates the container of the benchmark runner of a scenario (`bench-runner` for 4x4, `bench-runner-2` for 4x8; profile `bench`) without starting it, because Airflow does not create containers: the benchmark DAG starts it through the [socket proxy](../services/airflow.md#docker-proxy). The round is the command of the container, so run it again to change the round. A round that is not a smoke round is refused unless RustFS has the limit of a scenario (2 GiB), which `bench-scenario` sets; on the DAG path the limit recorded in the results is the one at the time of this call. A container whose image or configuration changed is replaced; one that is running is never touched.

`bench-scenario` gives RustFS, the Spark cluster (the whole of it: driver and one worker) and Trino the budget of the scenario, by variables of that one command, never `.env`. `just up` brings every default back: a service of a profile that is not selected (Trino without `sql`, `spark-worker-2` without `scale`) that was changed for a scenario is removed, and one that is selected is recreated. `4x8` refuses a host with less than about 24 GB of memory unless `BENCH_FORCE_SCENARIO=yes`.

`bench` runs a round without Airflow (same code and round files), then loads the rows into `bench.results`; it refuses while a runner is running. For the two servers (Spark Connect, Trino) one untimed statement (`SELECT count(*) FROM nation`) runs right before the engine's turn, with `just bench` and with the DAG, and its time is recorded in the `engine_run` column (field `warm_up`) of the engine's rows, so "cold" means the first run of a query in a new client session on a server that has already run SQL. Exit status of `bench`: 0 the round ran and its rows are in the table; 1 an answer was invalid or an engine had no good result (the rows are in the table); 2 refused; 3 the round file is wrong; 4 the round ran, but its rows were not all loaded (run `just bench-load` again). `bench-load` exits 0 when everything was loaded, 1 when a round was skipped (named in its log) and 2 when the loader failed. `bench-reset` deletes the results (the Delta table `bench.results` and the results volume) after you type `bench-reset`; `--dry-run` only says what it would delete, `--yes` skips the question. It removes every container of the project that references the volume, Airflow included (run `just up orchestration` afterwards), refuses when a container of another project references it, and keeps the CSV exports. More in [Airflow](../services/airflow.md#benchmark).

## Spark workers

### scale-on and scale-off

```bash
just scale-on
just scale-off
```

`scale-on` starts `spark-worker-2` (profile `scale`) and waits for it to be healthy; it needs about 4.5 GiB more memory. `scale-off` stops and removes it. `just test` detects the running workers and checks that tasks ran on each of them. Dynamic allocation places executors on demand, so the second worker only does work when a query is large enough to need it. What the second worker is worth, measured, is on [Cluster size and data growth](../guides/cluster-size.md).

If the Spark master restarts on its own (a crash, or a restart outside Compose such as `docker restart flumendata-spark-master-1`), restart Spark Connect afterwards with `docker compose restart spark-connect`: the master forgets its applications and the Connect driver does not register again by itself. When you restart the master through Compose, Compose restarts Spark Connect for you.

## Gateway

### gateway-on and gateway-off

```bash
just gateway-on
just up bi orchestration
just gateway-off
```

`gateway-on` turns the gateway mode on: it adds `gateway` to `COMPOSE_PROFILES` and writes `COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml` into `.env` (atomically, mode 600), then runs `scripts/check-pins.sh`. It needs `just init` first (the data directory and the two gateway secrets) and starts nothing: run `just up` next, with your profiles. It is safe to repeat and keeps the other profiles of `COMPOSE_PROFILES`. `gateway-off` removes `gateway` from `COMPOSE_PROFILES` (the other profiles stay) and deletes the `COMPOSE_FILE` line, then removes the `caddy` container (`docker compose --profile gateway rm -sf caddy`), so nothing keeps listening on `GATEWAY_BIND_ADDRESS`; Superset and Airflow get their own ports back at the next `just up`. Both recipes are thin wrappers over `scripts/gateway-mode.sh`. The certificate authority stays in `$DATA_DIR/gateway`. How to use the gateway is in [Remote access](../getting-started/remote-access.md#gateway).

### gateway-ca

```bash
just gateway-ca
```

Copies the public root certificate of the gateway's authority to `$DATA_DIR/gateway/flumendata-root.crt` and prints its path, subject, expiry and SHA-256 fingerprint. Compare the fingerprint on each client before it trusts the file ([Remote access](../getting-started/remote-access.md#gateway-ca)). It fails until the gateway has started once; the private key stays in `$DATA_DIR/gateway/caddy/pki` and is never printed.

### urls

```bash
just urls
```

Prints the addresses of the stack for the current mode: the gateway addresses (`https://<PUBLIC_HOST>:<port>/...`, with the login of each; JupyterLab is on its own port, 8447) in gateway mode, and the plain-HTTP addresses of every published port otherwise. The profiles you run decide which of them answer.

## Tests

### test

```bash
just test
just test -m "not large"
just test -k delta
```

Runs the smoke tests (`pytest` in the `tests` container, on the client network) against the running stack, then checks the Hive Metastore log and, when `airflow` is running, the Airflow logs. When `caddy` is running, `just test` also runs the module `test_15_gateway.py` in a probe container (`gateway-probe`) that is on the `edge` network only, like a computer on the LAN, with the gateway's public root certificate, and then checks with `scripts/ci/check-gateway-live.sh` what the stack really publishes (the probe run is `scripts/gateway-probe.sh`; it runs `test_15_gateway.py` only, so a file argument such as `just test test_03_delta.py` selects tests in the main run and does not break the probe). It builds the `tests` image when the local one is not current, reads which Spark workers are running and refuses to start when there is none (run `just up` first). Extra arguments go to pytest. The suite writes only under the `fdsmoke/` prefix and into databases named `fdsmoke_*` (in Airflow, temporary `fdsmoke_*` users and one DAG run), and removes them at the end, so it is safe on a stack that holds your data.

Run it on an idle stack, or with `-m "not large"`: the `large` module loads the shared Spark Connect driver, which would slow down or interrupt someone else's session ([details](../reference/known-limitations.md#busy-stack-tests)). The exit status is non-zero when pytest or the log check fails. What the suite covers and how it runs are in [Testing and CI](../development/testing.md).

### test-notebooks

```bash
just test-notebooks
just test-notebooks 01_quickstart.ipynb
```

Runs the example notebooks of `notebooks/examples` top to bottom, headless (`jupyter nbconvert --execute`), inside the running `jupyterlab` container, through Spark Connect. With no argument it runs all of them; names pick some. It writes the executed copies under a temporary directory of the container, not into `notebooks/`, and the notebooks remove the tables they create. Run `just up` first. `02_parallelism` adapts to one or two workers. `05_engine_lab` needs no benchmark results: with no reference round in `bench.results` it says how to produce one and ends cleanly ([Example notebooks](../guides/example-notebooks.md#notebook-05)). `04_stress_test` is a benchmark that processes 50 million rows at its default size, so here it runs as a smoke test: at scale `0.02` (override with `STRESS_SCALE=0.1 just test-notebooks 04_stress_test.ipynb`), in its own database `fd_stress_check` and with its results in `/tmp`, so the tables and saved results of a real run are untouched. Do not run it during a real run: both share the cores, and the timings change. Each cell may take at most 900 seconds, so keep the scale small here and use JupyterLab for a real measurement.

## Cleaning

### clean

```bash
just clean
just clean --yes
just clean --data
```

Without flags it asks you to type `yes`, then does what `just down` does. `--yes` skips the question. `--data` is the destructive one: it also removes **every named volume of the project** (listed below), `$DATA_DIR/rustfs` (all RustFS objects), `$DATA_DIR/notebooks` (**your own notebooks**; the examples in `notebooks/examples` are part of the repository and stay) and `$DATA_DIR/gateway` (the gateway's certificate authority, so every client must trust a new root afterwards, and your own `own-tls/` certificate and key: keep a copy outside `DATA_DIR`). Before deleting anything it checks that `DATA_DIR` is not `/`, your home, the repository or a parent of it, and that the directory contains the `.flumendata-data` marker written by `just init`. It then lists every named volume of the project that exists (PostgreSQL, the benchmark results and data, the Airflow logs, the Spark work directories) and the `DATA_DIR` directories it will delete, and makes you type the full path of `DATA_DIR`. It deletes all of them: the benchmark results (`bench-results`) cannot be rebuilt, so copy out what you want to keep before you answer. Typing anything other than the path aborts with nothing deleted. `--data` is never skippable, and `--yes` does not apply to it. Images are kept either way.

## Images and maintenance

These recipes serve people who change the repository; a user who only runs the stack needs `up`, `test` and the ones above.

### build

```bash
just build
just build stack
just build spark
just build --no-cache hive
```

Always builds: it runs `docker buildx bake -f docker-bake.hcl` with every pin of `versions.env` passed as a variable, through `scripts/ci/build-plan.sh bake`. Targets: `hive`, `spark`, `tests`, `jupyter`, `superset`, `airflow`, `bench`, `unitycatalog`; the groups are `stack` (`hive`, `spark` and `jupyter`, the images of the core) and `default` (all eight, what CI builds and scans). `just up` builds the images of the services Compose selects, so `superset` is built only when the `bi` profile is active, `airflow` only when the `orchestration` profile is and `unitycatalog` only when `uc` is (`just build unitycatalog` builds it alone). Extra arguments go to bake. The targets still build in parallel in one bake run, but each gets its own build date (`SOURCE_DATE_EPOCH`) and `org.opencontainers.image.revision` label: the last commit that changed what that image consumes, which is `images/<image>`, `conf/<image>` (when it exists), `docker-bake.hcl` and the `versions.env` keys the image uses. The keys are read from the bake definition (a build arg has the name of its `versions.env` key), so a change under `images/hive` rebuilds Hive only, a bump of a key only Spark uses leaves Hive alone, and a docs-only commit or an edited comment in `versions.env` changes nothing; a change to `docker-bake.hcl` moves every image. History is followed along the first parent only, so the label identifies one set of inputs: a merge that brings a change to an image's inputs (a task branch, a dependency bump) is itself the commit that changed them, and after it the revision is the merge commit, not the commit on the branch; a merge that brings nothing for an image does not move that image. The label is therefore usually older than `HEAD`. It needs git 2.31 or newer (the script stops with a message on an older one) and ignores your git configuration (colours, `status.showUntrackedFiles`, signatures, external diff, `.gitattributes` and textconv filters). Uncommitted changes to those inputs (untracked and ignored files included) add `-dirty` to the revision, and so does an input marked with `git update-index --assume-unchanged` or `--skip-worktree`, because those flags hide edits from git. Without git history (a tarball) the date is fixed (2026-01-01) and the revision is `unknown`; a shallow clone gives `HEAD` for every path, so it builds images that differ from the ones of a full clone.

`just up` and `just test` call `build-plan.sh ensure` instead: it skips an image whose local copy carries exactly the computed revision, provided that revision is a clean commit (a full commit hash, 40 hexadecimal characters or 64 in a SHA-256 repository: never `-dirty` or `unknown`), and builds the others. It refuses to run when `FD_SOURCE_DATE_EPOCH` or `FD_GIT_REVISION` is set (they force one value on every target and exist only for the stale-cache test).

A raw `docker buildx bake` gives every target one epoch and one revision, so it is not the supported path and `just up` must never take its images for current: if you run one by hand, label it `GIT_REVISION=manual` (the header of `docker-bake.hcl` has the command). Use `just build`.

To see what a build would use, without building anything:

```bash
scripts/ci/build-plan.sh plan
scripts/ci/build-plan.sh keys hive
```

`plan [target|group...]` prints one line per image with the target, the epoch and the revision; `keys [target|group...]` prints the `versions.env` keys each image uses. `plan` reads the bake definition through `docker buildx` and also the history through `git`; `keys` reads only the bake definition; neither builds anything. To see why an image is `-dirty`, run `git status --porcelain --ignored --untracked-files=all -- images/<image> conf/<image> docker-bake.hcl`.

To add an image, follow these rules. The tool that enforces each one is named at the end of the item:

- The image lives in `images/<name>/`, and the bake target has the same name, with a tag (`build-plan.sh`).
- The target builds from the context `.` (no named `contexts`) with `dockerfile = "images/<name>/Dockerfile"` (`build-plan.sh`).
- `images/<name>/Dockerfile.dockerignore` exists, its first pattern is `*` (deny everything), and every `!` re-include starts with `images/<name>/` or `conf/<name>/` and contains no `..` (`build-plan.sh`). This whitelist is what bounds the inputs: whatever `COPY`, `ADD` or a bind mount can read from the context is inside `images/<name>/` or `conf/<name>/`, which is why the revision only has to watch those and `docker-bake.hcl`.
- The target uses no bake attribute other than `args`, `attest`, `context`, `dockerfile`, `labels`, `output`, `tags`, `target` and `platforms`; in particular no `secret`, `ssh`, `network` or `entitlements` (`build-plan.sh`).
- The target is in the `default` group (CI scans, records and checks it from there), and in `stack` if it is a core image (`just up` builds whatever Compose selects, so a profile's image needs no group); every `stack` target must also be in `default` (`build-plan.sh`).
- Every build arg has exactly the name of its `versions.env` key (`build-plan.sh` stops on an arg that is not a key). Variable validations in `docker-bake.hcl` accept any non-empty string (a validation that rejects the marker makes `docker buildx bake --print`, and so `build-plan.sh`, fail without naming a target). Labels and tags use `${KEY}` directly, with no function applied to a key (nothing detects this one: it is checked in review).
- `versions.env` must not declare a key that changes how the shell, Docker, buildx, git or the network and TLS stack behave when exported, such as `PATH`, `HOME`, `LD_*`, `DOCKER_HOST`, `DOCKER_DEFAULT_PLATFORM`, `DOCKER_CONTENT_TRUST*`, `BUILDX_*`, `GIT_*`, the proxy variables (`HTTP_PROXY`, `NO_PROXY` and the others, also in lowercase), `SSL_CERT_FILE`, `SSL_CERT_DIR`, `GODEBUG` or `TMPDIR` (`just lint versions`).
- In its Dockerfile, every stage that has a `RUN` declares `ARG SOURCE_DATE_EPOCH` before it, and no stage uses `COPY --from` of a stage that has a `RUN` before its own first `RUN`. `COPY --link --from`, `RUN --mount=type=cache`, a `# syntax=` directive and a heredoc that is never terminated are rejected. A `$` reference in `FROM` or `COPY --from` is not resolved: it is checked against every local stage it could match (it fails closed), so it is a violation only when one of those stages has a `RUN`, directly or through its bases or copies, and the `COPY` comes before the copying stage's first `RUN` (`just lint dockerfile-epoch`; see [Testing and CI](../development/testing.md)).

### lock

```bash
just lock spark
just lock spark --upgrade-package pyarrow
```

Regenerates `images/<image>/uv.lock` from its `pyproject.toml`, with the pinned `uv` inside the pinned Python container; the file is written as your user. Extra arguments go to `uv lock`.

### lint

```bash
just lint
just lint mkdocs bilingual
```

Runs `scripts/ci/lint.sh` with the pinned tools in containers. With no argument it runs every check; otherwise the ones you name: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `dockerfile-epoch`, `dockerfile-apt` (every `apt-get update` in a Dockerfile has `-o APT::Update::Error-Mode=any`, because without it apt exits 0 when the archive cannot be reached), `versions`, `bench-columns` (the columns of `bench.results` that the engine-lab notebook and dashboard list or read must match `COLUMNS` in `bench/flumendata_bench/load.py`, in name and type), `docs-versions`, `bilingual`, `trivyignore`, `renovate`, `pins`, `gateway` (the Caddyfile validates with the pinned Caddy in both certificate modes, listens on 8443 to 8447 only, with no port 80, no admin endpoint and no HTTP/3, and `conf/caddy/start.sh` refuses a missing secret), `conf`, `relock`, `mkdocs`.

### pins-remote

```bash
just pins-remote
just pins-remote checksums
just pins-remote images
just pins-remote constraints
```

Needs the internet and downloads a few hundred MB: verifies every artifact checksum for both CPU architectures (`checksums`), that every image digest is served by its registry as a multi-arch index (`images`) and that the official Airflow constraints file is still served with the sha256 recorded in `images/airflow/pyproject.toml` (`constraints`).

### trivyignore

```bash
just trivyignore
```

Regenerates `.trivyignore.yaml` from the accepted-risk table of the [compatibility page](../reference/compatibility.md). Run it after reviewing that table.

### lock-ci

```bash
just lock-ci
```

Regenerates `tools/ci/uv.lock`, the lock of the Python tools that CI uses (mkdocs and others).

### scan

```bash
just scan
```

Verifies the pinned Trivy with cosign, then scans the built images: the default bake group plus the Caddy gateway image (`CADDY_IMAGE`), or the image names you pass (`scripts/ci/image-list.sh` prints the bake group). With no arguments the Caddy image is pulled by its digest when it is not on the host, so the command may need the network. HIGH and CRITICAL findings fail the run unless they are accepted in `.trivyignore.yaml`. Needs `just build` first; the Spark image takes long.

### scan-upstream

```bash
just scan-upstream
```

Reports the HIGH and CRITICAL findings of the upstream runtime images the stack runs but does not build: PostgreSQL, RustFS, Trino and the Docker socket proxy (`POSTGRES_IMAGE`, `RUSTFS_IMAGE`, `TRINO_IMAGE`, `DOCKER_SOCKET_PROXY_IMAGE`). It pulls each one by its digest, verifies the pinned Trivy with cosign and scans with the same Trivy and the same `.trivyignore.yaml` as `just scan`, in report mode: findings never fail the command, but an error of Trivy, of cosign or of a pull does. It prints a table per image (HIGH, CRITICAL, how many have a fix and how many have none) and writes the JSON reports to `scan-reports/upstream/`. Needs the network (the images and the vulnerability database) and no `just build`. In CI it runs weekly, on manual runs, and when `versions.env`, the scan scripts or the ignore file change, and does not block anything.

### test-bootstrap

```bash
just test-bootstrap
just test-bootstrap UBUNTU_2404_IMAGE
```

Runs the function tests of `scripts/bootstrap-host.sh` in clean distribution containers (each Ubuntu and Debian release the script supports), as root (uid 0), as the unprivileged `nobody` (uid 65534) and as uid 4242, which has no `passwd` entry. The arguments are keys of `versions.env`.
