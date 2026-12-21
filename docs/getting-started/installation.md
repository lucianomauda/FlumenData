# Installation

This page takes a prepared host to a running FlumenData stack: clone the repository, create the configuration with `just init`, start the services with `just up` and check them. Everything is driven by `just` recipes run from the repository root. [Commands](../configuration/commands.md) documents every recipe and [Environment Variables](../configuration/environment.md) every setting.

Coming from a 1.x install? Stop it first and follow [Upgrading from 1.x](upgrade-from-1x.md): the two versions use the same Compose project name and the same ports.

## Before you start

Finish [Host setup](host-setup.md) first. It installs Docker Engine, the Compose plugin, Buildx and `just` at the pinned versions and explains the memory the stack needs (16 GB of RAM for the default profile set). Check that your user can run Docker without `sudo`:

```bash
docker compose version
just --version
git --version
openssl version
```

`openssl` is used by `just init` to generate the secrets. Ports `9000`, `9001`, `8080`, `8888`, `15002` and `18080` must be free on the host, and so must `8082` (Trino, profiles `sql` and `bi`), `8088` (Superset, profile `bi`) and `8085` (Airflow, profile `orchestration`) when you use those profiles; the variables in `.env` can move them (see [Environment Variables](../configuration/environment.md)).

## Get the code

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
```

!!! note "Pin a release"
    The default branch, `main`, carries FlumenData 2.0. To pin this release, clone the tag: `git clone --branch v2.0.0 https://github.com/lucianomauda/FlumenData.git`. A tag checkout has no branch, so `git pull` does not apply to it: to update, run `git fetch --tags` and check out the newer tag.

## Initialize: `just init`

```bash
just init
```

`just init` prepares the host for the first start. It is safe to run again at any time:

1. Checks that every file under `conf/`, `tests/`, `notebooks/`, `pipelines/` and `dags/` is readable by other users. The containers run as unprivileged users and read these directories through read-only mounts; a checkout made with `umask 027` or `077` would make the services fail at start. If the check fails, the recipe lists the files and the fix:

    ```bash
    chmod -R a+rX conf tests notebooks pipelines dags
    ```

    `conf/` is world-readable by design, so never put a credential in it: secrets live in `.env`.

