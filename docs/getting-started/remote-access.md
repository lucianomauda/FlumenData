# Remote access

By default every published port of FlumenData listens on `127.0.0.1`, the machine the stack runs on. This page explains the three variables that control exposure, what is published where, and how to reach a stack that runs on another machine (a headless LAN server, or WSL2 seen from outside) before the authenticated gateway arrives in phase 5. The decision behind this design is [ADR-008](../adr/0008-remote-access.md).

## The three variables

Set them in `.env` (never in `versions.env`). `just up` applies a change by recreating the affected services.

| Variable | Default | Controls |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | The address on which services with their own authentication are published: RustFS and JupyterLab, Superset when the `bi` profile is up and Airflow when the `orchestration` profile is up (one variable publishes all of them together); the gateway in a later phase. Set it to the server's LAN address to serve them on the network |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | The address of the endpoints without authentication: the Spark master UI, the Spark History Server, Spark Connect and Trino (profiles `sql` and `bi`). It must stay on loopback |
| `PUBLIC_HOST` | `localhost` | The host name that users type in the browser. It builds the default CORS origin of the RustFS console, it is the name that the Host checks of Superset and Airflow accept besides `localhost` (any other name gets a 400; an IP address always works) and, in later phases, redirects. Use the server's DNS name or LAN IP when the stack runs on another machine |

## What is published where

| Service | Port (variable, default) | Published on | Authentication |
|---|---|---|---|
| RustFS S3 API | 9000 (`RUSTFS_API_PORT`) | `BIND_ADDRESS` | S3 access key and secret |
| RustFS console | 9001 (`RUSTFS_CONSOLE_PORT`) | `BIND_ADDRESS` | User and password (`RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD`) |
| JupyterLab | 8888 (`JUPYTER_PORT`) | `BIND_ADDRESS` | Password (`JUPYTER_PASSWORD` in `.env`) |
| Spark master UI | 8080 (`SPARK_MASTER_UI_PORT`) | `LOCAL_BIND_ADDRESS` | None |
| Spark Connect | 15002 (`SPARK_CONNECT_PORT`) | `LOCAL_BIND_ADDRESS` | None |
| Spark History Server | 18080 (`SPARK_HISTORY_PORT`) | `LOCAL_BIND_ADDRESS` | None |
| Trino (profiles `sql`, `bi`) | 8082 (`TRINO_PORT`) | `LOCAL_BIND_ADDRESS` | None |
| Superset (profile `bi`) | 8088 (`SUPERSET_PORT`) | `BIND_ADDRESS` | User `admin` and password (`SUPERSET_ADMIN_PASSWORD` in `.env`) |
| Airflow (profile `orchestration`) | 8085 (`AIRFLOW_PORT`) | `BIND_ADDRESS` | User `admin` and password (`AIRFLOW_ADMIN_PASSWORD` in `.env`) |

Spark Connect has no authentication: whoever reaches it can run code with the workload's S3 key. That code runs in executors, which reach the Hive Metastore without authentication (full control of the catalog), receive the Spark RPC secret and have outbound internet access. The Spark UIs have no login either, and neither has Trino: whoever reaches it reads every table and writes the writable catalogs. That is why they never listen on `BIND_ADDRESS`; in phase 5 they become reachable on the network only through the Caddy gateway, which authenticates every request.

Loopback protects against other computers, not against other users: `127.0.0.1` is per host, not per user, so any local account or process on the machine can reach these endpoints. Keep the stack on a host where you trust everyone who can log in.

PostgreSQL (5432), the Hive Metastore (9083), the Spark master RPC (7077), the master's REST submission server (6066, switched off), the worker UI (8081), the driver RPC and block manager (7078, 7079) and the application UI (4040) are never published at all. The same goes for the experimental Unity Catalog server (8080, profile `uc`): it has no login, so it is never published and the gateway never routes it ([Unity Catalog](../services/unity-catalog.md)).

`scripts/check-pins.sh` runs in CI and in `just init`, `just up`, `just config`, `just scale-on` and `just test`; a plain `docker compose up` does not run it, so run it yourself after any `.env` change if you start the stack that way. It refuses to continue when any of these holds:

- `LOCAL_BIND_ADDRESS` is not a loopback address (`127.0.0.0/8` or `::1`);
- a service that is not on the allow-list of natively authenticated services publishes a port on a non-loopback address, or any service publishes on all interfaces (`0.0.0.0` or `::`), which includes `BIND_ADDRESS=0.0.0.0`: use a specific address instead;
- a service publishes one of the never-published ports above;
- `PUBLIC_HOST` or `RUSTFS_CORS_ORIGINS` contains `*`.

## An SSH tunnel to the server {#ssh-tunnel}

Before the gateway, the way in from another computer is an SSH tunnel: it carries the ports you ask for through an encrypted connection and the stack keeps listening on loopback. Run this on your computer, with the default ports:

