# Remote access

By default every published port of FlumenData listens on `127.0.0.1`, the machine the stack runs on. This page explains the four variables that control exposure, what is published where, and how to reach a stack that runs on another machine (a headless LAN server, or WSL2 seen from outside): through the authenticated TLS gateway (profile `gateway`), or through an SSH tunnel. The decision behind this design is [ADR-008](../adr/0008-remote-access.md).

## The four variables

Set them in `.env` (never in `versions.env`). `just up` applies a change by recreating the affected services.

| Variable | Default | Controls |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | The address on which services with their own authentication are published: RustFS and JupyterLab, Superset when the `bi` profile is up and Airflow when the `orchestration` profile is up (one variable publishes all of them together). Plain HTTP: with the gateway on, leave it on loopback |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | The address of the endpoints without authentication: the Spark master UI, the Spark History Server, Spark Connect and Trino (profiles `sql` and `bi`). It must stay on loopback |
| `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | The address on which the Caddy gateway publishes its five TLS ports. Used by the gateway only. Set it to the server's LAN address to serve the whole stack on the network ([The gateway](#gateway)) |
| `PUBLIC_HOST` | `localhost` | The host name that users type in the browser. It builds the default CORS origins of the RustFS console, it is the name that the Host checks of Superset and Airflow accept besides `localhost` (any other name gets a 400; an IP address always works), it is the name in the gateway's certificate and it builds the public URL of Airflow behind the gateway. Use the server's DNS name, or its LAN IP when there is no DNS, when the stack runs on another machine |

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
| Superset (profile `bi`) | 8088 (`SUPERSET_PORT`) | `BIND_ADDRESS`; **not published at all in gateway mode** | User `admin` and password (`SUPERSET_ADMIN_PASSWORD` in `.env`) |
| Airflow (profile `orchestration`) | 8085 (`AIRFLOW_PORT`) | `BIND_ADDRESS`; **not published at all in gateway mode** | User `admin` and password (`AIRFLOW_ADMIN_PASSWORD` in `.env`) |
| Gateway (profile `gateway`) | 8443, 8444, 8445, 8446, 8447 (`GATEWAY_PORT`, `GATEWAY_TRINO_PORT`, `GATEWAY_S3_PORT`, `GATEWAY_CONSOLE_PORT`, `GATEWAY_JUPYTER_PORT`) | `GATEWAY_BIND_ADDRESS` | TLS on every port; the gateway user, a bearer token or the service's own login, per route ([The gateway](#gateway)) |

Spark Connect has no authentication: whoever reaches it can run code with the workload's S3 key. That code runs in executors, which reach the Hive Metastore without authentication (full control of the catalog), receive the Spark RPC secret and have outbound internet access. The Spark UIs have no login either, and neither has Trino: whoever reaches it reads every table and writes the writable catalogs. That is why they never listen on `BIND_ADDRESS`; they reach the network only through the Caddy gateway, which authenticates every request.

Loopback protects against other computers, not against other users: `127.0.0.1` is per host, not per user, so any local account or process on the machine can reach these endpoints. Keep the stack on a host where you trust everyone who can log in.

PostgreSQL (5432), the Hive Metastore (9083), the Spark master RPC (7077), the master's REST submission server (6066, switched off), the worker UI (8081), the driver RPC and block manager (7078, 7079) and the application UI (4040) are never published at all. The same goes for the experimental Unity Catalog server (8080, profile `uc`): it has no login, so it is never published and the gateway never routes it ([Unity Catalog](../services/unity-catalog.md)).

`scripts/check-pins.sh` runs in CI and in `just init`, `just up`, `just config`, `just scale-on`, `just gateway-on`, `just gateway-off` and `just test`; a plain `docker compose up` does not run it, so run it yourself after any `.env` change if you start the stack that way. It refuses to continue when any of these holds:

- `LOCAL_BIND_ADDRESS` is not a loopback address (`127.0.0.0/8` or `::1`);
- a service that is not on the allow-list of natively authenticated services (RustFS, JupyterLab, Superset, Airflow) publishes a port on a non-loopback address, one of these services publishes on an address that is neither loopback nor `BIND_ADDRESS`, or any service publishes on all interfaces (`0.0.0.0` or `::`), which includes `BIND_ADDRESS=0.0.0.0` and `GATEWAY_BIND_ADDRESS=0.0.0.0`: use a specific address instead;
- `GATEWAY_BIND_ADDRESS` is a LAN address that differs from `BIND_ADDRESS` and a service other than `caddy` publishes on it (with the loopback defaults, every service publishes there, and that is fine), or `caddy` publishes anywhere else or on a port other than 8443 to 8447;
- a service publishes one of the never-published ports above;
- a service that must never be published publishes any port: the init one-shots, PostgreSQL, the Hive Metastore, the Spark workers, the pipeline runner, the Docker socket proxy, the engine-lab containers, the test containers (`tests`, `gateway-probe`) and `unity-catalog` (`NEVER_SERVICES` in `scripts/check-pins.sh`);
- the `gateway` profile is on without the gateway mode file in `COMPOSE_FILE`, or the reverse;
- Superset or Airflow trust forwarded headers outside the gateway mode, publish a port inside it, or trust any address other than the gateway's fixed one;
- `GATEWAY_PROXY_IP` is outside `GATEWAY_SUBNET` or inside `GATEWAY_IP_RANGE`, the `gateway` or `edge` network is not `internal`, or `caddy` has no CPU limit;
- `PUBLIC_HOST` is not a host name or an IP address (letters, digits, `.`, `-`, `_`; an IPv6 address in `[brackets]`; no space, port, brace or `*`), `GATEWAY_USER` has a character outside `[A-Za-z0-9._-]`, or `RUSTFS_CORS_ORIGINS` contains `*`. The Caddyfile reads `PUBLIC_HOST` and `GATEWAY_USER` as text, so the gateway container checks them again at start-up;
- with the gateway on, `SPARK_CONNECT_GATEWAY_TOKEN` is not at least 32 letters and digits (a `*` would act as a wildcard in the gateway's header match), or `GATEWAY_PASSWORD` has fewer than 24 characters. The generated values fit. The message names the variable and never prints the value;
- `DATA_DIR` resolves to `/`, a system directory, your home directory, the repository or a parent of it ([the list](../configuration/environment.md#data-on-the-host)), or the source of a bind mount (or the file of a `configs` or `secrets` entry) has a real path, symlinks followed, outside the repository and `DATA_DIR`, or is not written plainly (whitespace, a quote or a backslash in it, or a value on two lines);
- any service is privileged, has a `security_opt` entry other than `no-new-privileges:true`, lacks `cap_drop: ALL`, adds a capability, shares a host or another container's namespace (`pid`, `ipc`, `uts`, `userns_mode`, `cgroup`), has `devices`, `gpus`, device reservations or `sysctls`, adds the root group in `group_add`, or has a root `user:` (uid or gid, in any spelling), and every upstream image must set an explicit non-root `user:`. PostgreSQL (which starts as root and adds at most five capabilities) and the Docker socket proxy (root, to read the socket) are the only exceptions ([H15](../reference/compatibility.md#h15)). A root `HOST_UID` or `HOST_GID` is therefore refused as well: run `just init` as a regular user, or follow [the recovery](../configuration/environment.md#host-uid);
- `COMPOSE_PROJECT_NAME` is set to anything but `flumendata`;
- `unity-catalog` joins a network other than `cluster`.

It also prints a warning, without failing, when the gateway mode is on and `BIND_ADDRESS` is not loopback: JupyterLab and RustFS would then be served in plain HTTP on the LAN next to the TLS gateway.

## The gateway {#gateway}

The gateway is a Caddy container (`caddy`, profile `gateway`) that is the one entry from the network: TLS on every port, a login on everything, and the web UIs and Spark Connect behind it. It serves HTTPS only (no port 80, no redirect, no HTTP/3). Five host ports, all published on `GATEWAY_BIND_ADDRESS`:

| Port (default) | Variable | What is behind it |
|---|---|---|
| 8443 | `GATEWAY_PORT` | The UIs by path (`/spark/`, `/history/`, `/superset/`, `/airflow/`), a landing page at `/` and Spark Connect (gRPC) |
| 8444 | `GATEWAY_TRINO_PORT` | Trino: the web UI and the client protocol |
| 8445 | `GATEWAY_S3_PORT` | The RustFS S3 API |
| 8446 | `GATEWAY_CONSOLE_PORT` | The RustFS console |
| 8447 | `GATEWAY_JUPYTER_PORT` | JupyterLab, served at `/` |

Routing is by path wherever an application can live under one and sharing a browser origin with its neighbours is acceptable. Four services have their own port instead:

- **Trino.** Its client protocol (CLI, JDBC, Python) has no path prefix, and its web UI is built for the root of a host (its pages link to `/ui/assets/...`), so neither can live under `/trino/`.
- **The S3 API.** An S3 request is signed (SigV4) together with its host and path, so a prefix cannot be added or removed on the way.
- **The RustFS console.** This is a choice for origin separation, not a protocol limit. It is the administration console of the storage, so it keeps a browser origin of its own: a script in another UI cannot call it with your session. Its admin API is same-origin (the page calls `<origin>/rustfs/admin/v3`), a signed login through port 8446 works and a wrong secret is refused (the tests check both).
- **JupyterLab.** It runs arbitrary code and renders notebook output, so it has an origin of its own: under a path of port 8443, a script in a notebook could drive Superset or Airflow with your session there.

| Route | Login |
|---|---|
| `/spark/` (Spark master UI), `/history/` (History Server), Trino on 8444 | The gateway user: `GATEWAY_USER` (default `flumen`) and `GATEWAY_PASSWORD` of `.env`, as HTTP basic authentication |
| Spark Connect on 8443 | The bearer token `SPARK_CONNECT_GATEWAY_TOKEN` of `.env`; nothing else is accepted |
| `/superset/`, `/airflow/`, JupyterLab on 8447, S3 on 8445 and the console on 8446 | The service's own login: no second login in front of it |

`just init` generates `GATEWAY_PASSWORD` and `SPARK_CONNECT_GATEWAY_TOKEN` (random, in `.env`, never in the repository). To read one without printing the whole file: `sed -n 's/^GATEWAY_PASSWORD=//p' .env`.

### Turn it on {#gateway-on}

On the server:

```bash
just init
# edit .env: see the two lines below
just gateway-on
just up bi orchestration
just gateway-ca
just urls
```

1. `just init` adds the two gateway secrets to an existing `.env` and creates `$DATA_DIR/gateway` (mode 700), where the gateway keeps its certificate authority.
2. In `.env`, for a server on the LAN (keep `BIND_ADDRESS` and `LOCAL_BIND_ADDRESS` on loopback):

    ```bash
    GATEWAY_BIND_ADDRESS=192.168.1.20
    PUBLIC_HOST=server.example.lan
    ```

    `GATEWAY_BIND_ADDRESS` is the address the ports listen on. `PUBLIC_HOST` is the name people type, and the rule is that **clients type `PUBLIC_HOST`**: the certificate is issued for it, and Airflow's `base_url` is built from it. Only the login flow was tested through `localhost` with a different `PUBLIC_HOST`. Without a DNS name, set `PUBLIC_HOST` to the server's LAN address (`PUBLIC_HOST=192.168.1.20`): a browser sends no server name when it is given an IP address, and the gateway then serves the certificate of `PUBLIC_HOST`, which verifies against that address. When several computers use the gateway, give `PUBLIC_HOST` a name that all of them resolve (a line in each client's hosts file does when there is no DNS). The gateway does not rewrite the `Host` header, so Superset and Airflow see the name the browser used and accept only `localhost`, an IP address or `PUBLIC_HOST`. The certificate names `localhost` (the server itself), `PUBLIC_HOST` and `gateway` (the name the test probe uses). `127.0.0.1` is not a name of the certificate: on the server, type `localhost`. With the defaults, `https://localhost:8443/` works.
