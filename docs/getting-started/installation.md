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

`openssl` is used by `just init` to generate the secrets. Ports `9000`, `9001`, `8080`, `15002` and `18080` must be free on the host; the variables in `.env` can move them (see [Environment Variables](../configuration/environment.md)).

## Get the code

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
```

!!! note "The 2.0 code is on the `v2` branch"
    Until 2.0 is merged into `main`, add `--branch v2` to the `git clone` command to get the 2.0 stack.

## Initialize: `just init`

```bash
just init
```

`just init` prepares the host for the first start. It is safe to run again at any time:

1. Checks that every file under `conf/` and `tests/` is readable by other users. The containers run as unprivileged users and read these directories through read-only mounts; a checkout made with `umask 027` or `077` would make the services fail at start. If the check fails, the recipe lists the files and the fix:

    ```bash
    chmod -R a+rX conf tests
    ```

    `conf/` is world-readable by design, so never put a credential in it: secrets live in `.env`.

2. Runs `scripts/gen-secrets.sh`, which creates `.env` from `.env.example` when `.env` does not exist, and fills every empty secret with a random value (PostgreSQL and RustFS passwords, the workload S3 key, the Spark RPC secret and the tokens that later phases use). Values that are already set are never overwritten, and `.env` is created with mode 600. It also writes `HOST_UID` and `HOST_GID`, the owner of the object files on disk. `.env` is git-ignored; never commit it.
3. Creates the data directory: `DATA_DIR` (default `./data`, set it in `.env`) with a `rustfs` subdirectory (mode 700), and a marker file `.flumendata-data` that `just clean --data` requires before it deletes anything.
4. Runs `scripts/check-pins.sh`, which refuses a configuration that overrides a pinned version, publishes an endpoint without authentication beyond loopback, or uses an image without a digest.

!!! note "A `.env` from before the Spark authentication change"
    A `.env` created by an earlier 2.0 build may lack `SPARK_AUTH_SECRET` (the shared secret of Spark's own RPC). Run `just init` again: it appends the missing keys and leaves every existing value untouched. Settings that were removed since (such as `SPARK_WORKER_MEMORY`, now replaced by `SPARK_EXECUTOR_MEMORY` and `SPARK_WORKER_MEM_LIMIT`) are ignored; delete them from `.env` when you like.

Review `.env` before the first start if you want to change something: the memory of the Spark workers, the ports, `DATA_DIR`, or `PUBLIC_HOST` and the bind addresses for [Remote Access](remote-access.md). Keep `DATA_DIR` on the Linux filesystem (ext4 or xfs).

## Start: `just up`

```bash
just up
```

`just up` runs, in order:

1. the same configuration and permission checks as `just init`;
2. `just build stack`, which builds the images of the stack, `flumendata.local/hive` and `flumendata.local/spark`, with `docker buildx bake`. Every base image is pinned by digest and every JAR and binary is checksum-verified at build time. The first build downloads these inputs and takes several minutes; later runs reuse the build cache and finish in seconds when nothing that feeds the images has changed;
3. `docker compose up -d --wait`, which starts the services in dependency order and returns when every long-running service is healthy and the one-shot services (`postgres-init`, `storage-init`) have exited with status 0.

The wait is limited to 300 seconds by default. On a slow host, raise it for that command (the limit covers the wait only, not the image build):

```bash
WAIT_TIMEOUT=600 just up
```

Optional components are profiles: `just up scale` also starts the second Spark worker (it needs about 4.5 GB more memory; see the [memory budget](host-setup.md#memory-and-profiles)). The `test` profile is refused here: it belongs to `just test`.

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

`just health` prints one line per service with its state and health. A healthy stack looks like this: `postgres`, `rustfs`, `hive-metastore`, `spark-master`, `spark-worker-1`, `spark-connect` and `spark-history` are `running` and `healthy`; `postgres-init` and `storage-init` are `exited` with code 0, which is their normal final state. `just ps` shows the same containers with their ports. The published endpoints are:

| Endpoint | URL | Credentials |
|---|---|---|
| RustFS console | `http://localhost:9001` | `RUSTFS_ROOT_USER` and `RUSTFS_ROOT_PASSWORD` from `.env` |
| RustFS S3 API | `http://localhost:9000` | the workload key, `S3_ACCESS_KEY` and `S3_SECRET_KEY` |
| Spark master UI | `http://localhost:8080` | none (loopback only) |
| Spark History Server | `http://localhost:18080` | none (loopback only) |
| Spark Connect | `sc://localhost:15002` | none (loopback only) |

PostgreSQL and the Hive Metastore are never published; use `just psql` for a PostgreSQL shell. To run the smoke tests against the stack, see [Testing and CI](../development/testing.md): `just test` on an idle stack, or `just test -m "not large"` on one that is in use.

## Stop and start again

```bash
just down
```

`just down` removes the containers and networks and keeps every volume and the data directory. `just up` brings the same tables back. To delete the data too, use `just clean --data`, which asks you to type the full path of `DATA_DIR`. A plain `just clean` asks for confirmation and, like `just down`, keeps the data.

## Notes per host

### WSL2