```bash
ssh -N -L 127.0.0.1:15002:127.0.0.1:15002 -L 127.0.0.1:8080:127.0.0.1:8080 -L 127.0.0.1:18080:127.0.0.1:18080 -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

While it runs, `sc://localhost:15002` reaches Spark Connect (see the [Quick Start](quickstart.md)), `http://localhost:8080` the master UI, `http://localhost:18080` the History Server and `http://localhost:8888` JupyterLab (sign in with `JUPYTER_PASSWORD`), as if the stack were local. `-N` opens no shell; stop the tunnel with Ctrl+C. The leading `127.0.0.1:` makes the tunnel listen on your computer's loopback only (without it, SSH may listen on every interface of your computer, and anyone on your network could use the tunnel). If you changed a port variable in the server's `.env`, use that value after the last colon; the number after the first `127.0.0.1:` is the port on your computer and may be anything that is free.

With the `sql` or `bi` profile up, add Trino, and with `bi` Superset (it listens on `BIND_ADDRESS`, loopback by default, so the same kind of tunnel reaches it):

```bash
ssh -N -L 127.0.0.1:8082:127.0.0.1:8082 -L 127.0.0.1:8088:127.0.0.1:8088 user@server
```

`http://localhost:8088` is then Superset (sign in as `admin` with `SUPERSET_ADMIN_PASSWORD`; the name `localhost` is one that its Host check accepts) and `localhost:8082` is Trino, for a client on your computer.

With the `orchestration` profile up, Airflow listens on `BIND_ADDRESS` too, so one more forward reaches it:

```bash
ssh -N -L 127.0.0.1:8085:127.0.0.1:8085 user@server
```

`http://localhost:8085` is then Airflow (sign in as `admin` with `AIRFLOW_ADMIN_PASSWORD`; `localhost` is a name that its Host check accepts).

The RustFS console and S3 API listen on `BIND_ADDRESS`, which is also loopback by default, so they use the same kind of tunnel:

```bash
ssh -N -L 127.0.0.1:9001:127.0.0.1:9001 -L 127.0.0.1:9000:127.0.0.1:9000 user@server
```

Keep the console on port 9001 on your computer. The console only accepts browser requests from the origin in its CORS setting, which defaults to `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, that is `http://localhost:9001` with the defaults. If you use another local port, set `RUSTFS_CORS_ORIGINS` in the server's `.env` to the origin you really type, for example `RUSTFS_CORS_ORIGINS=http://localhost:19001`, then run `just up`.

## Publishing RustFS, JupyterLab, Superset and Airflow on the LAN {#lan}

RustFS, JupyterLab, Superset and Airflow have their own authentication, so they are the services you can serve on the network today. `BIND_ADDRESS` publishes all of them together (Superset only when the `bi` profile is up, Airflow only when `orchestration` is); there is no separate switch for one of them. On the server, set the server's own LAN address and name in `.env`:

```bash
BIND_ADDRESS=192.168.1.20
PUBLIC_HOST=storage.example.lan
```

Then run `just up`, or `just up bi` if you use Superset and `just up orchestration` if you use Airflow (a plain `just up` does not touch them). The console is at `http://storage.example.lan:9001`, because its CORS origin follows `PUBLIC_HOST`, JupyterLab at `http://storage.example.lan:8888`, Superset at `http://storage.example.lan:8088` and Airflow at `http://storage.example.lan:8085` (their Host checks accept that name because it is `PUBLIC_HOST`; by IP address they work too); to allow several console names, list them (comma-separated) in `RUSTFS_CORS_ORIGINS`. **The traffic is plain HTTP:** the RustFS root password, the JupyterLab password and the Superset and Airflow passwords cross the LAN in clear at every sign-in (and so do the Superset and Airflow session cookies, the Airflow API tokens and the queries you run), the JupyterLab session cookie and everything you type in a notebook or terminal are readable by anyone on the path (a notebook can run any code as the container user), and all S3 data is unencrypted. Until TLS arrives with the gateway of phase 5, the SSH tunnel above is the recommended default even on a LAN; publish them this way only on a network you fully trust. The Spark endpoints stay on loopback whatever you set here.

## Notes per host

### WSL2 {#wsl2}

- From Windows on the same PC, the ports are reachable as `localhost`: WSL2 forwards the distro's loopback ports to Windows by default (`localhostForwarding` in `.wslconfig`). Nothing else is needed for a browser or a client on that PC.
- Another computer on the network cannot reach a WSL2 stack in the default NAT mode, and `BIND_ADDRESS` would be an address inside the WSL virtual network, not your PC's. For access from other machines, run FlumenData on a Linux server and use the tunnel above, or read Microsoft's [WSL networking guide](https://learn.microsoft.com/windows/wsl/networking) about mirrored mode and the Windows firewall rules it needs.
- If `http://localhost:9001` does not open from Windows, check that the stack is healthy (`just health`) and that `localhostForwarding` has not been turned off in `.wslconfig`; then run `wsl --shutdown` and start the distro again.

### Bare-metal Linux

Nothing is specific to this host type. Use `localhost` on the machine itself, or the server procedure above when you reach it from another computer.

### Headless server on the LAN

Keep `LOCAL_BIND_ADDRESS` and `BIND_ADDRESS` on loopback and use the SSH tunnels above, or publish RustFS, JupyterLab, Superset and Airflow as described, on a trusted network. Commands for the stack run in an SSH session on the server (see [Installation](installation.md)).

## Next steps {#next-steps}

- [Architecture](architecture.md): the networks and what each service exposes.
- [RustFS](../services/rustfs.md): ports, credentials and the CORS setting.
- [Environment Variables](../configuration/environment.md): every variable of `.env`.
