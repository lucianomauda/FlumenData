# Quick Start

This walk-through opens a Spark Connect session on the running stack, creates a Delta table, changes it, reads an old version of it and looks at the Spark UIs. The client here is a Python shell. If you prefer a notebook, the same statements run in [JupyterLab](../services/jupyterlab.md) (the first [example notebook](../guides/example-notebooks.md#notebook-01) starts the same way) or in [VS Code](../guides/vscode.md).

Before you start, the stack must be up and healthy (see [Installation](installation.md)):

```bash
just health
```

## Open a Spark Connect session

Spark Connect is the single entry point of the cluster: every client sends its queries to port 15002, and one shared driver runs them. Use one of the clients below; they reach the same server.

### From a client container

The recommended client is a throwaway container built from the same locked image that runs the smoke tests (`images/tests`): its Python and its `pyspark-client` come from a lockfile, match the server's versions and live outside the shared driver. It sits on the client network, like any other client, and `SPARK_REMOTE` already points to Spark Connect. Build the image once (this step needs the network, and `just test` builds it too), then open a Python shell in a new container that is removed when you leave it:

```bash
just build tests
docker compose --profile test run --rm --no-deps tests python
```

Run it as written: extra `run` flags break the conditions under which the image's scan findings are accepted, and `check-pins.sh` cannot see them.

The shell does not predefine a session. Create it with the address that the container already has in `SPARK_REMOTE`:

```python
import os
from pyspark.sql import SparkSession

spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
```

Leave the shell with `exit()`. This works the same on WSL2, on bare-metal Linux and over SSH on a server.

### From the Spark container

The Spark image ships PySpark with the Python that the executors use, so nothing else is needed and the versions always match:

```bash
docker compose exec spark-connect /opt/spark/bin/pyspark --remote sc://localhost:15002
```

The shell predefines a Spark Connect session named `spark`. Leave it with `exit()`.

!!! warning "This shell runs inside the shared driver's memory"
    The shell starts in the `spark-connect` container, so everything it holds counts against the memory limit of the one driver that every client shares. A large `collect()` or `toPandas()` there can get the driver killed, which ends every session. Keep results small, and close the shell before `just test`.

### From your own computer

A client on another computer reaches Spark Connect through the gateway (`sc://<host>:8443/;use_ssl=true;token=<SPARK_CONNECT_GATEWAY_TOKEN>`) or through a tunnel to port 15002 (see [Remote Access](remote-access.md#gateway)) and needs the same versions as the server: `pyspark-client` equal to `SPARK_VERSION`, the same Python minor version as `PYTHON_VERSION` if you run Python UDFs ([ADR-011](../adr/0011-python-313.md)) and `pandas<3`. The set that the project tests is locked, with hashes, in `images/tests/uv.lock`; install from that lockfile or use the client container above. There is no unlocked install command here on purpose.

!!! note "The first query waits for executors"
    Spark Connect starts executors on demand (dynamic allocation with `minExecutors=0`) and releases them after 60 seconds without work. The first query after a quiet period therefore waits a few seconds for an executor to start; the following ones do not.

## Create a Delta table

Run these statements in the session. The database has no explicit `LOCATION` on purpose: its tables go to the default warehouse, `s3a://lakehouse/warehouse/`. Databases with an explicit `LOCATION` have a limitation that is described in [Known Limitations](../reference/known-limitations.md#explicit-location).

```python
spark.sql("CREATE DATABASE IF NOT EXISTS demo")
spark.sql("CREATE TABLE demo.people (id INT, name STRING) USING delta")
spark.sql("INSERT INTO demo.people VALUES (1, 'Ana'), (2, 'Bruno')")
spark.sql("UPDATE demo.people SET name = 'Bruna' WHERE id = 2")
spark.sql("SELECT * FROM demo.people ORDER BY id").show()
```

Every statement is a Delta commit. Look at the history and read the table as it was after the `INSERT`, before the `UPDATE`:

```python
spark.sql("DESCRIBE HISTORY demo.people").select("version", "operation").show()
spark.sql("SELECT * FROM demo.people VERSION AS OF 1 ORDER BY id").show()
spark.sql("SHOW DATABASES").show()
```

`SHOW DATABASES` lists `default` and `demo`. The table files are in the `lakehouse` bucket under `warehouse/demo.db/people/`; open the RustFS console at `http://localhost:9001` (user and password in `.env`: `RUSTFS_ROOT_USER` and `RUSTFS_ROOT_PASSWORD`) to see the Parquet files and the `_delta_log` directory.

## Look at the Spark UIs

- **Master UI**, `http://localhost:8080`: the registered workers and the running application, `FlumenData Spark Connect`. Executors show up while a query runs and are released after they have been idle for a minute.
- **History Server**, `http://localhost:18080`: finished applications and their stages. The Spark Connect driver never ends, so its event log is published in rolled files of 10 MB: the application appears in the History Server only after its first 10 MB of events, which takes a few busy queries, not at the start of a session.

When the stack runs on another machine, both UIs need the gateway (`/spark/` and `/history/`) or an SSH tunnel; see [Remote Access](remote-access.md).

## Bigger data

A DataFrame built on the client, such as `spark.createDataFrame(...)` from a pandas DataFrame or a long `VALUES` list, is sent to the shared Spark Connect driver and held in its memory. The server rejects such local data above 64 MiB with `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. Anything bigger belongs in S3 as Parquet or Delta: write the files to the `lakehouse` bucket (the RustFS console accepts uploads) and read them from Spark, or generate the data on the cluster:

```python
spark.range(5_000_000).selectExpr("id", "id % 10 AS bucket").write.format("delta").saveAsTable("demo.numbers")
spark.sql("SELECT bucket, count(*) AS n FROM demo.numbers GROUP BY bucket ORDER BY bucket").show()
```

[Known Limitations](../reference/known-limitations.md#local-data) explains the limit, why it exists and what happens when a client raises it.

## Clean up

If you go on to [Trino](../services/trino.md) or [Superset](../services/superset.md), do this later: their examples read `demo.people`.

```python
spark.sql("DROP TABLE demo.numbers")
spark.sql("DROP TABLE demo.people")
spark.sql("DROP DATABASE demo")
```

## Next steps

- [Architecture](architecture.md): what runs where and why.
- [Apache Spark](../services/spark.md): ports, memory, dynamic allocation and configuration.
- [JupyterLab](../services/jupyterlab.md) and the [example notebooks](../guides/example-notebooks.md): the same tables in a notebook.
- [Trino](../services/trino.md): query the same tables with SQL (`just up sql`).
- [Superset](../services/superset.md): charts and dashboards over the lakehouse (`just up bi`).
- [Commands](../configuration/commands.md): every `just` recipe, including `just test`.