- Clone the repository inside the distro (for example `~/FlumenData`), never under `/mnt/c`. `DATA_DIR` must also stay on the Linux filesystem.
- The memory the stack can use is what the WSL VM has, set in `.wslconfig` (see [Host setup](host-setup.md#wsl2)).
- Docker Desktop's WSL integration must be off for this distro, so the Docker Engine installed by `scripts/bootstrap-host.sh` is the only one.
- The published ports are on the distro's loopback interface; Windows reaches them as `localhost`. If a Windows browser cannot open `http://localhost:9001`, see the WSL notes in [Remote Access](remote-access.md#wsl2).

### Bare-metal Linux

Nothing is specific to this host type: open the URLs above in a browser on the same machine.

### Headless server on the LAN

Run every command over SSH on the server. The stack publishes on `127.0.0.1` by default, so from your computer use an SSH tunnel to reach the UIs and Spark Connect; [Remote Access](remote-access.md) has the ready-made command and explains how to publish the RustFS console on the LAN. The next section covers a server without internet access.

## A server without internet access

The server needs the network only to get its inputs: the base images and files of the build, and the two pulled images. Once the images are on the machine the stack starts offline: option 1 with `just up` while the build cache exists, option 2 with Compose directly. There are two ways to get there.

**Option 1: prepare the server while it is online.** Run the installation as above (`just init`, then `just up`) once, with internet access, and stop the stack. This builds `flumendata.local/hive` and `flumendata.local/spark`, keeps the build cache and pulls the pinned PostgreSQL and RustFS images. After that, `just up` is served from the local images and cache and needs no network.

`just up` always runs `just build stack` first, so it needs the network again if the build cache is gone (`docker builder prune`, `docker system prune` or BuildKit's own garbage collection). The images stay on the machine, so the fallback is to start with Compose only, exactly as in option 2 below (`scripts/check-pins.sh && docker compose up -d --wait --wait-timeout 300 --pull never`).

**Option 2: copy the images from another machine** that has already built them. It has three prerequisites; if one fails, use option 1:

- **The containerd image store on both machines.** `docker info --format '{{json .DriverStatus}}'` must show `io.containerd.snapshotter.v1`. On the classic `overlay2` store (kept by an engine upgraded from an older version) an image ID is not the digest of its pin, so the pulled images cannot be matched by their pinned references.
- **The same CPU architecture** on both machines.
- **The same commit** on both machines, with nothing modified. On both, `git rev-parse HEAD` must print the same value and `git status --porcelain` must print nothing. The source machine rebuilds right before `docker save`, so the images match its checkout, and the revision label printed there (`org.opencontainers.image.revision`) must not end in `-dirty` (checked below).

The server needs four images: the two built locally and the two pinned third-party images, all referenced from `versions.env`. On the machine that has them, from the repository root:

```bash
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
git rev-parse HEAD
git status --porcelain
just build stack
# if you also copy the tests image: just build tests
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$hive" "$spark"
docker save "$hive" "$spark" "$rustfs" "$postgres" | ssh <user>@<server> docker load
```

For the smoke tests and the quickstart client you also need the tests image (it exists on the source machine once `just test` or `just build tests` has run there), and for the rclone procedures of the guides, the image `S3_CLI_IMAGE` (present once a guide has used it). Copy them the same way:

```bash
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"
docker save "$tests" "$rclone" | ssh <user>@<server> docker load
```

Then, on the server, create the configuration. `docker load` restores the images you built under their names, but each pulled image arrives with an ID only, which is the digest of its pin in `versions.env`, so Compose would not find it and would try to pull. Give them their names back and check that this machine is at the same commit as the source (the `git` commands below must print the same `HEAD` and nothing else). Then check that every image Compose will use arrived (the command prints an error for each missing image and exits with a non-zero status; it proves the load, not the commit) and start the stack with Compose directly:

```bash
just init
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
for ref in "$rustfs" "$postgres"; do docker tag "${ref##*@}" "${ref%@*}"; done
# only if you also copied the rclone image:
# rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"; docker tag "${rclone##*@}" "${rclone%@*}"
git rev-parse HEAD
git status --porcelain
docker compose config --images | xargs -r -n1 docker image inspect --format '{{.Id}}'
scripts/check-pins.sh && docker compose up -d --wait --wait-timeout 300 --pull never
```

A server that received the images by `docker load` has no build cache, so `just up` would try to rebuild them and need the network. Start it, and start it again every time, with the last command above and never with `just up`; run `scripts/check-pins.sh` after any `.env` change (the `&&` does it for you). `just down` is safe: it builds nothing.

`just test` rebuilds the tests image too. The offline equivalent, from the repository root, mirrors the recipe (the same environment, the same steps, the Hive Metastore log check at the end); use `-m "not large"` on a stack that is in use, and drop it on an idle one:

```bash
workers="$(docker compose --profile '*' ps --status running --services | grep -E '^spark-worker-[0-9]+$' | sort | paste -sd, -)"
echo "Running workers: $workers"
scripts/check-pins.sh && TEST_EXPECTED_WORKERS="$workers" docker compose --profile test run --rm --no-deps tests pytest -m "not large"
scripts/ci/check-hms-log.sh
```

!!! warning "Updating an offline server needs the network when the images change"
    `git pull` followed by `just up` rebuilds the images when something that feeds them changed: a directory under `images/`, `conf/hive` or `conf/spark`, `versions.env` (even a comment) or `docker-bake.hcl`. Today one build date covers all of these inputs, so a change to any of them rebuilds every image, not only the one it concerns (task 1.10 changes this). The rebuild downloads its inputs, so it needs internet access. A pull that only changes documentation, tests or other files leaves the images and the cache untouched. Run the update on a machine with network access, or copy the rebuilt images as in option 2.

## Next steps {#next-steps}

- [Quick Start](quickstart.md): your first Spark Connect session and Delta table.
- [Architecture](architecture.md): how the services, networks and volumes fit together.
- [Remote Access](remote-access.md): reaching the stack from another machine.
- [Known Limitations](../reference/known-limitations.md): what to know before loading data.