3. `just gateway-on` writes two lines into `.env`: `gateway` in `COMPOSE_PROFILES` and `COMPOSE_FILE=compose.yaml:compose/gateway-mode.yaml`. The second file is the gateway mode: Superset and Airflow stop publishing any port, even on loopback, and trust the forwarded client address from the gateway only. It starts nothing and is safe to repeat.
4. `just up bi orchestration` starts the stack (name the profiles you run; `just up` adds the profiles of `COMPOSE_PROFILES`, so `gateway` is included). `just up gateway` is refused when the mode is not on. Mind the memory on a 16 GB host: see [What to know](#gateway-limits).
5. `just gateway-ca` exports the root certificate to `$DATA_DIR/gateway/flumendata-root.crt` (`./data/gateway/flumendata-root.crt` by default) and prints its subject, expiry and SHA-256 fingerprint. It fails until the gateway has started once.
6. `just urls` prints the addresses for the current mode.

To go back: `just gateway-off` takes `gateway` out of `COMPOSE_PROFILES` (the other profiles stay) and deletes the `COMPOSE_FILE` line from `.env`, and it removes the `caddy` container, so nothing keeps listening on `GATEWAY_BIND_ADDRESS`. `just up` then recreates Superset and Airflow with their own ports. The certificate authority stays in `$DATA_DIR/gateway`, so turning the gateway on again keeps the same root. (`just down` also removes the container, and the authority stays.)

In gateway mode the applications that live under a path are served under it even on the host itself: Superset at `https://localhost:8443/superset/` and Airflow at `https://localhost:8443/airflow/`. JupyterLab is at `https://localhost:8447/` (its direct port, `http://localhost:8888/`, still works on `BIND_ADDRESS`). The old `/jupyter/` path of port 8443 answers 404.

### The addresses

With the defaults, `just urls` prints (the profiles you run decide which answer):

| Address | What |
|---|---|
| `https://<PUBLIC_HOST>:8443/` | The landing page with these links |
| `https://<PUBLIC_HOST>:8443/spark/` | Spark master UI (gateway user) |
| `https://<PUBLIC_HOST>:8443/history/` | Spark History Server (gateway user) |
| `https://<PUBLIC_HOST>:8447/` | JupyterLab (`JUPYTER_PASSWORD`) |
| `https://<PUBLIC_HOST>:8443/superset/` | Superset, profile `bi` (`admin`) |
| `https://<PUBLIC_HOST>:8443/airflow/` | Airflow, profile `orchestration` (`admin`) |
| `https://<PUBLIC_HOST>:8444/` | Trino, profiles `sql` or `bi` (gateway user) |
| `https://<PUBLIC_HOST>:8445/` | The S3 API |
| `https://<PUBLIC_HOST>:8446/rustfs/console/index.html` | The RustFS console |
| `sc://<PUBLIC_HOST>:8443/;use_ssl=true;token=<SPARK_CONNECT_GATEWAY_TOKEN>` | Spark Connect |

The root of the console port answers 403 (also on its own port 9001): the console starts at `/rustfs/console/index.html`. The task Execution API of Airflow (`/airflow/execution/`) is for the tasks that run inside the Airflow container and answers 404 through the gateway.

### Trust the root certificate {#gateway-ca}

The gateway's certificates are signed by its own certificate authority, so each client trusts its root once. Copy `flumendata-root.crt` (the public certificate; the private key never leaves the server) to the client, for example with `scp user@server:<repository>/data/gateway/flumendata-root.crt .` (the path `just gateway-ca` printed), and **compare its SHA-256 fingerprint with the one `just gateway-ca` printed on the server before you trust it**:

```bash
openssl x509 -in flumendata-root.crt -noout -fingerprint -sha256
```

On Windows without OpenSSL, `certutil -dump flumendata-root.crt` prints the same value as `Cert Hash(sha256)`. A root certificate that you trust can vouch for any site on that computer, so install it only on computers you control, and remove it when you no longer use the stack.

The same holds for the private key of that root, `$DATA_DIR/gateway/caddy/pki/authorities/local/root.key` on the server (owner only, mode 600): whoever has it can sign a certificate for any site, and every client that trusts the root will accept it. Keep `$DATA_DIR/gateway` out of unencrypted backups and copies. After `just clean --data`, or after you lose or leak the key, the gateway creates a new root at its next start: export it again with `just gateway-ca`, install it, and **remove the old root from every client**.

#### Windows {#trust-windows}

Run `certmgr.msc` (this user) or `certlm.msc` (all users, as administrator), open Trusted Root Certification Authorities, then Certificates, choose Action, All Tasks, Import, and select the file. From a terminal, for the current user: `certutil -user -addstore Root flumendata-root.crt` (Windows asks you to confirm). Edge and Chrome use this store.

#### macOS {#trust-macos}

Open the file (Keychain Access opens), add it to the `System` keychain, open it, expand Trust and set "When using this certificate" to Always Trust. From a terminal:

```bash
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain flumendata-root.crt
```

Safari and Chrome use the keychain.

#### Linux {#trust-linux}

Debian and Ubuntu:

```bash
sudo cp flumendata-root.crt /usr/local/share/ca-certificates/flumendata-root.crt
sudo update-ca-certificates
```

Fedora, RHEL and derivatives:

```bash
sudo cp flumendata-root.crt /etc/pki/ca-trust/source/anchors/flumendata-root.crt
sudo update-ca-trust
```

This covers `curl`, `wget` and most command-line tools. Chrome and Chromium on Linux read a per-user database instead: `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n flumendata -i flumendata-root.crt` (the `certutil` of the `libnss3-tools` package).

#### Firefox (any system) {#trust-firefox}

Firefox has its own store. Open Settings, Privacy and Security, Certificates, View Certificates, Authorities, Import, select the file and tick "Trust this CA to identify websites". On Windows and macOS you can instead set `security.enterprise_roots.enabled` to `true` in `about:config`, and Firefox uses the system store.

### Clients

Use `PUBLIC_HOST` (or `localhost` on the server itself) in every address below. `$ROOT` is the path of `flumendata-root.crt` on the client.

The environment variables below that name a certificate file (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`, `REQUESTS_CA_BUNDLE`, `SSL_CERT_FILE`, `AWS_CA_BUNDLE`) **replace** the default trust bundle of the program, they do not add to it. Set them in front of the one command that talks to the gateway, as the examples do, and do not `export` them in a general shell: with only the FlumenData root as bundle, HTTPS to PyPI, AWS and every other site fails. If you need both, point the variable at a file that holds the system CAs plus the root.

#### Spark Connect from Python

The client must match the server: `pyspark-client` equal to `SPARK_VERSION`, installed from the lockfile described in the [Quick Start](quickstart.md). gRPC does not read the operating system's store, so point it at the root certificate, and send the token over TLS:

```bash
export SPARK_CONNECT_GATEWAY_TOKEN=...   # the value in the server's .env
GRPC_DEFAULT_SSL_ROOTS_FILE_PATH=$ROOT python connect.py
```

```python
import os
from pyspark.sql import SparkSession

url = f"sc://server.example.lan:8443/;use_ssl=true;token={os.environ['SPARK_CONNECT_GATEWAY_TOKEN']}"
spark = SparkSession.builder.remote(url).getOrCreate()
spark.range(5).show()
```

`use_ssl=true` is required: `pyspark-client` sends a token only over TLS, or to the host named exactly `localhost`, which is also why the token is checked at the gateway and not by the Spark server ([ADR-008](../adr/0008-remote-access.md)). Without the token, or with a wrong one, the gateway answers `UNAUTHENTICATED`. The gateway does not cut a long query. On the server itself, `sc://localhost:15002` still works with no token and no TLS, and containers on the Docker network keep `sc://spark-connect:15002`.

#### Python HTTP clients, boto3 and the AWS CLI

```bash
REQUESTS_CA_BUNDLE=$ROOT python your_script.py   # requests
SSL_CERT_FILE=$ROOT python your_script.py        # Python's ssl module and urllib
AWS_CA_BUNDLE=$ROOT aws --endpoint-url https://server.example.lan:8445 s3 ls   # the AWS CLI (boto3 reads the same variable)
```

Or pass the path where the library takes it (`verify=` in `requests` and `boto3`). With the S3 API on port 8445 and the workload key of `.env` (`S3_ACCESS_KEY`, `S3_SECRET_KEY`; it reaches the buckets of `S3_BUCKETS` only):

```python
import boto3
from botocore.config import Config

s3 = boto3.client(
    "s3",
    endpoint_url="https://server.example.lan:8445",
    aws_access_key_id="...",
    aws_secret_access_key="...",
    region_name="us-east-1",
    config=Config(s3={"addressing_style": "path"}),
    verify="/path/to/flumendata-root.crt",
)
print(s3.list_objects_v2(Bucket="lakehouse", MaxKeys=5).get("KeyCount"))
```

The same endpoint serves any S3 client (the AWS CLI with `--endpoint-url https://server.example.lan:8445`, `rclone`, DBeaver's S3 drivers, and so on): path-style addressing, region `us-east-1`, and the root certificate as the CA bundle of that client.

#### Java and JDBC: a truststore

Java does not read the operating system's store. Make a truststore from the root certificate once:

```bash
keytool -importcert -alias flumendata -file flumendata-root.crt -keystore flumendata-truststore.p12 -storetype PKCS12 -storepass changeit -noprompt
```

`changeit` is only the file's password (the file holds a public certificate). Then pass it to the Java tool, either as JVM options (`-Djavax.net.ssl.trustStore=/path/flumendata-truststore.p12 -Djavax.net.ssl.trustStorePassword=changeit`) or as driver properties, as below.

#### Trino: CLI, JDBC and DBeaver

Trino accepts passwords only over TLS, which is why the gateway exists for it. Every query runs as the gateway user (`GATEWAY_USER`): the gateway sets the Trino user itself and a client cannot choose another one, so the rules of `conf/trino/rules.json` apply to that user.

```bash
trino --server https://server.example.lan:8444 --user flumen --password \
  --truststore-path flumendata-truststore.p12 --truststore-password changeit --truststore-type PKCS12 \
  --catalog delta
```

The CLI asks for the password (`GATEWAY_PASSWORD`). The JDBC URL is:

```text
jdbc:trino://server.example.lan:8444/delta?SSL=true&SSLTrustStorePath=/path/flumendata-truststore.p12&SSLTrustStorePassword=changeit&SSLTrustStoreType=PKCS12
```

with the user `flumen` and the gateway password as the connection's user and password. In DBeaver, add a Trino connection with that host, port 8444 and credentials, and set the same four `SSL...` properties under Driver properties (DBeaver runs its own Java, so the system store does not help). From Python, `trino.dbapi.connect(host=..., port=8444, http_scheme="https", verify=<root>, auth=trino.auth.BasicAuthentication(user, password))`.

#### The RustFS console and the other pages

Open `https://server.example.lan:8446/rustfs/console/index.html` and sign in with `RUSTFS_ROOT_USER` and `RUSTFS_ROOT_PASSWORD`. The console only accepts browser requests from the origins of its CORS setting. In gateway mode, while `RUSTFS_CORS_ORIGINS` is unset, that is `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>` and `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`. If you set `RUSTFS_CORS_ORIGINS` yourself, list the gateway origin too (`https://server.example.lan:8446`), or the sign-in on port 8446 stops working. The tests sign in through port 8446 with a SigV4-signed request, the same call the console makes after the login form.

For `/spark/` and `/history/` the browser asks for the gateway user. Superset, Airflow and JupyterLab show their own login (`admin` with `SUPERSET_ADMIN_PASSWORD` or `AIRFLOW_ADMIN_PASSWORD`; JupyterLab with `JUPYTER_PASSWORD`).

### Your own certificate {#gateway-own-cert}

To use a certificate that your clients already trust (a company CA, for example), put the full chain in `$DATA_DIR/gateway/own-tls/cert.pem` and the key in `$DATA_DIR/gateway/own-tls/key.pem`, set `GATEWAY_OWN_CERT=1` in `.env` and run `just up`. The gateway refuses to start when either file is missing. The certificate must name `PUBLIC_HOST`. Clients then need no root installation, and `just gateway-ca` does not apply.

- **Keep a copy of both files outside `DATA_DIR`.** `$DATA_DIR/gateway` is deleted by `just clean --data`, together with the certificate authority.
- **`just test` in this mode is untested.** The test probe reaches the gateway by the names `gateway` and `localhost` and reads the CA that signed your certificate from `$DATA_DIR/gateway/own-tls/ca.pem`, so the certificate must also name `gateway` and `localhost` for `just test` to pass. Own-certificate mode itself was validated only by the configuration check (`just lint gateway`), not by a live run.

### What to know {#gateway-limits}

- **Passwords on the gateway have no lockout, and a wrong password costs CPU.** The gateway user's basic authentication has no login throttle (Caddy has none); it relies on the long random `GATEWAY_PASSWORD`. Every wrong password sent to `/spark/`, `/history/` or Trino costs one bcrypt check (cost 10, cheaper than Caddy's default of 14, which a 192-bit random password does not need). The `caddy` container is limited to `GATEWAY_CPUS` CPUs (default 1), so a flood of wrong passwords from the LAN slows the gateway itself and nothing else: in a measurement with 600 wrong passwords, 60 at a time, the gateway sat at its quota and answered `/healthz` in about 1.5 s instead of 4 ms, and the other containers stayed idle. Superset and Airflow keep their own throttles, which see the real client address.
- **JupyterLab has no login throttle.** Anyone who reaches port 8447 can try passwords without limit. Keep `JUPYTER_PASSWORD` random (the generated one) or a long passphrase: `just jupyter-password` requires at least 16 characters.
- **The Docker network is as trusted as before.** A container on the Docker client network still reaches Spark Connect, Trino and the metastore directly, with no token and with any Trino user name. The gateway protects what comes from the network, not what runs next to the stack.
- **Superset, Airflow and the Spark UIs share one browser origin** (`https://<PUBLIC_HOST>:8443`). A script that runs in one of them can act with your session in the others: a stored XSS in a Spark UI page, for instance, could call Superset or Airflow as you. JupyterLab (8447), Trino (8444) and the RustFS console (8446) have origins of their own for that reason. Note that browsers keep cookies per host name, not per port, so the JupyterLab cookie (`Path=/`) is also sent to the other ports of the same host, and the cookies of Superset and Airflow are sent to port 8447 (the gateway answers 404 there for `/superset*` and `/airflow*`, so they never reach JupyterLab): what keeps the origins apart is the browser's same-origin policy and JupyterLab's own `Origin` check, not the cookie jar. Do not open untrusted pages in the browser session where you are signed in.
- **Spark UI links.** In gateway mode `spark.ui.reverseProxyUrl=/spark` is set on the master, the workers and the Spark Connect driver, so the links of the UIs (workers, applications, assets) stay under `/spark/` for whatever name you typed. They are relative to `/spark`, which only the gateway serves: the master UI reached directly (loopback port 8080) or through an SSH tunnel renders without styles and its links answer 404. Use the gateway address for the Spark UIs in this mode. The History Server is served under `/history/` and does not use this setting.
- **Several services on a 16 GB host.** Core + `bi` + `orchestration` adds up to about 17.6 GiB of limits with the gateway (limits are caps; the plan recommends `bi` or `orchestration` on a 16 GB host, not both). The `caddy` container is small (limit 128 MB). On 16 GB, start one of the profiles at a time.
- **Port 443** is possible (`GATEWAY_PORT=443` changes only the host side), but it was not tested; the default is 8443.
- **Changing `PUBLIC_HOST` or the ports** recreates Caddy, Airflow and RustFS at the next `just up`.
- **A subnet clash.** The gateway, Superset and Airflow share a private network. Its defaults are `GATEWAY_SUBNET=172.30.254.0/24`, `GATEWAY_IP_RANGE=172.30.254.128/25` (the addresses Docker hands out to Superset and Airflow) and `GATEWAY_PROXY_IP=172.30.254.2` (the fixed address of the gateway, the one address that Superset and Airflow trust). If the subnet collides with a network of yours, set all three in `.env` together: `GATEWAY_PROXY_IP` inside the new subnet and outside the new range. `check-pins.sh` refuses any other combination.
- **The access log and the client address.** Caddy records the address of the TCP connection and writes it in `X-Forwarded-For`; the headers a client could send to claim another address (`Forwarded`, `X-Real-Ip` and the others) are removed. A client on the Docker network can still claim any address when it talks to a service directly.
- **Plain HTTP next to the gateway.** If `BIND_ADDRESS` is a LAN address while the gateway is on, JupyterLab and RustFS are still served in plain HTTP there; `just gateway-on` and `just up` print a warning. Keep `BIND_ADDRESS` on loopback.
- **Caddy image findings.** The scan of the Caddy image has high-severity findings, mostly in Go's standard library, and no fixed Caddy release exists yet. They are accepted until the expiry date in the table, each with its reachability note, under condition H14 of the [accepted findings](../reference/compatibility.md#accepted-trivy-findings-in-the-built-images). CI scans the image on every run, and task 5.4 re-checks for a fixed release before the release.

## An SSH tunnel to the server {#ssh-tunnel}

Without the gateway, or as an alternative to it, the way in from another computer is an SSH tunnel: it carries the ports you ask for through an encrypted connection and the stack keeps listening on loopback. It needs no certificate and no gateway mode; it works with Superset and Airflow on their own ports (in gateway mode they have none, so use the gateway there). Run this on your computer, with the default ports:

```bash
ssh -N -L 127.0.0.1:15002:127.0.0.1:15002 -L 127.0.0.1:8080:127.0.0.1:8080 -L 127.0.0.1:18080:127.0.0.1:18080 -L 127.0.0.1:8888:127.0.0.1:8888 user@server
```

While it runs, `sc://localhost:15002` reaches Spark Connect (see the [Quick Start](quickstart.md)), `http://localhost:8080` the master UI (outside gateway mode), `http://localhost:18080` the History Server and `http://localhost:8888` JupyterLab (sign in with `JUPYTER_PASSWORD`), as if the stack were local. `-N` opens no shell; stop the tunnel with Ctrl+C. The leading `127.0.0.1:` makes the tunnel listen on your computer's loopback only (without it, SSH may listen on every interface of your computer, and anyone on your network could use the tunnel). If you changed a port variable in the server's `.env`, use that value after the last colon; the number after the first `127.0.0.1:` is the port on your computer and may be anything that is free. JupyterLab is at `http://localhost:8888/` in gateway mode too (its direct port does not change).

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

Keep the console on port 9001 on your computer. The console only accepts browser requests from the origin in its CORS setting, which defaults to `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, that is `http://localhost:9001` with the defaults. If you use another local port, set `RUSTFS_CORS_ORIGINS` in the server's `.env` to the origin you really type, for example `RUSTFS_CORS_ORIGINS=http://localhost:19001`, then run `just up`. In gateway mode an explicit `RUSTFS_CORS_ORIGINS` replaces the default list, which includes the gateway origin: add `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>` to it (comma-separated), or the console on port 8446 stops working.

## Publishing RustFS, JupyterLab, Superset and Airflow on the LAN in plain HTTP {#lan}

RustFS, JupyterLab, Superset and Airflow have their own authentication, so `BIND_ADDRESS` can publish them on the network without the gateway. It publishes all of them together (Superset only when the `bi` profile is up, Airflow only when `orchestration` is); there is no separate switch for one of them. This does not work in gateway mode, where Superset and Airflow publish no port: use [the gateway](#gateway) for them. On the server, set the server's own LAN address and name in `.env`:

```bash
BIND_ADDRESS=192.168.1.20
PUBLIC_HOST=storage.example.lan
```

Then run `just up`, or `just up bi` if you use Superset and `just up orchestration` if you use Airflow (a plain `just up` does not touch them). The console is at `http://storage.example.lan:9001`, because its CORS origin follows `PUBLIC_HOST`, JupyterLab at `http://storage.example.lan:8888`, Superset at `http://storage.example.lan:8088` and Airflow at `http://storage.example.lan:8085` (their Host checks accept that name because it is `PUBLIC_HOST`; by IP address they work too); to allow several console names, list them (comma-separated) in `RUSTFS_CORS_ORIGINS`. **The traffic is plain HTTP:** the RustFS root password, the JupyterLab password and the Superset and Airflow passwords cross the LAN in clear at every sign-in (and so do the Superset and Airflow session cookies, the Airflow API tokens and the queries you run), the JupyterLab session cookie and everything you type in a notebook or terminal are readable by anyone on the path (a notebook can run any code as the container user), and all S3 data is unencrypted. The gateway (TLS on every port) or the SSH tunnel above is the recommended way, even on a LAN; publish them this way only on a network you fully trust. The Spark endpoints stay on loopback whatever you set here.

## Notes per host

### WSL2 {#wsl2}

- From Windows on the same PC, the ports are reachable as `localhost`: WSL2 forwards the distro's loopback ports to Windows by default (`localhostForwarding` in `.wslconfig`). Nothing else is needed for a browser or a client on that PC, including the gateway: `https://localhost:8443/`.
- For the browser and the clients on Windows to trust the gateway, import `flumendata-root.crt` into the **Windows** store (see [Windows](#trust-windows) above). The file is on the Linux side; Windows reaches it at `\\wsl.localhost\<distro>\home\<user>\FlumenData\data\gateway\flumendata-root.crt` (or copy it with `cp` to a Windows folder such as `/mnt/c/Users/<user>/`). A WSL distro trusts it only when you also install it inside the distro ([Linux](#trust-linux)).
- Another computer on the network cannot reach a WSL2 stack in the default NAT mode, and `GATEWAY_BIND_ADDRESS` or `BIND_ADDRESS` would be an address inside the WSL virtual network, not your PC's. For access from other machines, run FlumenData on a Linux server and use the gateway or the tunnel above, or read Microsoft's [WSL networking guide](https://learn.microsoft.com/windows/wsl/networking) about mirrored mode and the Windows firewall rules it needs.
- If `http://localhost:9001` or `https://localhost:8443/` does not open from Windows, check that the stack is healthy (`just health`) and that `localhostForwarding` has not been turned off in `.wslconfig`; then run `wsl --shutdown` and start the distro again.

### Bare-metal Linux

Nothing is specific to this host type. Use `localhost` on the machine itself (with the gateway on, `https://localhost:8443/` after you trust the root on that machine), or the server procedure above when you reach it from another computer.

### Headless server on the LAN

The recommended setup is the gateway: `GATEWAY_BIND_ADDRESS` set to the server's LAN address, `BIND_ADDRESS` and `LOCAL_BIND_ADDRESS` on loopback, and the root certificate installed on each client. Or keep everything on loopback and use the SSH tunnels above. Commands for the stack run in an SSH session on the server (see [Installation](installation.md)). When you reach the server from several computers, give `PUBLIC_HOST` a name they all resolve, or the server's LAN address when there is no DNS.

## Next steps {#next-steps}

- [Architecture](architecture.md): the networks and what each service exposes.
- [RustFS](../services/rustfs.md): ports, credentials and the CORS setting.
- [Environment Variables](../configuration/environment.md): every variable of `.env`, including the gateway's.
