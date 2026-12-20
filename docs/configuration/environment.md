# Environment variables

FlumenData reads its settings from two files in the repository root. They have different owners and never overlap.

| File | Holds | Changed by | In git |
|---|---|---|---|
| `versions.env` | Pins only: image tags and digests, JAR and binary versions and checksums, host tool versions | The `version-researcher` agent and Renovate, with evidence | Yes |
| `.env` | Host settings (addresses, ports, paths, sizing) and the generated secrets | You, after `just init` creates it | No (git-ignored, mode 600) |
| `.env.example` | The template `just init` copies to `.env` | Developers | Yes |

Compose loads both files for every `include` in `compose.yaml`, so `just` recipes and a plain `docker compose` command see the same values, with no `--env-file` flag. `scripts/check-pins.sh` fails if `.env` or your shell defines a key that `versions.env` owns, because a value there would silently override a pin. Do not export those keys, and do not copy versions into `.env`. The versions themselves are listed on the [compatibility page](../reference/compatibility.md).

`.env` is plain `KEY=VALUE` lines: no quotes, no spaces around `=`, comments on their own lines.

## Network and exposure

| Variable | Default | Meaning |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | Address that services with native authentication publish on: RustFS (API and console), JupyterLab, Superset (profile `bi`) and Airflow (profile `orchestration`) (one variable publishes all of them); in gateway mode Superset and Airflow publish no port. Set a LAN address only on a trusted network: the traffic is plain HTTP, so the RustFS root password, the JupyterLab password and the Superset and Airflow passwords (with their session cookies) cross the LAN in clear at every sign-in and all S3 data is unencrypted. An SSH tunnel avoids that ([Remote access](../getting-started/remote-access.md)) |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Address of the endpoints without authentication: Spark master UI, History Server, Spark Connect and Trino. It must stay on loopback: `scripts/check-pins.sh` refuses anything else, because whoever reaches Spark Connect can run code. From another machine, use the gateway or an SSH tunnel |
| `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | Address on which the Caddy gateway (profile `gateway`) publishes its five TLS ports, and the only service that is meant to use it. Set the server's LAN address to serve the stack on the network over TLS, and keep `BIND_ADDRESS` on loopback. `scripts/check-pins.sh` refuses `0.0.0.0`, and refuses any other service on this address when it is a LAN address that differs from `BIND_ADDRESS` ([Remote access](../getting-started/remote-access.md#gateway)) |
| `PUBLIC_HOST` | `localhost` | Host name people type in the browser. It builds the default CORS origin of the RustFS console. Use the server's DNS name or LAN IP when the stack runs on another machine. It is also the one extra `Host` name that Superset and Airflow accept (besides `localhost`, the service's own name and IP addresses). With the gateway it is also the name that clients type, the name in the certificate (use the server's LAN IP here when there is no DNS) and the public URL of Airflow. It must be a host name or an IP address: letters, digits, `.`, `-` and `_`, starting and ending with a letter or a digit, or an IPv6 address in `[brackets]`. A space, a port, a brace or `*` is refused by `scripts/check-pins.sh`, and by the gateway container at start-up, because the Caddyfile reads this value as text |

The reasoning and the access recipes are in [Remote access](../getting-started/remote-access.md).

## Data on the host {#data-on-the-host}

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `./data` | Where RustFS keeps its objects (`$DATA_DIR/rustfs`), where JupyterLab keeps your notebooks (`$DATA_DIR/notebooks`) and where the gateway keeps its certificate authority and your own certificate (`$DATA_DIR/gateway`). Relative paths resolve against the repository root. `scripts/check-pins.sh` refuses `/`, a system directory itself (`/etc`, `/usr`, `/var`, `/bin`, `/sbin`, `/lib*`, `/boot`, `/dev`, `/proc`, `/sys`, `/run`, `/root`, `/opt`, `/srv`, `/tmp`, `/home`), anything under `/etc`, `/usr`, `/bin`, `/sbin`, `/lib*`, `/boot`, `/dev`, `/proc` or `/sys`, your home directory itself, the repository and any parent of it. A dedicated subdirectory of your home, `/srv`, `/opt` or `/var` (for example `/srv/flumendata`) is fine. A subdirectory of `/tmp` is accepted, but not for data you keep: `/tmp` is often a tmpfs or cleaned at boot. Bind mounts are judged by their real path, so a symlink inside the repository that leaves it is refused, while a `DATA_DIR` that is itself a symlink (a data disk) works. Keep it on the Linux filesystem (ext4 or xfs), not under `/mnt/c` on WSL2. PostgreSQL does not live here: it uses the named volume `postgres-data`, and each Spark service has its own work-dir volume |
| `RUSTFS_MEM_LIMIT` | `1g` | Container memory limit of RustFS. Raise it when a worker gets more than 4 cores: see [Memory for the storage](#storage-memory). A benchmark scenario sets it to 2 GiB for one command through `just bench-scenario`, without touching `.env` |
| `HOST_UID`, `HOST_GID` | your `id -u` and `id -g` | Owner of the RustFS files and of the notebooks under `DATA_DIR`, and the user and group that the JupyterLab container runs as. `just init` fills them; `scripts/gen-secrets.sh` refuses to run as root unless `FLUMEN_ALLOW_ROOT=1` is set. <span id="host-uid"></span>Root is not accepted even then, as uid or as gid and in any spelling (`0`, `00`, `+0`, `-0`): `scripts/check-pins.sh` refuses a configuration in which `rustfs`, `jupyterlab` or `caddy` would run as root ([H15](../reference/compatibility.md#h15)). Run `just init` as a regular user. If it already ran as root (after `FLUMEN_ALLOW_ROOT=1`), set `HOST_UID` and `HOST_GID` in `.env` to a regular user, then `chown -R <uid>:<gid> "$DATA_DIR"/rustfs "$DATA_DIR"/notebooks "$DATA_DIR"/gateway`, and `chown <uid>:<gid> .env` as well if `just` will run as that user: `just init` created them as root with mode 700 (and `.env` with mode 600), and the services could not open them |
| `COMPOSE_PROFILES` | empty | Comma-separated profiles that a plain `just up` or `docker compose up` also starts: `scale`, `sql`, `bi`, `orchestration`, `gateway`, `uc`. Empty means the core only. `scale`, `sql`, `bi`, `orchestration` and `gateway` exist now (`bi` brings Trino by itself, and `just up` builds the Superset image when `bi` is active and the Airflow image when `orchestration` is), and so does the experimental `uc` (the Unity Catalog server, [details](../services/unity-catalog.md)). `gateway` is put here by `just gateway-on`, together with `COMPOSE_FILE`; do not add it by hand. Do not put `test`, `pipeline` or `bench` here: `just test`, `just pipeline-run` and `just bench-create` handle them |
| `COMPOSE_FILE` | not set | Written by `just gateway-on` as `compose.yaml:compose/gateway-mode.yaml` and removed by `just gateway-off`. The second file is the gateway mode: Superset and Airflow publish no port and trust the gateway's forwarded headers. `scripts/check-pins.sh` refuses the profile `gateway` without this file and this file without the profile |
| `COMPOSE_PROJECT_NAME` | not set | Leave it unset. The project name is fixed, the `name:` of `compose.yaml` (`flumendata`): `just clean --data` lists the volumes of that name, and the Docker socket proxy allows only `flumendata-bench-runner-1` and `flumendata-bench-runner-2-1`. `scripts/check-pins.sh` refuses any other value, in the environment or in `.env` |

`just init` creates `$DATA_DIR/rustfs`, `$DATA_DIR/notebooks` and `$DATA_DIR/gateway` (mode 700) and a marker file, `$DATA_DIR/.flumendata-data`. `just clean --data` refuses to delete anything in a directory without that marker; when it runs, it also deletes every named Docker volume of the project (not only PostgreSQL), your notebooks along with the objects, and `$DATA_DIR/gateway` too: the gateway's certificate authority (every client must then trust a new root) and your own certificate and key (keep a copy outside `DATA_DIR`).

## Spark sizing

These three settings apply to each Spark worker. The default design is two workers, each in a 4.5 GiB container that runs one 3 GiB executor. Worker 2 only runs with the `scale` profile (`just scale-on`).

| Variable | Default | Meaning |
|---|---|---|
| `SPARK_WORKER_CORES` | `2` | Cores each worker offers, and cores of each executor. Use 2 to 4; with more, raise `RUSTFS_MEM_LIMIT` too ([Memory for the storage](#storage-memory)) |
| `SPARK_EXECUTOR_MEMORY` | `3g` | Heap of the one executor each worker runs. It is also exactly the memory the worker offers, so a worker can always place its executor. (`SPARK_WORKER_MEMORY` no longer exists: delete it from an old `.env`, where it is now ignored) |
| `SPARK_WORKER_MEM_LIMIT` | `4608m` | Container memory limit of a worker |

**The rule: change the two memory variables together.** The limit has to hold the executor heap plus about 1.5 GiB for the worker daemon (256 MiB heap), the executor's capped off-heap parts (direct memory, metaspace, code cache, threads), the Python workers (one per core, each spilling above 256 MiB) and `/tmp`. So `SPARK_WORKER_MEM_LIMIT` is about `SPARK_EXECUTOR_MEMORY` + 1.5g.

| `SPARK_EXECUTOR_MEMORY` | `SPARK_WORKER_MEM_LIMIT` | Use |
|---|---|---|
| `2g` | `3584m` | Small hosts and CI: `scripts/ci/size-for-ci.sh` applies this pair so two workers fit a hosted runner |
| `3g` | `4608m` | The default; what the memory budget and the measurements describe |
| `6g` | `7680m` | Larger hosts, for heavier queries |

A limit lower than the rule makes the kernel kill the worker (see `restarts` and `oom` in `scripts/ci/measure-memory.sh`, in [Testing and CI](../development/testing.md)). Spark Connect reads the same two values as its `spark.executor.memory` and `spark.executor.cores`, so the executors it asks for always fit the workers. `just up` applies a change by recreating the affected services. Sizing of the whole host is in the [memory budget](../roadmap/v2-plan.md). What a second worker or more cores per worker buy, measured at three data sizes, is on [Cluster size and data growth](../guides/cluster-size.md#sizes).

### Memory for the storage {#storage-memory}

RustFS buffers the reads in flight in memory. What `RUSTFS_MEM_LIMIT` has to hold grows with the number of Spark cores that read at once (`SPARK_WORKER_CORES` × workers) and with the size of the data.

| Workers | `RUSTFS_MEM_LIMIT` |
|---|---|
| Up to 4 cores each (the recommended range) | `1g`, the default |
| More than 4 cores each, or heavy queries on tables of several gigabytes | `2g` (a margin: the benchmark ran with it, `1g` was not tried on tables that large) |

The default comes from the stress notebook at scale 1, run once per line on 2026-12-15:

| Spark cores in total | `RUSTFS_MEM_LIMIT` | `OPTIMIZE ZORDER` | Result |
|---|---|---|---|
| 2 | `512m` | 77 s | Completes |
| 4 (2 workers) | `512m` | 54 s | Completes |
| 6 | `512m` | 291 s | Stalls, then the kernel kills RustFS |
| 12 (2 workers) | `512m` | 1218 s | Stalls, then the kernel kills RustFS |
| 12 (2 workers) | `1g` | 34 s | Completes; RustFS's own memory peaked at about 740 MiB, swap included |
| 12 (2 workers) | `4g` | 30 s | Completes |

The measurement covers Spark only, with tables of up to about 1.5 GB. Trino reads the same storage and was not part of it.

A later, larger run points the same way. In the [benchmark of the cluster sizes](../guides/cluster-size.md) (scales 1 to 3, with RustFS at 2 GiB), the highest memory of RustFS itself, swap included, was 808 MiB, with one worker of 6 cores at the largest scale; the other 6-core runs peaked between 325 and 552 MiB. That is under the `1g` default and well above the `512m` that stalled, which is why the table above keeps `2g` for more than 4 cores only as a margin: those runs had 2 GiB and were not repeated with 1 GiB.

When the limit is too low, RustFS first fills its memory and its swap and takes every CPU of the host: the query stops making progress while the Spark tasks wait, for several minutes. Failed tasks report `Timeout while fetching result for range[...]` (`just logs spark-connect`), and `docker stats` shows RustFS using almost every CPU (its memory column reaches the limit in healthy runs too, because of the page cache). Then the kernel may kill RustFS; Docker restarts it, the reads in flight fail with `Connection refused`, and Spark retries the tasks. On a host without swap, expect the kill sooner. `scripts/ci/measure-memory.sh` shows the restart in its `restarts` column ([Testing and CI](../development/testing.md)), but its `oom` column goes back to 0 when the container restarts. The kernel log keeps the kill: `journalctl -k | grep 'Killed process'` (with `sudo` if your user cannot read it).

## Ports

| Variable | Default | Service | Published on |
|---|---|---|---|
| `RUSTFS_API_PORT` | `9000` | RustFS S3 API | `BIND_ADDRESS` |
| `RUSTFS_CONSOLE_PORT` | `9001` | RustFS console | `BIND_ADDRESS` |
| `JUPYTER_PORT` | `8888` | JupyterLab | `BIND_ADDRESS` |
| `SUPERSET_PORT` | `8088` | Superset (profile `bi`; has its own login) | `BIND_ADDRESS` (no port in gateway mode) |
| `AIRFLOW_PORT` | `8085` | Airflow (profile `orchestration`; has its own login) | `BIND_ADDRESS` (no port in gateway mode) |
| `SPARK_MASTER_UI_PORT` | `8080` | Spark master UI | `LOCAL_BIND_ADDRESS` |
| `SPARK_CONNECT_PORT` | `15002` | Spark Connect | `LOCAL_BIND_ADDRESS` |
| `SPARK_HISTORY_PORT` | `18080` | Spark History Server | `LOCAL_BIND_ADDRESS` |
| `TRINO_PORT` | `8082` | Trino (profiles `sql` and `bi`; no authentication) | `LOCAL_BIND_ADDRESS` |
| `GATEWAY_PORT` | `8443` | Gateway: the UIs by path and Spark Connect (profile `gateway`) | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_TRINO_PORT` | `8444` | Gateway: Trino | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_S3_PORT` | `8445` | Gateway: the RustFS S3 API | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_CONSOLE_PORT` | `8446` | Gateway: the RustFS console | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_JUPYTER_PORT` | `8447` | Gateway: JupyterLab, at `/` of its own origin | `GATEWAY_BIND_ADDRESS` |

PostgreSQL (5432) and the Hive Metastore (9083) are never published, and neither are the Spark RPC ports. `scripts/check-pins.sh` checks the resolved configuration for this on every `just up`.

## Gateway {#gateway}

Settings of the Caddy gateway (profile `gateway`). Turn it on with `just gateway-on`; what it routes and how to use it is in [Remote access](../getting-started/remote-access.md#gateway). The ports and `GATEWAY_BIND_ADDRESS` are in the two tables above.

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_USER` | `flumen` | The gateway user: the login of the Spark master UI, the History Server and Trino, and the Trino identity of every query that comes through the gateway. Not secret. Only letters, digits, `.`, `_` and `-` (`[A-Za-z0-9._-]+`) |
| `GATEWAY_CPUS` | `1` (commented out in `.env.example`) | The CPU limit of the `caddy` container. Every wrong password sent to a basic-auth route costs one bcrypt check, so the limit keeps a flood of wrong passwords from taking the host's cores; it slows the gateway only. `scripts/check-pins.sh` requires a limit |
| `GATEWAY_OWN_CERT` | not set | `1` uses your own certificate: the full chain in `$DATA_DIR/gateway/own-tls/cert.pem` and the key in `$DATA_DIR/gateway/own-tls/key.pem` (the gateway refuses to start without them), instead of Caddy's internal CA. Keep a copy of both outside `DATA_DIR`: `just clean --data` deletes them. `just test` then reads the CA that signed it from `$DATA_DIR/gateway/own-tls/ca.pem`, and the certificate must also name `gateway` and `localhost` (the probe's names); this mode has not been run live with `just test` |
| `GATEWAY_SUBNET` | `172.30.254.0/24` (commented out in `.env.example`) | The subnet of the private `gateway` network that `caddy`, Superset and Airflow share. Change it, together with the two variables below, only when it collides with one of your networks |
| `GATEWAY_IP_RANGE` | `172.30.254.128/25` (commented out in `.env.example`) | The part of the subnet that Docker hands out to Superset and Airflow. It excludes `GATEWAY_PROXY_IP`, so no other container can take it. It must lie inside `GATEWAY_SUBNET` |
| `GATEWAY_PROXY_IP` | `172.30.254.2` (commented out in `.env.example`) | The fixed address of `caddy` on that network. Superset and Airflow trust the forwarded client address from this address only. It must lie inside `GATEWAY_SUBNET` and outside `GATEWAY_IP_RANGE`; `scripts/check-pins.sh` refuses any other combination |

