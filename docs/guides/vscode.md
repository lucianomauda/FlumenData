# Using VS Code

VS Code can run the notebooks you edit in it on the JupyterLab server of the stack, with the same password. The editor is yours; the kernel is the one in the `jupyterlab` container, with the same Python as the cluster, `pyspark-client` at the Spark version and `SPARK_REMOTE` already pointing at Spark Connect. This is the "existing Jupyter server" feature of Microsoft's Jupyter extension. The server is set up for it, with nothing to change: it accepts a client that is not a browser, with the same login, and still refuses a web page from another site.

## Connecting {#connecting}

1. Start the stack with `just up`. Choose your own JupyterLab password with `just jupyter-password` if you have not yet.
2. In VS Code, install the **Jupyter** extension (publisher Microsoft) and open or create an `.ipynb` file. A copy of `notebooks/examples/01_quickstart.ipynb` is a good first one.
3. Open the kernel picker at the top right of the notebook: **Select Kernel**, **Select Another Kernel...**, **Existing Jupyter Server...**, then enter `http://localhost:8888` (the port is `JUPYTER_PORT`). Enter the URL **without** `?token=`: the server has no token login.
4. Type the JupyterLab password when VS Code asks, give the server any name, and pick **Python 3 (ipykernel)**.
5. Check the kernel in a cell. With Spark 4.3.0 and Python 3.13 it prints `4.3.0 (3, 13)`, and the second cell returns `10`:

    ```python
    import sys, pyspark
    print(pyspark.__version__, sys.version_info[:2])
    ```

    ```python
    import os
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
    spark.range(10).count()
    ```

The menu wording belongs to the extension and changes between its versions. If the server does not answer, check `just health` and `just logs jupyterlab`. When you change the password with `just jupyter-password`, the container is recreated: your kernels end and VS Code asks for the new password the next time.

## Where VS Code is, by host type {#hosts}

| Host | What to enter |
|---|---|
| Linux on your own machine (bare-metal) | `http://localhost:8888` |
| WSL2 | With VS Code attached to the distro (the WSL extension), `http://localhost:8888`, as on Linux. From a plain Windows window, `localhost` also reaches the distro through WSL's localhost forwarding, which is on by default ([Remote access](../getting-started/remote-access.md#wsl2)) |
| Headless server on the LAN, VS Code on your computer | Open an SSH tunnel first, `ssh -N -L 127.0.0.1:8888:127.0.0.1:8888 user@server`, then enter `http://localhost:8888`. Or use VS Code's Remote-SSH to the server, where `localhost:8888` is the server's own |

Entering `http://<PUBLIC_HOST>:8888` with `BIND_ADDRESS` set to a LAN address also works, but the password and the session cookie then cross the network in clear: [Remote access](../getting-started/remote-access.md#lan) and [JupyterLab](../services/jupyterlab.md#lan) explain why the tunnel is the better default. With the gateway on, JupyterLab is also at `https://<PUBLIC_HOST>:8447/` (TLS, its own origin); for a browser that is the way to use it from the LAN. Connecting VS Code to that address was not tested, and VS Code must trust the gateway's root certificate first, so keep the tunnel for VS Code.

## What to know before you rely on it {#limits}

- **The kernel runs in the container, not on your computer.** It has the Python packages of the image (pandas, polars, DuckDB, pyarrow, matplotlib, `deltalake` and the Spark client) and you cannot install more, because the image has no `pip` ([JupyterLab](../services/jupyterlab.md#image)). The virtual environment you selected in VS Code for other work is not used.
- **Files on your computer are not the notebook's files.** The kernel sees the filesystem of the container: `notebooks/` (your own work, which is `DATA_DIR/notebooks` on the host), the read-only `examples/` and a small temporary home directory. A path like `data.csv` in your VS Code workspace does not exist for the kernel. Put data in S3 and read it from there, or save the files in the notebooks folder of the host (`DATA_DIR/notebooks`, created by `just init`) so that the kernel can open them ([Files](../services/jupyterlab.md#files)). The notebook file itself stays where you opened it; it is not copied into the container.
- **Closing VS Code does not stop the kernel.** It keeps running in the container, and so does a cell that is still running. Idle kernels keep their memory too. The container has a 1 GiB limit for the server and every kernel together, and each notebook of each client (VS Code, a browser tab) is a kernel of its own. Shut down the ones you no longer use with the **Running Terminals and Kernels** panel of JupyterLab ([Kernels and memory](../services/jupyterlab.md#kernels)). Restarting the container (`docker compose restart jupyterlab`, or `just jupyter-password`) ends them all.
- **Long runs work, with one care.** A run of several hours of the stress-test notebook was done this way. The kernel does the work, so closing the editor or losing the connection does not cancel it. What VS Code shows when you connect again is up to the extension, so keep the results you need in tables or files, as the stress-test notebook does with its own results ([Example notebooks](example-notebooks.md#notebook-04)).
- **Each kernel opens its own Spark Connect session** on the shared driver, so the rules of [Local data through Spark Connect](../reference/known-limitations.md#local-data) apply (64 MiB for `createDataFrame`).
