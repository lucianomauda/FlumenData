# JupyterLab

JupyterLab is the notebook client of the stack. One image, `flumendata.local/jupyter:<SPARK_VERSION>`, built by `just build` from `images/jupyter`, runs it. It is a lean client: the notebooks send their work to the cluster through Spark Connect and read and write S3 with the workload key. The authentication decision is in [ADR-008](../adr/0008-remote-access.md) and the write rule for shared tables in [ADR-003](../adr/0003-spark-delta-connect.md).

## Opening it {#opening}

| Aspect | Value |
|---|---|
| URL | `http://localhost:8888` on the host that runs the stack |
| Port | 8888 (`JUPYTER_PORT`) |
| Published on | `BIND_ADDRESS` (`127.0.0.1` by default): JupyterLab authenticates by itself, so it follows the rule of the services with native authentication |
| Networks | The client network only; it has no route to the Hive Metastore or to Spark RPC |
| Memory | Limit of 1 GiB, for the server and every open kernel together |
| Healthcheck | The `/login` page answers 200, which happens once the server and its extensions are loaded |

`just up` starts it with the core. `just jupyter-password` prints the address (`PUBLIC_HOST` and `JUPYTER_PORT` from `.env`) after it changes the password. That address works from another machine only if `BIND_ADDRESS` publishes it. On a headless server see [LAN use](#lan). VS Code can use this server for its notebooks too, with the same password: see [Using VS Code](../guides/vscode.md).

## The password {#password}

There is no token and no unauthenticated mode: the server refuses to start without a password, and a token in the URL or in a header is rejected.

- **`just init`** writes a random `JUPYTER_PASSWORD` to `.env` the first time, only when none is set. Read it from `.env` if you want to keep it.
- **`just jupyter-password`** sets your own. It asks twice with a hidden prompt, rewrites that one line of `.env` and recreates only the `jupyterlab` container, so open sessions and kernels end but your files are kept. If JupyterLab is not running, the new password applies at the next `just up`.

The rules, as the recipe enforces them:

| Rule | Value |
|---|---|
| Minimum length | 16 characters (the entrypoint refuses to start below 12) |
| Allowed characters | Printable characters without spaces |
| Forbidden characters | `$` `#` `'` `"` `\` and the backtick (they are special in `.env` files and in Compose) |

An empty value, two different entries or a value that breaks a rule leave `.env` untouched. The image's entrypoint refuses to start with fewer than 12 characters, so a hand-edited `.env` cannot hold less than that. JupyterLab has no login throttle, which is why the recipe asks for 16. The password is never printed and never passed as a command-line argument; the entrypoint hashes it with argon2 at start-up and removes it from the environment of the server and of the kernels. That protects against accidents (an environment dump, a child process), not against code that runs in a kernel: see [Security notes](#security). More in [Commands](../configuration/commands.md#jupyter-password) and [Environment variables](../configuration/environment.md).

## LAN use {#lan}

The server itself speaks plain HTTP, so with `BIND_ADDRESS` set to a LAN address the password and the session cookie cross the network in clear. From another machine, prefer the TLS gateway ([Remote access](../getting-started/remote-access.md#gateway)), which serves JupyterLab at `https://<PUBLIC_HOST>:8447/` (a port of its own, so its own browser origin; the direct `http://localhost:8888/` on the host itself does not change), or an SSH tunnel with the default bind address:

```bash
ssh -N -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

Then open `http://localhost:8888` on your own machine. Use a LAN address only on a network you trust, and remember that `BIND_ADDRESS` publishes RustFS (and Superset, when `bi` is up) as well, not only JupyterLab. [Remote access](../getting-started/remote-access.md) describes both ways for the three host types (WSL2, bare-metal Linux and a headless server).

## Files {#files}

| In the file browser | On the host | Notes |
|---|---|---|
| `notebooks/` | `${DATA_DIR}/notebooks` | Your own work. Created by `just init` (mode 700), owned by `HOST_UID:HOST_GID`, which is also the user the container runs as |
| `examples/` | `notebooks/examples` in the repository | **Read-only.** Copy a notebook into `notebooks/` before you change it (right-click in the file browser, or `cp` in a terminal) |
| `notebooks/.jupyter-state/` | `${DATA_DIR}/notebooks/.jupyter-state` | JupyterLab settings, workspaces and the git identity. Hidden in the file browser; it survives restarts and holds a `.gitignore` that ignores everything in it |

The home directory itself (`/home/jupyter`) is a 64 MiB tmpfs: anything you save outside `notebooks/` is gone when the container restarts. `just clean --data` deletes `${DATA_DIR}/notebooks` along with the RustFS objects and every named volume of the project (PostgreSQL included), after you type the full path of `DATA_DIR`; `just clean` without `--data` keeps them. Copy out whatever you want to keep before cleaning the data.

## The image {#image}

| It contains | It does not contain |
|---|---|
| JupyterLab 4 and its Git extension (`jupyterlab-git`, with `git`), `ipywidgets` | Java |
| `pyspark-client`, with the same version as the Spark server (`SPARK_VERSION`) | A Spark distribution, or the full `pyspark` |
| pandas, polars, DuckDB, pyarrow, matplotlib, `deltalake` | `pip`; the extension manager is switched off, so nothing is installed from PyPI |

The Python minor version is the one of the cluster (`PYTHON_VERSION`, see the [compatibility page](../reference/compatibility.md)), so Python UDFs that Spark Connect ships to the executors run on the same interpreter. The build fails if either version differs. `SPARK_REMOTE` is set to `sc://spark-connect:15002`, which is what `SparkSession.builder.remote(...)` in the example notebooks uses. The session is a thin client: the work runs on the executors.

## S3 from notebooks {#s3}

The container carries the least-privilege **workload** key (never the RustFS root account) in boto-style variables: `AWS_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` and `AWS_ALLOW_HTTP`, plus `S3_BUCKET=storage` for scratch files (the `lakehouse` bucket is for tables). polars and `deltalake` take these values through `storage_options`; pyarrow takes them as arguments of `pyarrow.fs.S3FileSystem`. The first notebook shows both ([01 Quick start](../guides/example-notebooks.md#notebook-01)).

From a notebook, write shared Delta tables **only through Spark Connect**; polars, DuckDB and `deltalake` read them, or write their own scratch data. This is the operating rule of [ADR-003](../adr/0003-spark-delta-connect.md#amendment-2026-12-15). Since Delta 4.5 the storage refuses a Spark commit that would overwrite another one, and Spark tries again. Writing with `deltalake` or polars to a table that Spark is also writing was not tested here, so it could still lose data. Nothing blocks it technically: the workload key can write there, so the rule is yours to keep.

!!! warning "Do not print `os.environ`"
    Do not print `os.environ`, or any of its values, in a notebook, and especially not in one you commit: it shows the S3 key. Clear the outputs of a notebook before you commit it if you are unsure.

## The 64 MiB rule {#local-relation}

Data that you build in the notebook (`spark.createDataFrame(pandas_frame)`, a Python list, a long `VALUES`) travels through the shared Spark Connect driver. Above 64 MiB the server refuses it with `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. The way around is to write the data to S3 yourself, as Parquet, and let Spark read it from there on the executors:

```python
pl.from_pandas(frame).write_parquet("s3://storage/notebooks/my-data.parquet", storage_options=s3)
df = spark.read.parquet("s3a://storage/notebooks/my-data.parquet")
```

The [example notebooks page](../guides/example-notebooks.md#notebook-01) shows the refusal and this path with real output, and [Known limitations](../reference/known-limitations.md#local-data) explains the limit, including the narrow-rows case that stays under 64 MiB and can still exhaust the driver's heap.

## Kernels and memory {#kernels}

The 1 GiB limit covers the server **and every open kernel**, and a heavy kernel can use hundreds of MiB. With the first three example notebooks the container peaked at 702 to 787 MiB (the [plan](../roadmap/v2-plan.md) has the measurements). Shut down the kernels you no longer use: the Kernel menu, *Shut Down Kernel*, or the *Running Terminals and Kernels* panel in the left sidebar. On 2026-12-14, with several notebooks open during a heavy run, the container was at 878 MiB of 1 GiB.

Closing a notebook tab does not stop its kernel, and JupyterLab reopens the tabs of the last session, each with its own kernel. On 2026-12-15 seven idle kernels were running right after the page was opened; ending them took the container's non-reclaimable memory from 504 to 229 MiB.

When the limit is reached, Linux ends a process in the container, usually the largest kernel: JupyterLab reports that the kernel died and starts it again, and its variables are lost. If the server itself is ended, Docker restarts the container and every open kernel is lost. Saved files in `notebooks/` are kept. Idle kernels are **not** shut down automatically: culling is not configured. It is a backlog decision (idle culling and a larger limit, against the memory budget of the [plan](../roadmap/v2-plan.md)).

## DuckDB extensions {#duckdb-extensions}

The image does not contain DuckDB's extensions (`httpfs`, `delta`). The example notebooks never need them: they give DuckDB an Arrow dataset made by `deltalake`. DuckDB, however, may try to download an extension on demand when a query needs one (for example `delta_scan` or a direct `s3://` path), and the server configuration does not turn that off, so such a query reaches the internet at run time if the container can. This is a known gap with respect to the no-downloads-at-runtime rule; the backlog is to bake the extensions into the image with checksums from `versions.env`, or to disable the automatic install. Until then, read through `deltalake` and Arrow as the notebooks do.

## Security notes {#security}

Notebook and terminal code runs with the permissions of the container, with the workload S3 key and the ability to run jobs on the cluster. The accepted scan findings and what they ask of you (above all, do not clone untrusted repositories) are in [Known limitations](../reference/known-limitations.md#jupyterlab-image-findings).
