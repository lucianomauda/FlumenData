# ADR-008: Remote access

| | |
|---|---|
| Status | Accepted — bind addresses implemented in task 1.1; the gateway implemented in task 5.1 (amended 2026-12-20) |
| Date | 2026-12-11 (binding split decided on 2026-12-11, wave A of phase 1; gateway decisions G1 to G4 and G1a on 2026-12-20, phase 5) |
| Tasks | 1.1 (variables and guard), 1.6 (networks and Spark authentication), 1.9 (SSH tunnel documentation), 5.1 (Caddy gateway) |

## Context

A headless server on the LAN is a first-class host (goal 4 of the plan), so users will reach the stack from another computer. But several endpoints have no authentication of their own: the Spark master UI, the History Server, Spark Connect and, in phase 2, Trino. An unauthenticated Spark Connect port on the LAN would let any device run code with the workload's S3 credentials. One variable that opens "all ports" is therefore the wrong design.

## Decision

1. **Four variables, in `.env`.** Phase 1 had three; the gateway added `GATEWAY_BIND_ADDRESS`.

    | Variable | Default | Used by |
    |---|---|---|
    | `BIND_ADDRESS` | `127.0.0.1` | Services with their own authentication (RustFS API and console, JupyterLab, Superset, Airflow). Plain HTTP |
    | `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Endpoints without authentication: Spark master UI, Spark Connect, History Server, Trino. It must stay on loopback |
    | `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | The Caddy gateway and nothing else: the one service that is meant for the LAN, because it has TLS and a login on everything. It is separate from `BIND_ADDRESS` so that serving the gateway on the network does not publish the plain-HTTP ports of RustFS and JupyterLab with it |
    | `PUBLIC_HOST` | `localhost` | The name that the user types in the browser. It composes the CORS origins of the console, the gateway's certificate and the public URL of Airflow |