## Airflow

| Variable | Default | Meaning |
|---|---|---|
| `AIRFLOW_LOG_RETENTION_DAYS` | `14` (commented out in `.env.example`) | Days to keep the task logs in the `airflow-logs` volume: the `airflow` container deletes older files at start and every hour. It must be a whole number; anything else makes the container exit at start. Nothing else bounds the size of the logs ([Airflow](../services/airflow.md#logs)) |
| `DOCKER_SOCKET` | `/var/run/docker.sock` (commented out in `.env.example`) | Path of the Docker socket on the host, which only `docker-socket-proxy` mounts, read-only, so that the benchmark DAG can start, stop and read the log of one container. The default is where a rootful Docker has it; set the path of yours when it is elsewhere. `scripts/check-pins.sh` accepts only an absolute path that ends in `.sock`. A rootless Docker is not supported ([Airflow](../services/airflow.md#docker-proxy)) |

## Engine lab {#engine-lab}

| Variable | Default | Meaning |
|---|---|---|
| `BENCH_DATAGEN_MEM_LIMIT` | `1536m` (commented out in `.env.example`) | Memory limit of the `bench-datagen` one-shot that `just bench-data` runs. The default fits scale factors 1 and 10 |
| `BENCH_DATAGEN_CPUS` | `4` (commented out in `.env.example`) | CPU limit of the same one-shot (the generator uses up to 4 threads). Docker refuses a limit above the CPUs of the host, so lower it on a host with fewer than 4 |

The sizes of a scenario are not set in `.env`. A scenario (`4x4` or `4x8`) is a total budget of CPUs and memory that [`just bench-scenario`](commands.md#bench) gives to RustFS, the Spark cluster and Trino through shell variables of that one command: it overrides `RUSTFS_MEM_LIMIT` and the `SPARK_*` and `TRINO_*` sizes for that command only, and `just up` puts every default back. Its numbers are in `bench/scenarios/<scenario>.env`. The round that a runner container executes is the `BENCH_ROUND` of `just bench-create <round> <scenario>`, a file of `bench/rounds/`. `scripts/check-pins.sh` refuses only the variables that a scenario alone sets, for example `BENCH_SCENARIO`, `SPARK_CONNECT_CPUS`, `SPARK_WORKER_CPUS` and `TRINO_MEM_LIMIT`; the knobs documented on this page, such as `RUSTFS_MEM_LIMIT` and `SPARK_WORKER_CORES`, stay yours. See the [benchmark methodology](../benchmark/methodology.md#scenarios).

## Object storage

| Variable | Default | Meaning |
|---|---|---|
| `S3_BUCKETS` | `lakehouse storage spark-events bench` | Buckets that `storage-init` creates, space-separated, and the only ones the workload key can touch. Keep `lakehouse` (the warehouse) and `spark-events` (event logs): Spark's configuration points at them |
| `RUSTFS_ROOT_USER` | `flumen-admin` | RustFS root account name: console login and administration. Not secret |
| `RUSTFS_CORS_ORIGINS` | commented out | Origins allowed by the RustFS console and API, comma-separated, no `*`. Without it the origin is `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, and in gateway mode also `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`. If you set it in gateway mode, include the `https://` gateway origin or the console sign-in on the gateway port stops working |

## Secrets

Leave these empty in `.env.example`: `just init` fills every empty one with a random value and never changes one that is already set. The names below are the keys, not the values.

| Variable | Used by | Notes |
|---|---|---|
| `POSTGRES_USER` | PostgreSQL | Superuser name, default `postgres`. Not secret |
| `POSTGRES_PASSWORD` | PostgreSQL, `postgres-init` | Superuser password, used by `just psql` |
| `METASTORE_DB_PASSWORD` | `postgres-init`, Hive Metastore | Password of the `metastore` role |
| `SUPERSET_DB_PASSWORD` | `postgres-init`, Superset | Password of the `superset` role (Superset's metadata database) |
| `AIRFLOW_DB_PASSWORD` | `postgres-init`, Airflow | Password of the `airflow` role (Airflow's metadata database) |
| `RUSTFS_ROOT_PASSWORD` | RustFS, `storage-init` | Root password. Admin only: no workload receives it |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Spark, Hive Metastore, tests, JupyterLab, Trino, Unity Catalog (profile `uc`, in the environment of its bootstrap hook only) | Least-privilege workload key, limited to `S3_BUCKETS` by `storage-init`. The access key is 20 characters |
| `BENCH_S3_ACCESS_KEY`, `BENCH_S3_SECRET_KEY` | Benchmark runner (profile `bench`) | Read-only S3 key of the engine lab, created by `storage-init`: it can list and read `s3://bench/tpch/` and nothing else. The runner holds this key and no other |
| `SPARK_AUTH_SECRET` | Spark master, workers, Spark Connect | Shared secret of Spark's own RPC (`spark.authenticate`) |
| `JUPYTER_PASSWORD` | JupyterLab, tests | Login password, in plain text in `.env` (mode 600). `just init` generates a random one only when it is empty or absent; choose or change it with `just jupyter-password` (at least 16 characters; the image itself refuses anything under 12). The container hashes it at start-up |
| `TRINO_SHARED_SECRET` | Trino (profiles `sql` and `bi`) | Trino's `internal-communication.shared-secret`; required even with a single node |
| `SUPERSET_SECRET_KEY` | Superset (profile `bi`) | Flask `SECRET_KEY`: signs the session cookies and encrypts the passwords of database connections stored in Superset |
| `SUPERSET_ADMIN_PASSWORD` | Superset `superset-init`, tests | Password of the Superset user `admin`, in plain text in `.env` (mode 600): used to create it the first time `just up bi` runs, and never again (an existing admin keeps its password). To choose your own, edit it in `.env` before that, or change it later with `just superset-password`, which also updates `.env`. At least 12 printable characters, no spaces, none of `$ # ' " \` or the backtick; a shorter value makes `superset-init` fail. Do not empty it |
| `AIRFLOW_ADMIN_PASSWORD` | Airflow `airflow-init`, tests | Password of the Airflow user `admin`, in plain text in `.env` (mode 600): used to create it the first time `just up orchestration` runs, and never again (an existing admin keeps its password). To choose your own, edit it in `.env` before that, or change it later with `just airflow-password`, which also updates `.env`. At least 12 printable characters, no spaces, none of `$ # ' " \` or the backtick; a shorter value makes `airflow-init` fail. Do not empty it |
| `AIRFLOW_FERNET_KEY` | Airflow (profile `orchestration`) | Encrypts the passwords of connections and the variables stored in Airflow's database |
| `AIRFLOW_API_SECRET_KEY` | Airflow (profile `orchestration`) | Signs the browser session |
| `AIRFLOW_JWT_SECRET` | Airflow (profile `orchestration`) | Signs the API tokens (the browser uses one too) |
| `GATEWAY_PASSWORD` | Gateway (profile `gateway`) | Password of the gateway user `GATEWAY_USER`, in plain text in `.env` (mode 600). The gateway container hashes it with bcrypt at every start and removes the plain value from its environment. It protects the Spark UIs and Trino, and has no login throttle, so keep it random. At least 24 characters; with the gateway on, `scripts/check-pins.sh` and the container refuse a shorter one (the generated value is longer) |
| `SPARK_CONNECT_GATEWAY_TOKEN` | Gateway (profile `gateway`), tests | The bearer token that Spark Connect clients send through the gateway: `sc://<host>:8443/;use_ssl=true;token=<this value>`. The Spark server itself never checks it. At least 32 letters and digits, nothing else (a `*` would act as a wildcard in the gateway's header match); with the gateway on, `scripts/check-pins.sh` and the container refuse anything else. The generated 48 hexadecimal characters fit |
| `UC_DB_PASSWORD` | `postgres-init`, Unity Catalog (profile `uc`, experimental) | Password of the `unitycatalog` role (its metadata database) |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | Unity Catalog (profile `uc`) | 32 random bytes in base64; encrypts the S3 secret that the server stores in PostgreSQL ([Unity Catalog](../services/unity-catalog.md#variables)) |

`just init` on an existing `.env` adds any secret key that is missing, without touching the rest. It does not add non-secret settings that a newer `.env.example` introduced: Compose defaults cover them, and you can copy the lines you want by hand.

## Timeouts

| Variable | Default | Meaning |
|---|---|---|
| `WAIT_TIMEOUT` | `300` | Seconds `just up` and `just scale-on` wait for every service to become healthy and every one-shot to exit 0 |

`just` does not read `.env`, so set this one in the command line: `WAIT_TIMEOUT=900 just up`.

## Changing a setting

After you edit `.env`, run `just up` with the profiles you run (for example `just up bi`): Compose recreates only the services whose configuration changed. Files under `conf/` are mounted read-only, and edits apply when the service restarts (`docker compose restart <service>`). Restart Spark Connect after restarting the master (see [Apache Spark](../services/spark.md)).

## Rotating secrets {#rotating-secrets}

Empty the value in `.env` (`KEY=`), run `just init` and then `just up`, unless the table says more is needed. `just init` regenerates only the empty keys, each in its own format (for example the 20-character `S3_ACCESS_KEY`), leaves every other value alone and prints key names, never values. It generates passwords, keys and tokens only: user names (`RUSTFS_ROOT_USER`, `POSTGRES_USER`) are not generated by `scripts/gen-secrets.sh`, so edit them in `.env` and do not empty them (an empty `RUSTFS_ROOT_USER` makes `just up` stop with an error).

| Secret | What happens | Extra step |
|---|---|---|
| `SPARK_AUTH_SECRET` | Compose recreates the master, the workers and Spark Connect together; running queries and Connect sessions end. The History Server does no Spark RPC and keeps running | If worker 2 runs, use `just up scale`: a plain `just up` does not recreate it, so it would keep the old secret and could not register with the master. All the others must hold the same value, which `just up` guarantees |
| `METASTORE_DB_PASSWORD` | `postgres-init` runs on every `just up` and sets the role's password to the value in `.env`; the Hive Metastore is recreated with it | None |
| `AIRFLOW_DB_PASSWORD` | `postgres-init` sets the role's password to the new value, but a running `airflow` keeps the old one in its environment and its new database connections fail to authenticate | With Airflow running, use `just up orchestration` (or have `orchestration` in `COMPOSE_PROFILES`): a plain `just up` does not touch the inactive profile, so Airflow would not be recreated. Recreating it cuts off the running tasks, which then run again |
| `SUPERSET_DB_PASSWORD` | `postgres-init` sets the role's password to the new value, but a running `superset` keeps the old one in its environment and its new database connections fail to authenticate | With Superset running, use `just up bi` (or have `bi` in `COMPOSE_PROFILES`): a plain `just up` does not touch the inactive profile, so Superset would not be recreated |
| `TRINO_SHARED_SECRET` | Trino is recreated with the new value | With Trino running, use `just up sql` or `just up bi` |
| `POSTGRES_PASSWORD` | PostgreSQL applies this variable only when it creates a new data volume, so the running server keeps the old password until you change it in the database, and `postgres-init` logs in with the value in `.env` | In this order: (1) empty the value and run `just init`; the server still has the old password, and `just psql` needs none; (2) print the new value with `sed -n 's/^POSTGRES_PASSWORD=//p' .env`, run `just psql`, then `\password postgres` (use your `POSTGRES_USER`) and enter it twice; (3) run `just up`. Do not run `just up` between (1) and (2): `postgres-init` could not log in |
| `RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD` | RustFS and `storage-init` are recreated with the new root account | Empty `RUSTFS_ROOT_PASSWORD` only; to change the user name, edit `RUSTFS_ROOT_USER` by hand. Sign in to the console with the new values |
| `S3_SECRET_KEY` | `storage-init` sets the new secret on the workload user, and every workload is recreated with it | Name the profiles you run, for example `just up bi` or `just up sql scale`: a plain `just up` leaves Trino and worker 2 with the old key. With `uc`, run `just up uc` too: the key is in the environment of the Unity Catalog bootstrap hook, a change there changes the service's configuration hash (`docker compose config --hash`), so `up` recreates `unity-catalog` and the hook stores the new key in the catalog |
| `S3_ACCESS_KEY` | `storage-init` creates a new user with the policy and the workloads switch to it; the old user stays in RustFS and keeps working with the workload policy | Name the profiles you run, for example `just up bi` or `just up sql scale`: a plain `just up` leaves Trino and worker 2 with the old key; with `uc`, run `just up uc` so the bootstrap hook stores the new key (the server recreation is explained in the `S3_SECRET_KEY` row). Delete the old user in the RustFS console. After a leak, rotate `S3_SECRET_KEY` first (the old secret stops working) or delete the old user before you change the key |
| `JUPYTER_PASSWORD` | `jupyterlab` is recreated; open sessions and kernels end | Use `just jupyter-password`: it asks for the new password with a hidden prompt, writes it to `.env` and recreates only `jupyterlab` |
| `SUPERSET_SECRET_KEY` | `superset-init` and `superset` are recreated with the new key; every session and API token ends | With Superset running, use `just up bi` (a plain `just up` does not touch the inactive profile). Passwords stored in Superset's own database connections are encrypted with the key and can no longer be read after the change. **Before** you change the key, note which connections have a password and delete them; change the key and run `just up bi`; then create the connections again (the provisioned Trino connection has no password, so it needs nothing) |
| `SUPERSET_ADMIN_PASSWORD` | Emptying it and running `just init` only generates a value for `.env`: an existing admin keeps its password, because `superset-init` creates the user once, and the login test fails until the two agree | Do not empty it: use `just superset-password` to change the password in Superset and in `.env` together |
| `AIRFLOW_FERNET_KEY` | `airflow-init` and `airflow` are recreated with the new key. The key encrypts the passwords of the connections and the variables stored in Airflow's database, and what was stored with the old key can no longer be read | With Airflow running, use `just up orchestration` (a plain `just up` does not touch the inactive profile). **Before** you change the key, note which connections have a password and which variables you use, and delete them; change the key and run `just up orchestration`; then create them again. A fresh install has none, so it loses nothing |
| `AIRFLOW_API_SECRET_KEY` | `airflow-init` and `airflow` are recreated; every browser session ends | With Airflow running, use `just up orchestration` |
| `AIRFLOW_JWT_SECRET` | `airflow-init` and `airflow` are recreated; every API token ends, and the browser uses a token of this kind too | With Airflow running, use `just up orchestration`. After a suspected leak, also look for users you did not create ([Airflow](../services/airflow.md#security)) |
| `AIRFLOW_ADMIN_PASSWORD` | Emptying it and running `just init` only generates a value for `.env`: an existing admin keeps its password, because `airflow-init` creates the user once, and the login test fails until the two agree | Do not empty it: use `just airflow-password` to change the password in Airflow and in `.env` together |
| `GATEWAY_PASSWORD` | The `caddy` container is recreated and hashes the new password at start-up; the browsers that were signed in to the Spark UIs and Trino are asked again | None: `just up` includes the `gateway` profile through `COMPOSE_PROFILES`. Tell the people who use the gateway user |
| `SPARK_CONNECT_GATEWAY_TOKEN` | The `caddy` container is recreated with the new token; the old one stops working at once, and a Spark Connect session that came through the gateway fails at its next call | None: `just up`. Give the new value to every client that connects through the gateway. Clients inside the Docker network never used it |
| `UC_DB_PASSWORD` | `postgres-init` runs on every `just up` (the core included) and sets the role's password to the new value, but a running `unity-catalog` keeps the old one in its environment and its new database connections fail to authenticate | With the Unity Catalog server running, use `just up uc` (or have `uc` in `COMPOSE_PROFILES`): a plain `just up` does not touch the inactive profile, so the server would not be recreated |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | `unity-catalog` is recreated with the new key. The key encrypts the S3 secret that the server stores in its database, and what was stored with the old key can no longer be read. The bootstrap writes the `rustfs` credential again each time `up` starts or recreates the container, so that start stores it under the new key (the re-run of the bootstrap was tested; a key change end to end was not) | With the server running, use `just up uc` (a plain `just up` does not touch the inactive profile). Credentials you created by hand in the catalog, for example an STS one, must be created again |

!!! warning "Secrets are visible to `docker inspect`"
    Compose passes secrets to containers as environment variables, so anyone who can run `docker` on the host (a member of the `docker` group) can read them. The Spark image keeps `SPARK_AUTH_SECRET` out of command lines and out of the daemon JVMs' environment, and the JupyterLab image hashes `JUPYTER_PASSWORD` at start-up and removes it from the server's environment, but `docker inspect` still shows both. `just config` hides the values; `just config --full` prints them.
