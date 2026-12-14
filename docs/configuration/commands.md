# Commands

The `justfile` in the repository root is the command-line interface of FlumenData. Every recipe is a thin wrapper over `docker compose` or over a script in `scripts/`, and every one runs from the repository root in bash, on WSL2, bare-metal Linux or a LAN server alike. `just` (no arguments) lists the recipes. Two private recipes (`_env`, `_conf_perms`) guard the others: the first stops with a clear message when `.env` is missing, the second when a file under `conf/` or `tests/` is not world-readable (see `init`).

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
| `just scale-on`, `just scale-off` | Starts or stops Spark worker 2 |
| `just test [pytest args...]` | Runs the smoke tests against the running stack |
| `just clean [--yes] [--data]` | Removes containers and networks, and with `--data` also the data |
| `just lint [check...]` | Runs the CI lint and consistency checks |
| `just pins-remote [checksums] [images]` | Checks `versions.env` against the internet |
| `just trivyignore` | Regenerates `.trivyignore.yaml` |
| `just lock-ci` | Regenerates the lock of the CI tools |
| `just scan [image...]` | Scans the built images with Trivy |
| `just test-bootstrap [image key...]` | Tests `scripts/bootstrap-host.sh` in clean distro containers |

## Everyday use

### init

```bash
just init
```

First-time setup, safe to repeat. It checks that `conf/` and `tests/` are world-readable (the containers run as other uids; a umask 027 or 077 checkout fails here with the fix `chmod -R a+rX conf tests`; for the same reason never put a credential in `conf/`, which is world-readable by design: secrets live in `.env`), runs `scripts/gen-secrets.sh`, creates `$DATA_DIR/rustfs` with mode 700 and the marker `$DATA_DIR/.flumendata-data`, prints the resolved data directory and runs `scripts/check-pins.sh`.

`scripts/gen-secrets.sh` creates `.env` from `.env.example` only when `.env` does not exist, fills every empty secret with a random value, sets `HOST_UID` and `HOST_GID`, and never overwrites a value that is already set. Run it again after an upgrade to add keys a newer version needs (a `.env` from before task 1.6 lacks `SPARK_AUTH_SECRET`). It does not run as root.

### up

```bash
just up
just up scale
WAIT_TIMEOUT=900 just up scale
```

Starts the core plus the profiles you name, in this order: the permissions check, `scripts/check-pins.sh`, `just build stack` (cached when nothing changed), then `docker compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}"`. `--wait` returns only when every long-running service is healthy and every one-shot (`postgres-init`, `storage-init`) has exited 0, so when `just up` finishes the stack is ready. The first run builds the images and takes a while; later runs need no internet access while the image inputs are unchanged. Profiles can also be set permanently with `COMPOSE_PROFILES` in `.env`; only `scale` exists in phase 1, the others (`sql`, `bi`, ...) arrive with their phases. `just up test` is refused: the `test` profile belongs to `just test`. Raise the timeout with `WAIT_TIMEOUT=900 just up` (see [Environment variables](environment.md)).

### down

```bash
just down
```

Runs `docker compose --profile '*' down --remove-orphans`: stops and removes every container (all profiles) and the two networks. Named volumes (PostgreSQL, Spark work directories) and `DATA_DIR` stay, so `just up` brings the same data back.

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

## Spark workers

### scale-on and scale-off

```bash
just scale-on
just scale-off
```

`scale-on` starts `spark-worker-2` (profile `scale`) and waits for it to be healthy; it needs about 4.5 GiB more memory. `scale-off` stops and removes it. `just test` detects the running workers and checks that tasks ran on each of them. Dynamic allocation places executors on demand, so the second worker only does work when a query is large enough to need it.

If the Spark master restarts on its own (a crash, or a restart outside Compose such as `docker restart flumendata-spark-master-1`), restart Spark Connect afterwards with `docker compose restart spark-connect`: the master forgets its applications and the Connect driver does not register again by itself. When you restart the master through Compose, Compose restarts Spark Connect for you.

## Tests

### test

```bash
just test
just test -m "not large"
just test -k delta
```

Runs the smoke tests (`pytest` in the `tests` container, on the client network) against the running stack, then checks the Hive Metastore log. It builds the `tests` image when needed, reads which Spark workers are running and refuses to start when there is none (run `just up` first). Extra arguments go to pytest. The suite writes only under the `fdsmoke/` prefix and into databases named `fdsmoke_*`, and removes them at the end, so it is safe on a stack that holds your data.

Run it on an idle stack, or with `-m "not large"`: the `large` module loads the shared Spark Connect driver, which would slow down or interrupt someone else's session ([details](../reference/known-limitations.md#busy-stack-tests)). The exit status is non-zero when pytest or the log check fails. What the suite covers and how it runs are in [Testing and CI](../development/testing.md).

## Cleaning

### clean

```bash
just clean
just clean --yes
just clean --data
```

Without flags it asks you to type `yes`, then does what `just down` does. `--yes` skips the question. `--data` is the destructive one: it also removes **every named volume of the project** (PostgreSQL with the metastore, the Spark work directories) and `$DATA_DIR/rustfs` (all RustFS objects). Before deleting anything it checks that `DATA_DIR` is not `/`, your home, the repository or a parent of it, that the directory contains the `.flumendata-data` marker written by `just init`, and then makes you type the full path of `DATA_DIR`. `--data` is never skippable, and `--yes` does not apply to it. Images are kept either way.

## Images and maintenance

These recipes serve people who change the repository; a user who only runs the stack needs `up`, `test` and the ones above.

### build

```bash
just build
just build stack
just build spark
just build --no-cache hive
```

Runs `docker buildx bake -f docker-bake.hcl` with every pin of `versions.env` passed as a variable. Targets: `hive`, `spark`, `tests`; the groups are `stack` (`hive` and `spark`, what `just up` runs) and `default` (all three, what CI builds and scans). Extra arguments go to bake. The build date and revision label come from the last commit that touched the image inputs (`images/`, `conf/hive`, `conf/spark`, `versions.env`, `docker-bake.hcl`), so a docs-only commit changes nothing. One build epoch covers all of these inputs, so today a change to any of them rebuilds every image (task 1.10 makes the rebuild per image). Uncommitted changes to those paths add `-dirty` to the revision. Without git history the date is fixed (2026-01-01) and the revision is `unknown`.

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

Runs `scripts/ci/lint.sh` with the pinned tools in containers. With no argument it runs every check; otherwise the ones you name: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `versions`, `docs-versions`, `bilingual`, `trivyignore`, `renovate`, `pins`, `conf`, `relock`, `mkdocs`.

### pins-remote

```bash
just pins-remote
just pins-remote checksums
just pins-remote images
```

Needs the internet and downloads a few hundred MB: verifies every artifact checksum for both CPU architectures (`checksums`) and that every image digest is served by its registry as a multi-arch index (`images`).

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

Verifies the pinned Trivy with cosign, then scans the built images: the default bake group, or the image names you pass (`scripts/ci/image-list.sh` prints them). HIGH and CRITICAL findings fail the run unless they are accepted in `.trivyignore.yaml`. Needs `just build` first; the Spark image takes long.

### test-bootstrap

```bash
just test-bootstrap
just test-bootstrap UBUNTU_2404_IMAGE
```

Runs the function tests of `scripts/bootstrap-host.sh` in clean distribution containers (each Ubuntu and Debian release the script supports), once as root and once as an unprivileged user. The arguments are keys of `versions.env`.