2. **Nothing without authentication reaches the LAN directly.** The endpoints without authentication stay on loopback and are reached from another machine in one of two ways:
    - **An SSH tunnel** to the server. See the [remote access guide](../getting-started/remote-access.md#ssh-tunnel).
    - **The Caddy gateway** (profile `gateway`, task 5.1), which publishes on `GATEWAY_BIND_ADDRESS`, adds TLS, authenticates every route and routes the UIs and the Spark Connect gRPC traffic. Setting `BIND_ADDRESS` to a LAN address (plain HTTP, for the services that have a login) remains possible and is not recommended; `scripts/check-pins.sh` warns when the gateway mode is on and `BIND_ADDRESS` is not loopback.
3. **The rule is enforced, not only documented.** `scripts/check-pins.sh` fails when `LOCAL_BIND_ADDRESS` is not a loopback address, when CORS origins contain `*`, and, on the configuration Compose actually resolves, when a service outside the list of natively authenticated services publishes a port on a non-loopback address. It also refuses a guarded key defined twice in `.env` and any publication of the never-published ports (PostgreSQL 5432, Hive Metastore 9083, Spark RPC and worker ports). The guard reads `.env` the way Compose does, so `export KEY=`, `KEY: value`, a BOM or a trailing definition cannot bypass it. For the gateway it also checks:
    - `caddy` publishes only on `GATEWAY_BIND_ADDRESS` and only the ports 8443 to 8447, and when `GATEWAY_BIND_ADDRESS` is a LAN address that differs from `BIND_ADDRESS`, no other service publishes on it;
    - `caddy` is not root, has a read-only root filesystem, `cap_drop: ALL` and a CPU limit;
    - the gateway profile and its mode file come together;
    - the proxy trust of Superset and Airflow is on if and only if the mode is on, with the gateway's fixed address and never `*`, and neither application publishes a port in the mode;
    - `GATEWAY_PROXY_IP` is inside `GATEWAY_SUBNET` and outside `GATEWAY_IP_RANGE`, and the networks `gateway` and `edge` are internal and have only their members.
4. **Defence in depth inside the stack.**
    - Two networks for the stack: `default` for clients and `cluster` for the engine. Only Spark Connect is a Spark role on both; the metastore and Spark RPC are on `cluster` only. The gateway adds two more, `gateway` and `edge`, both internal.
    - `spark.authenticate` with a random secret (`SPARK_AUTH_SECRET`) protects Spark's own RPC.
    - The master's REST submission server is off, because it would accept applications without authentication.
    - The master UI reverse-proxies worker and application UIs, so they need no published port, and mutating UI endpoints are off.
5. **The gateway, as built (decisions G1 to G4 and G1a of 2026-12-20).**
    - **G1: routing by path.** One HTTPS port (`GATEWAY_PORT`, 8443) serves `/spark/`, `/history/`, `/superset/` and `/airflow/`, a landing page at `/` and Spark Connect, so clients need no new DNS name. Four services have a port of their own:
        - **Trino** (8444): its client protocol has no path prefix and its web UI is built for the root of a host (`href="/ui/assets/..."`). This is a protocol constraint.
        - **The S3 API** (8445): SigV4 signs the host and the path of the request, so a prefix cannot be added or removed on the way. This is a protocol constraint.
        - **The RustFS console** (8446): a choice for origin separation, not a protocol constraint. It is the administration console of the storage, so it keeps an origin of its own. Evidence from the code: its admin API is same-origin (the page calls `<origin>/rustfs/admin/v3`, signed with SigV4 by the keys typed at the login), a signed login through 8446 works and a wrong secret is refused (`tests/test_15_gateway.py`). Under G1 an application gets its own port only with evidence; here the evidence is that the console works on its own port, and the reason for the port is the origin.
        - **JupyterLab** (8447, G1a, the owner's decision of 2026-12-20): it runs arbitrary code and renders notebook output, so it is served at `/` of a port of its own. Under a path of 8443 a script in a notebook could drive Superset and Airflow with the session of the same origin. `/jupyter*` on 8443 answers 404, and 8447 answers 404 for `/superset*` and `/airflow*` (their cookies are sent to every port of the host).
    - **G2: TLS from Caddy's internal CA.** Every port serves TLS, and nothing listens on port 80 or HTTP/3. The root certificate is exported with `just gateway-ca`, with its SHA-256 fingerprint, and each client trusts it once. The CA lives in `$DATA_DIR/gateway` (mode 700), so the root survives restarts. `GATEWAY_OWN_CERT=1` uses the owner's own `cert.pem` and `key.pem` instead. Trino accepts passwords only over TLS, which is the reason for TLS everywhere.
    - **G3: Superset and Airflow publish no port in gateway mode.** The mode is the profile `gateway` plus the second compose file `compose/gateway-mode.yaml` in `COMPOSE_FILE`, both written by `just gateway-on`; an override file is needed because a profile cannot remove a `ports:` entry (see [ADR-005](0005-compose-include-profiles.md)). Proxy-header trust is on only in this mode. It is a **fixed-address trust**: the `gateway` network has a fixed subnet (`GATEWAY_SUBNET`, default 172.30.254.0/24, defined in `compose.yaml`), a dynamic range that excludes Caddy's address (`GATEWAY_IP_RANGE`, default 172.30.254.128/25) and Caddy has a fixed address in it (`GATEWAY_PROXY_IP`, default `.2`), which no other container can take. Superset and Airflow start after Caddy. Caddy reaches Superset and Airflow through the aliases `superset-gw` and `airflow-gw`, which exist on that network only, so its source address is always the fixed one. Caddy sets `X-Forwarded-For` to the TCP peer address and discards any value a client sent. Superset trusts the forwarded headers from that address only (a custom `ProxyFix` limited to `SUPERSET_PROXY_TRUSTED_ADDR`), and Airflow runs with `--proxy-headers` and `FORWARDED_ALLOW_IPS` set to that address, never `*`. A container on the client network that talks to them directly cannot forge a client address, and the login throttles see the real client (tested with a forged `X-Forwarded-For`).
    - **G4: the Spark Connect token is checked at the gateway.** Caddy terminates TLS, accepts only `Authorization: Bearer <SPARK_CONNECT_GATEWAY_TOKEN>` (generated by `scripts/gen-secrets.sh`), removes the header and proxies h2c to `spark-connect:15002` without buffering, so a long query is not cut. Any other request gets the gRPC status 16 (`UNAUTHENTICATED`). The client URL is `sc://<host>:8443/;use_ssl=true;token=<token>`. The token is not checked by the Spark server (`spark.connect.authenticate.token`, `SPARK_CONNECT_AUTHENTICATE_TOKEN`) because `pyspark-client` sends a token only over TLS or to the host named exactly `localhost` (Spark 4.3.0, `python/pyspark/sql/connect/client/core.py`: the channel is secure when `use_ssl` is set or a token is given, and a token over plain text goes only to `localhost`), so a token on the server would force TLS on every client inside the Docker network (JupyterLab, Airflow, the benchmark runner).
    - **The `Host` header is not rewritten.** The plan row of 5.1 had the gateway send a `Host` equal to `PUBLIC_HOST`. That was not done: the strict referer check of Flask-WTF (the login forms of Superset and Airflow) compares the host of the `Referer` with the request's own, and JupyterLab compares the `Origin` of a websocket with it, so the application must see the name the browser used. The applications' own Host guards (`conf/superset/superset_config.py`, `conf/airflow/flumendata_auth.py`) accept `localhost`, IP addresses and `PUBLIC_HOST`. The consequence is the rule that **clients type `PUBLIC_HOST`**: a DNS name, or the server's LAN address when there is no DNS (then `PUBLIC_HOST` is that address, and `default_sni` serves its certificate to a client that sends no server name), or `localhost` on the server. The certificate names `localhost`, `gateway` (the test probe's name) and `PUBLIC_HOST`; `127.0.0.1` is not a supported name. A second certificate name (the earlier `GATEWAY_EXTRA_NAME`) was removed.
    - **Headers a client could use to claim an address or a scheme are stripped.** Besides replacing `X-Forwarded-For`, `-Proto` and `-Host`, the gateway removes `Forwarded`, `X-Forwarded-Port`, `-Server`, `-Prefix`, `-Ssl`, `X-Real-Ip` and `X-Scheme`. Trino honours `Forwarded` (`http-server.process-forwarded=true`) and Tornado `X-Real-Ip` and `X-Scheme`, so without this a LAN client could choose the address Trino records. The `JUPYTER_TRUST_XHEADERS` setting that an earlier draft added to JupyterLab is gone: with its own port JupyterLab needs none.
    - **Trino has a forced identity.** Trino believes the `X-Trino-User` header. After the basic authentication, Caddy sets that header to the gateway user (`GATEWAY_USER`) and removes `X-Trino-Original-User`, `X-Trino-Extra-Credential` and `Authorization`, so a LAN client cannot act as another Trino user and the access rules of `conf/trino/rules.json` apply to the gateway user (tested: a client that claims `superset` or `admin` runs as the gateway user). `http-server.process-forwarded=true` makes the `nextUri` of a query point back at the gateway.
    - **The Spark UIs share one setting.** `spark.ui.reverseProxyUrl` must be identical on every master, worker and driver, so gateway mode sets `SPARK_UI_REVERSE_PROXY_URL=/spark` on the master, both workers and the Spark Connect driver (`images/spark/entrypoint.sh` appends it to the temporary `spark-defaults.conf`). The relative form works for every name a client typed. The consequence is that the UI is written for the gateway: reached directly on port 8080 or through an SSH tunnel, the master UI renders without styles and its links answer 404. The History Server is served under `/history/` through `X-Forwarded-Context` and does not use this setting. Probe tests open the master page, every worker page and the jobs page of the Spark Connect application through `/spark/` and check that no link leaves it.
    - **The task Execution API is not routed.** `/airflow/execution/*` answers 404: it is for the tasks that run inside the Airflow container, and has no reason to face the LAN.
    - **Cookies are `Secure`.** Every cookie of Superset, Airflow, Trino, the console and JupyterLab gets `Secure` at the gateway.
    - **The internal Docker network is unchanged.** A client container on `default` still reaches Spark Connect and Trino directly, with no token and any Trino user name, and the metastore without authentication; Caddy joins `default`, `cluster`, `gateway` and `edge`, so it reaches every upstream. The gateway protects what comes from the network, not what runs next to the stack, which is the trust model of the other decisions (condition H11 of the [compatibility page](../reference/compatibility.md)).
    - **A wrong password costs CPU, and the cost is bounded.** The gateway hashes its password with bcrypt cost 10 (Caddy's default is 14) and the `caddy` container has a CPU limit (`GATEWAY_CPUS`, default 1, required by `check-pins.sh`).

## Alternatives considered

| Alternative | Why not |
|---|---|
| One variable that exposes every port | An unauthenticated Spark Connect or UI on the LAN is remote code execution with the S3 credentials |
| Publish everything on `0.0.0.0` and rely on a firewall | A host firewall is outside the repository, and the three host types do not share one |
| Add authentication to each Spark endpoint | Spark Connect and the UIs have no built-in login; a gateway adds it in one place |
| Only an SSH tunnel, forever | Fine for one user. The gateway gives a browser-friendly entry with TLS for the LAN; the tunnel stays as the alternative |
| Serve the gateway on `BIND_ADDRESS` | It would publish the plain-HTTP ports of RustFS and JupyterLab on the same address. `GATEWAY_BIND_ADDRESS` lets the LAN reach only the TLS ports |
| Route by host name (`airflow.example.lan`, ...) | Needs one DNS name per application on every client and a certificate for each; paths need none |
| A port per application (own origins everywhere) | More ports to open and to remember. The owner chose paths for the UIs (G1) and a port of its own only for the code-running one, JupyterLab (G1a) |
| JupyterLab under `/jupyter/` on 8443 | It put the code a notebook runs in the same browser origin as Superset, Airflow and the Spark UIs. It was built and then replaced by port 8447 |
| A public CA certificate (ACME) | Needs a public DNS name and outbound access, which a homelab LAN server often lacks. The own-certificate slot covers a certificate the owner already has |
| The Spark Connect token on the Spark server | `pyspark-client` sends a token only over TLS or to `localhost`, so every internal client would need TLS |
| Rewrite `Host` to `PUBLIC_HOST` (the plan row) | Breaks the CSRF referer check of the Superset and Airflow forms and the websocket origin check of JupyterLab |
| Trust forwarded headers from any address (`*`, or `ENABLE_PROXY_FIX` as it is) | A container that reaches the application directly could forge the client address and reset the login throttle |

## Consequences

Positive:

- The default is safe: a fresh install exposes nothing beyond the host.
- The unsafe states are refused by `scripts/check-pins.sh`, which runs in CI and in `just up` (a plain `docker compose up` does not run it), not left to the reader of the docs.
- The same compose files serve the laptop, the bare-metal PC and the LAN server.
- One switch (`just gateway-on`, then the address in `.env`) serves the whole stack on the LAN over TLS with a login on every route, and `just gateway-off` undoes it.

Negative, and residual risks of the gateway:

- **Superset, Airflow and the Spark UIs share one browser origin** (`https://<PUBLIC_HOST>:8443`). A script in one of them can act with the user's session in the others: for example a stored XSS in a Spark UI page (job descriptions and SQL text are chosen by any Spark Connect client) could call Superset or Airflow as the signed-in user. JupyterLab (8447), Trino (8444) and the console (8446) have origins of their own, which is the point of G1a. This risk was accepted by the owner, not removed.
- **A separate port is a separate origin, not a separate cookie jar.** Browsers key cookies by host name, not by port (RFC 6265 section 8.5). JupyterLab's cookies (`Path=/`) are sent to the other ports of the host, including the Superset and Airflow upstreams on 8443, and the cookies of those applications are sent to 8447. What separates the origins is the same-origin policy and the `Origin` check of JupyterLab (tested: its API and kernel websocket refuse the origin of port 8443), plus the gateway's 404 for `/superset*` and `/airflow*` on 8447 so that those cookies never reach JupyterLab.
- **Wrong passwords cost CPU.** Basic authentication on the gateway has no login throttle (Caddy has none), so every wrong password sent to `/spark/`, `/history/` or Trino costs a bcrypt check. The cost is bounded by the CPU limit of `caddy`: in a measured flood (600 wrong passwords, 60 at a time) the container stayed at its quota, `/healthz` took about 1.5 s instead of 4 ms and the other containers were not affected. A rate limit would need a Caddy plugin, that is, another image.
- **JupyterLab has no login throttle** either, on 8447 or on 8888. Its password must stay random or a long passphrase (`just jupyter-password` requires 16 characters or more).
- **The client address is only as good as its source.** Caddy records the TCP peer and strips the headers that claim another address. A client that talks to Trino directly on the Docker network can still make Trino record any address, because that network keeps its trust model (condition H11).
- Each client must trust the gateway's root certificate once (or the owner supplies a certificate it already trusts). The private key of that root, in `$DATA_DIR/gateway`, can sign a certificate for any site on every client that trusts it: it stays out of unencrypted backups, and after `just clean --data` (which deletes it) or a lost key the old root is removed from every client.
- A user on another machine who does not use the gateway needs an SSH tunnel and a forward per port.
- RustFS has its own login, so with `BIND_ADDRESS` on the LAN it is reachable without the gateway, in plain HTTP. The console's CORS origins follow `PUBLIC_HOST`, so `PUBLIC_HOST` must be the name the browser uses; in gateway mode the default also includes the gateway's console origin, and an explicit `RUSTFS_CORS_ORIGINS` must list it.
- Publishing on `BIND_ADDRESS` is plain HTTP: the RustFS root password and all data cross the LAN in clear. The gateway or the SSH tunnel is the safer way.
- The Docker network keeps its trust model: a container next to the stack reaches Spark Connect, Trino and the metastore without credentials.
- In gateway mode Superset and Airflow have no port of their own, so every client, the host included, goes through the gateway (`https://localhost:8443/superset/`). The SSH tunnel of their own ports does not exist in that mode.
- The Spark UIs reached directly (port 8080, an SSH tunnel) are broken in gateway mode; use the gateway for them.
- Superset and Airflow run in two shapes: at `/` normally, and under a path in gateway mode (JupyterLab has one, at `/` on its own port). Both shapes run in CI on every push (the `core`, `bi` and `orchestration` entries and the `gateway` entry), and a bump of Superset, Airflow, JupyterLab or Caddy must pass the `gateway` entry.
- On WSL2, reaching the loopback ports from Windows depends on WSL's localhost forwarding or mirrored networking. That is a documentation note, not stack code.
- The Caddy image has vulnerability findings with no fixed release. They are accepted until the expiry date in the table, each with its reachability note, under condition H14 of the [accepted findings](../reference/compatibility.md#accepted-trivy-findings-in-the-built-images). CI scans the image on every run, and task 5.4 re-checks for a fixed release.

## Implementation

- `.env.example` and `scripts/gen-secrets.sh`: the four variables, the port variables, the gateway settings (`GATEWAY_CPUS`, `GATEWAY_SUBNET`, `GATEWAY_IP_RANGE`, `GATEWAY_PROXY_IP`, `GATEWAY_OWN_CERT`) and the secrets `GATEWAY_PASSWORD` and `SPARK_CONNECT_GATEWAY_TOKEN`.
- `compose/*.yaml`: `ports:` bound to `${BIND_ADDRESS:-127.0.0.1}`, `${LOCAL_BIND_ADDRESS:-127.0.0.1}` or `${GATEWAY_BIND_ADDRESS:-127.0.0.1}`; the networks, including `gateway` with its fixed subnet and `ip_range`, in `compose.yaml`.
- `compose/gateway.yaml` (the `caddy` service), `compose/gateway-mode.yaml` (the mode file), `conf/caddy/Caddyfile`, `conf/caddy/start.sh` (the password hash at start-up and the certificate source) and `conf/caddy/www/index.html` (the landing page).
- `justfile` and `scripts/gateway-mode.sh`: `gateway-on`, `gateway-off`, `gateway-ca`; `scripts/gateway-probe.sh` (the test probe run); `urls`.
- `scripts/check-pins.sh`, with its cases in `scripts/ci/test-check-pins.sh`; `scripts/ci/check-gateway.sh` (the lint check `gateway`: the Caddyfile validates, no port 80, no admin endpoint, no HTTP/3, the five TLS ports); `scripts/ci/check-gateway-live.sh` (the host port bindings in a running stack); `tests/test_15_gateway.py` (run by `just test` in a probe container that is on the `edge` network only, like a LAN computer); `tests/test_06_isolation.py` checks the network isolation of the test container.
- `conf/spark/spark-defaults.conf`: `spark.authenticate`, `spark.master.rest.enabled false`, `spark.ui.reverseProxy`, `spark.ui.killEnabled false`; `images/spark/entrypoint.sh`: `SPARK_UI_REVERSE_PROXY_URL`.
- `conf/trino/config.properties`: `http-server.process-forwarded=true`.

## References

- Spark security: <https://spark.apache.org/docs/latest/security.html>
- OpenSSH local port forwarding: <https://man.openbsd.org/ssh#L>
- Caddy `basic_auth`, reverse proxy and `tls internal`: <https://caddyserver.com/docs/>
- RFC 6265 (cookies), section 8.5: <https://datatracker.ietf.org/doc/html/rfc6265#section-8.5>
- [Plan, principle P5, section 3 and task 5.1](../roadmap/v2-plan.md)
- [ADR-005](0005-compose-include-profiles.md): the gateway mode file