2. Runs `scripts/gen-secrets.sh`, which creates `.env` from `.env.example` when `.env` does not exist, and fills every empty secret with a random value (PostgreSQL and RustFS passwords, the workload S3 key, the Spark RPC secret, Trino's internal shared secret, the JupyterLab password `JUPYTER_PASSWORD` and the secrets of Superset and Airflow, including their `admin` passwords). Values that are already set are never overwritten, so a password you chose stays, and `.env` is created with mode 600. It also writes `HOST_UID` and `HOST_GID`, the owner of the object and notebook files on disk and the user JupyterLab runs as. `.env` is git-ignored; never commit it.
3. Creates the data directory: `DATA_DIR` (default `./data`, set it in `.env`) with a `rustfs` subdirectory, a `notebooks` subdirectory for your own notebooks and a `gateway` subdirectory for the certificate authority of the [gateway](remote-access.md#gateway) (all mode 700), and a marker file `.flumendata-data` that `just clean --data` requires before it deletes anything.
4. Runs `scripts/check-pins.sh`, which refuses a configuration that overrides a pinned version, publishes an endpoint without authentication beyond loopback, or uses an image without a digest.

!!! note "A `.env` from an earlier 2.0 build"
    A `.env` created by an earlier 2.0 build may lack `SPARK_AUTH_SECRET` (the shared secret of Spark's own RPC) and, from phase 2, `TRINO_SHARED_SECRET` and `JUPYTER_PASSWORD`, and from phase 4 `BENCH_S3_ACCESS_KEY` and `BENCH_S3_SECRET_KEY` (the read-only key of the benchmark runner); `DATA_DIR/notebooks` may not exist either. Run `just init` again **before** `just up`: it appends the missing keys, creates the notebooks directory and leaves every existing value untouched. Settings that were removed since (such as `SPARK_WORKER_MEMORY`, now replaced by `SPARK_EXECUTOR_MEMORY` and `SPARK_WORKER_MEM_LIMIT`) are ignored; delete them from `.env` when you like.

Review `.env` before the first start if you want to change something: the memory of the Spark workers, the ports, `DATA_DIR`, or `PUBLIC_HOST` and the bind addresses for [Remote Access](remote-access.md). Keep `DATA_DIR` on the Linux filesystem (ext4 or xfs).

## Start: `just up`

```bash
just up
```

`just up` runs, in order:

1. the same configuration and permission checks as `just init`;
2. `scripts/ci/build-plan.sh ensure <images>`, which builds the locally built images of the services that Compose selects (`docker compose config --images`): `flumendata.local/hive`, `flumendata.local/spark` and `flumendata.local/jupyter` in the core, `flumendata.local/superset` when the `bi` profile is active, `flumendata.local/airflow` when `orchestration` is and `flumendata.local/unitycatalog` when `uc` is. It uses `docker buildx bake`, but only for the images whose local image is not current (it prints `build skipped` for the others). Every base image is pinned by digest and every JAR and binary is checksum-verified at build time. The first build downloads these inputs and takes several minutes; later runs skip an image whose inputs have not changed and finish in seconds;
3. `docker compose up -d --wait`, which starts the services in dependency order and returns when every long-running service is healthy and the one-shot services (`postgres-init`, `storage-init`) have exited with status 0.

The wait is limited to 300 seconds by default. On a slow host, raise it for that command (the limit covers the wait only, not the image build):

```bash
WAIT_TIMEOUT=600 just up
```

Optional components are profiles: `just up scale` also starts the second Spark worker (it needs about 4.5 GB more memory; see the [memory budget](host-setup.md#memory-and-profiles)). `just up sql` starts Trino, and `just up bi` starts Superset and, with it, Trino (it also builds the Superset image; Trino has a 3 GiB limit and Superset 1 GiB, see the [memory budget](host-setup.md#memory-and-profiles)). `just up orchestration` starts Airflow, which builds its image on the first run and has a 1.5 GiB limit ([Airflow](../services/airflow.md)). The `test` profile is refused here: it belongs to `just test`.

If `just up` reports an unhealthy service, look at the state and the logs:

```bash
just ps
just logs hive-metastore
```

## Check the stack

```bash
just health
just ps
```

`just health` prints one line per service with its state and health. A healthy stack looks like this: `postgres`, `rustfs`, `hive-metastore`, `spark-master`, `spark-worker-1`, `spark-connect`, `spark-history` and `jupyterlab` are `running` and `healthy`; `postgres-init` and `storage-init` are `exited` with code 0, which is their normal final state. With `sql` or `bi`, `trino` is `running` and `healthy` too; with `bi`, so is `superset`, and `superset-init` has `exited` with code 0; with `orchestration`, `airflow` is `running` and `healthy` (it needs up to about two minutes), so is `docker-socket-proxy`, and `airflow-init` has `exited` with code 0. `just ps` shows the same containers with their ports. The published endpoints are:

| Endpoint | URL | Credentials |
|---|---|---|
| RustFS console | `http://localhost:9001` | `RUSTFS_ROOT_USER` and `RUSTFS_ROOT_PASSWORD` from `.env` |
| RustFS S3 API | `http://localhost:9000` | the workload key, `S3_ACCESS_KEY` and `S3_SECRET_KEY` |
| JupyterLab | `http://localhost:8888` | `JUPYTER_PASSWORD` from `.env`; change it with `just jupyter-password` |
| Superset (profile `bi`) | `http://localhost:8088` | user `admin` and `SUPERSET_ADMIN_PASSWORD` from `.env`; change it with `just superset-password` |
| Airflow (profile `orchestration`) | `http://localhost:8085` | user `admin` and `AIRFLOW_ADMIN_PASSWORD` from `.env`; change it with `just airflow-password` |
| Trino (profiles `sql`, `bi`) | `http://localhost:8082` | none (loopback only); `just trino` opens the CLI |
| Spark master UI | `http://localhost:8080` | none (loopback only) |
| Spark History Server | `http://localhost:18080` | none (loopback only) |
| Spark Connect | `sc://localhost:15002` | none (loopback only) |

PostgreSQL and the Hive Metastore are never published; use `just psql` for a PostgreSQL shell. To run the smoke tests against the stack, see [Testing and CI](../development/testing.md): `just test` on an idle stack, or `just test -m "not large"` on one that is in use.

## Stop and start again

```bash
just down
```

`just down` removes the containers and networks and keeps every volume and the data directory. `just up` brings the same tables back. To delete the data too, use `just clean --data`, which asks you to type the full path of `DATA_DIR`; it deletes every named volume of the project (PostgreSQL, benchmark results, Airflow logs, listed in the prompt), the objects in RustFS, **your notebooks** in `DATA_DIR/notebooks` and the gateway's certificate authority in `DATA_DIR/gateway`. A plain `just clean` asks for confirmation and, like `just down`, keeps the data.

## Notes per host

### WSL2

- Clone the repository inside the distro (for example `~/FlumenData`), never under `/mnt/c`. `DATA_DIR` must also stay on the Linux filesystem.
- The memory the stack can use is what the WSL VM has, set in `.wslconfig` (see [Host setup](host-setup.md#wsl2)).
- Docker Desktop's WSL integration must be off for this distro, so the Docker Engine installed by `scripts/bootstrap-host.sh` is the only one.
- The published ports are on the distro's loopback interface; Windows reaches them as `localhost`. If a Windows browser cannot open `http://localhost:9001`, see the WSL notes in [Remote Access](remote-access.md#wsl2).

### Bare-metal Linux

Nothing is specific to this host type: open the URLs above in a browser on the same machine.

### Headless server on the LAN

Run every command over SSH on the server. The stack publishes on `127.0.0.1` by default, so from your computer use an SSH tunnel to reach the UIs and Spark Connect; [Remote Access](remote-access.md) has the ready-made command. To use the web UIs from the LAN without a tunnel, run `just gateway-on`: it puts one TLS entry in front of all of them, and Remote Access explains how to trust its certificate. The next section covers a server without internet access.

## A server without internet access

The server needs the network only to get its inputs: the base images and files of the build, and the pulled images (PostgreSQL and RustFS for the core, Trino for `sql` and `bi`, the Docker socket proxy for `orchestration`, Caddy for `gateway`). Once the images are on the machine the stack starts offline: option 1 with `just up` while the images are current, option 2 with `just up` once the images match the checkout. There are two ways to get there.

**Option 1: prepare the server while it is online.** Run the installation as above (`just init`, then `just up`) once, with internet access, and stop the stack. This builds `flumendata.local/hive`, `flumendata.local/spark` and `flumendata.local/jupyter` and pulls the pinned PostgreSQL and RustFS images. If you will use Trino or Superset, also run `just up bi` once while online: it pulls the pinned Trino image and builds the Superset image. For Airflow, run `just up orchestration` once while online too: it builds the Airflow image and pulls the pinned socket proxy image. After that, `just up` (and `just up bi`, `just up orchestration`) is served from the local images and needs no network.

An image is current when it exists, its `org.opencontainers.image.revision` label is the last commit that changed that image's inputs (the merge commit when a merge brought the change), and that revision is a clean commit. `just up` builds only the images that are not current. With the images present it needs neither the network nor the build cache, so `docker builder prune`, `docker system prune` or BuildKit's own garbage collection do not matter. It needs the network again only when an image has to be rebuilt: after a `git pull` that changed the inputs of the image, when those inputs have uncommitted changes (the revision ends in `-dirty`), in a copy without git history (revision `unknown`), or after the image was removed; a rebuild downloads the inputs again unless the cache still holds them. To check before you start, compare the revisions the checkout expects with the labels of the images, as in the server check of option 2 below; if they differ, `just up` rebuilds, and without network it stops. The Compose-only start described at the end of option 2 never builds, but it does not check the images against the checkout either, so use it only as a fallback.

**Option 2: copy the images from another machine** that has already built them. It has three prerequisites; if one fails, use option 1:

- **The containerd image store on both machines.** `docker info --format '{{json .DriverStatus}}'` must show `io.containerd.snapshotter.v1`. On the classic `overlay2` store (kept by an engine upgraded from an older version) an image ID is not the digest of its pin, so the pulled images cannot be matched by their pinned references.
- **The same CPU architecture** on both machines.
- **The same commit** on both machines, with nothing modified. On both, `git rev-parse HEAD` must print the same value and `git status --porcelain` must print nothing. The source machine rebuilds right before `docker save`, so the images match its checkout, and the revision labels printed there (`org.opencontainers.image.revision`) must not end in `-dirty` or be `unknown` (checked below). Each label is the last commit that changed the inputs of that image, not `HEAD`: it is usually older than `HEAD`, and the two labels can differ; when a merge brought the change, that commit is the merge commit. The `-dirty` check differs from `git status --porcelain`: it looks only at `images/<image>`, `conf/<image>`, `docker-bake.hcl` and the `versions.env` values the image uses, and it also counts untracked and ignored files; `git status --porcelain --ignored --untracked-files=all -- images/<image> conf/<image> docker-bake.hcl` shows what makes an image dirty.

The server needs five images for the core: the three built locally (hive, spark, jupyter) and the two pinned third-party images, all referenced from `versions.env`. With the `sql` or `bi` profile it also needs the pinned Trino image (`TRINO_IMAGE`, handled like the PostgreSQL and RustFS images below: `docker save` it, and after `docker load` give it its name back with `docker tag "${ref##*@}" "${ref%@*}"`), with `bi` the locally built `flumendata.local/superset:<SUPERSET_VERSION>` (`just build superset`, then save it and check its revision label like the others), and with `orchestration` the locally built `flumendata.local/airflow:<AIRFLOW_VERSION>`, handled the same way (`just build airflow`), and the pinned `DOCKER_SOCKET_PROXY_IMAGE`, handled like the Trino image, and with `uc` the locally built `flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, handled the same way (`just build unitycatalog`). On the machine that has them, from the repository root:

```bash
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
jupyter="flumendata.local/jupyter:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
git rev-parse HEAD
git status --porcelain
just build stack
# if you also copy the tests image: just build tests
# the server must reproduce these revisions: the labels printed below equal the 2nd column here (hive, jupyter, spark, tests: the plan lists the images sorted by name)
# without the tests image, drop `tests` from the plan command and "$tests" from the inspect command
scripts/ci/build-plan.sh plan stack tests | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$hive" "$jupyter" "$spark" "$tests"
docker save "$hive" "$spark" "$jupyter" "$rustfs" "$postgres" | ssh <user>@<server> docker load
```

For the smoke tests and the quickstart client you also need the tests image (it exists on the source machine once `just test` or `just build tests` has run there), and for the rclone procedures of the guides, the image `S3_CLI_IMAGE` (present once a guide has used it). Copy them the same way:

```bash
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"
docker save "$tests" "$rclone" | ssh <user>@<server> docker load
```

For the `sql` and `bi` profiles copy the pinned Trino image too, and for `bi` the Superset image. The first part runs on the source machine, the second on the server after the load and after `just init` (Compose needs the `.env` that it creates): Trino arrives with an ID only, so give it its name back, then compare the revision of the Superset image (neither value may end in `-dirty` or be `unknown`) and check that every image of the profile arrived (the last command prints an error for each missing image):

```bash
trino="$(sed -n 's/^TRINO_IMAGE=//p' versions.env)"
superset="flumendata.local/superset:$(sed -n 's/^SUPERSET_VERSION=//p' versions.env)"
# source machine
just build superset
docker save "$trino" "$superset" | ssh <user>@<server> docker load
# server, after the load and after `just init`
docker tag "${trino##*@}" "${trino%@*}"
scripts/ci/build-plan.sh plan superset | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$superset"
docker compose --profile bi config --images | xargs -r -n1 docker image inspect --format '{{.Id}}'
```

For the `orchestration` profile do the same with the pinned socket proxy image and the Airflow image: in the commands above use `DOCKER_SOCKET_PROXY_IMAGE` where they say `TRINO_IMAGE`, `airflow` where they say `superset`, `AIRFLOW_VERSION` where they say `SUPERSET_VERSION` and `--profile orchestration` where they say `--profile bi`. For the `gateway` profile copy the pinned `CADDY_IMAGE` the same way as the Trino image (nothing is built for it) and use `--profile gateway` in the last check.

For the experimental `uc` profile copy only the Unity Catalog server image, which is built locally: in the commands above use `unitycatalog` where they say `superset`, `UNITYCATALOG_VERSION` where they say `SUPERSET_VERSION` and `--profile uc` where they say `--profile bi`, and leave out what is about the Trino image: the `trino=` line, the `docker tag "${trino##*@}" ...` line, and `"$trino"` in `docker save` (`uc` pulls no image of its own).

Then, on the server, create the configuration. `docker load` restores the images you built under their names, but each pulled image arrives with an ID only, which is the digest of its pin in `versions.env`, so Compose would not find it and would try to pull. Give them their names back, check that this machine is at the same commit as the source and that every image Compose will use arrived (the last command prints an error for each missing image and exits with a non-zero status; it proves the load, not the commit):

```bash
just init
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
jupyter="flumendata.local/jupyter:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
for ref in "$rustfs" "$postgres"; do docker tag "${ref##*@}" "${ref%@*}"; done
# only if you also copied the rclone image:
# rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"; docker tag "${rclone##*@}" "${rclone%@*}"
git rev-parse HEAD
git status --porcelain
# what must match: the HEAD above equals the source's, and the labels below equal the 2nd column here (hive, jupyter, spark, tests)
# without the tests image, drop `tests` from the plan command and "$tests" from the inspect command
scripts/ci/build-plan.sh plan stack tests | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$hive" "$jupyter" "$spark" "$tests"
docker compose config --images | xargs -r -n1 docker image inspect --format '{{.Id}}'
```

The `git` commands must print the same `HEAD` as on the source and nothing else, and each revision of `plan stack tests` must equal the label of the loaded image (neither may end in `-dirty` or be `unknown`). When they do, the images are exactly what this checkout builds, and `just up` is the way to start: it checks each image against the checkout again every time, so it also catches an image left behind by a later `git pull`, and it builds nothing. `just test` works the same way for the tests image, which the same check covers (a copied tests image at the same commit is skipped):

```bash
just up
just test -m "not large"
```

Use `-m "not large"` on a stack that is in use, and drop it on an idle one. `just down` is safe: it builds nothing.

If a revision does not match (another commit, uncommitted changes in the inputs of an image, a copy without git history), `just up` would rebuild that image and need the network. The fallback is to start with Compose directly, which never builds:

```bash
scripts/check-pins.sh && docker compose up -d --wait --wait-timeout 300 --pull never
```

In the same fallback, the smoke tests run through their Compose service. This mirrors the `just test` recipe (the same environment, the same steps, the Hive Metastore log check at the end); use `-m "not large"` on a stack that is in use, and drop it on an idle one:

```bash
running="$(docker compose --profile '*' ps --status running --services)"
workers="$(printf '%s\n' "$running" | grep -E '^spark-worker-[0-9]+$' | sort | paste -sd, -)"
services="$(printf '%s\n' "$running" | sort | paste -sd, -)"
echo "Running workers: $workers"
scripts/check-pins.sh && TEST_EXPECTED_WORKERS="$workers" TEST_RUNNING_SERVICES="$services" docker compose --profile test run --rm --no-deps tests pytest -m "not large"
scripts/ci/check-hms-log.sh
```

!!! warning "The Compose-only start does not check the images against the checkout"
    It starts, and the test recipe above runs, whatever images are on the machine under those names, so after a `git pull` it can run images that no longer match the code. Use it only when you know the images are the right ones, and run `scripts/check-pins.sh` after any `.env` change (the `&&` does it for you).

!!! warning "Updating an offline server needs the network when the images change"
    `git pull` followed by `just up` rebuilds only the images whose inputs differ. The inputs of an image are `images/<image>`, `conf/<image>` (`images/hive` and `conf/hive`, `images/spark` and `conf/spark`, `images/jupyter` and `conf/jupyter`, `images/superset` and `conf/superset`, `images/airflow` and `conf/airflow`, `images/unitycatalog` and `conf/unitycatalog`), `docker-bake.hcl` and the values of the `versions.env` keys that image uses; untracked and ignored files under those directories count too. A change to one image, or to a key only another image uses, rebuilds only the image it concerns; an edited comment in `versions.env` rebuilds nothing; any change to `docker-bake.hcl`, even a comment, rebuilds every image. The rebuild downloads its inputs, so it needs internet access. A pull that only changes documentation, tests or other files leaves the images untouched. Run the update on a machine with network access, or copy the rebuilt images as in option 2.

## Next steps {#next-steps}

- [Quick Start](quickstart.md): your first Spark Connect session and Delta table.
- [Architecture](architecture.md): how the services, networks and volumes fit together.
- [Remote Access](remote-access.md): reaching the stack from another machine.
- [Known Limitations](../reference/known-limitations.md): what to know before loading data.
