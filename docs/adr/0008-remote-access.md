# ADR-008: Remote access

| | |
|---|---|
| Status | Accepted — bind addresses implemented in task 1.1; the gateway arrives with task 5.1 |
| Date | 2026-12-11 (binding split decided on 2026-12-11, wave A of phase 1) |
| Tasks | 1.1 (variables and guard), 1.6 (networks and Spark authentication), 1.9 (SSH tunnel documentation), 5.1 (Caddy gateway) |

## Context

A headless server on the LAN is a first-class host (goal 4 of the plan), so users will reach the stack from another computer. But several endpoints have no authentication of their own: the Spark master UI, the History Server, Spark Connect and, in phase 2, Trino. An unauthenticated Spark Connect port on the LAN would let any device run code with the workload's S3 credentials. One variable that opens "all ports" is therefore the wrong design.

## Decision

1. **Three variables, in `.env`.**

    | Variable | Default | Used by |
    |---|---|---|
    | `BIND_ADDRESS` | `127.0.0.1` | Services with their own authentication (RustFS API and console, and later JupyterLab, Superset, Airflow) and the gateway |
    | `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Endpoints without authentication: Spark master UI, Spark Connect, History Server (and later Trino). It must stay on loopback |
    | `PUBLIC_HOST` | `localhost` | The name users type in the browser. It builds the console's CORS origins and the links of services that need an external URL |

2. **Nothing without authentication reaches the LAN directly.** Opening the stack to the LAN means setting `BIND_ADDRESS` (for the services that have a login). The unauthenticated endpoints stay on loopback and are reached from another machine in one of two ways:
    - **Before phase 5:** an SSH tunnel to the server. See the [remote access guide](../getting-started/remote-access.md).
    - **From phase 5:** an optional Caddy gateway (profile `gateway`) that publishes on `BIND_ADDRESS`, requires authentication, adds TLS, routes the UIs and proxies the Spark Connect gRPC traffic (task 5.1).
3. **The rule is enforced, not only documented.** `scripts/check-pins.sh` fails when `LOCAL_BIND_ADDRESS` is not a loopback address, when CORS origins contain `*`, and, on the configuration Compose actually resolves, when a service outside the list of natively authenticated services publishes a port on a non-loopback address. It also refuses a guarded key defined twice in `.env` and any publication of the never-published ports (PostgreSQL 5432, Hive Metastore 9083, Spark RPC and worker ports). The guard reads `.env` the way Compose does, so `export KEY=`, `KEY: value`, a BOM or a trailing definition cannot bypass it.
4. **Defence in depth inside the stack.**
    - Two networks: `default` for clients and `cluster` for the engine. Only Spark Connect is a Spark role on both; the metastore and Spark RPC are on `cluster` only.
    - `spark.authenticate` with a random secret (`SPARK_AUTH_SECRET`) protects Spark's own RPC.
    - The master's REST submission server is off, because it would accept applications without authentication.
    - The master UI reverse-proxies worker and application UIs, so they need no published port, and mutating UI endpoints are off.

## Alternatives considered

| Alternative | Why not |
|---|---|
| One variable that exposes every port | An unauthenticated Spark Connect or UI on the LAN is remote code execution with the S3 credentials |
| Publish everything on `0.0.0.0` and rely on a firewall | A host firewall is outside the repository, and the three host types do not share one |
| Add authentication to each Spark endpoint | Spark Connect and the UIs have no built-in login; a gateway adds it in one place |
| Only an SSH tunnel, forever | Fine for one user. The gateway gives a browser-friendly entry with TLS for the LAN, so it stays planned |

## Consequences

Positive:

- The default is safe: a fresh install exposes nothing beyond the host.
- The unsafe states are refused by `scripts/check-pins.sh`, which runs in CI and in `just up` (a plain `docker compose up` does not run it), not left to the reader of the docs.
- The same compose files serve the laptop, the bare-metal PC and the LAN server.

Negative:

- A user on another machine needs an SSH tunnel until the gateway exists, and a forward per port.
- RustFS has its own login, so with `BIND_ADDRESS` on the LAN it is reachable without the gateway. The console's CORS origins follow `PUBLIC_HOST`, so `PUBLIC_HOST` must be the name the browser uses.
- Publishing on the LAN is plain HTTP: the RustFS root password and all data cross the LAN in clear, so an SSH tunnel is the safer way until TLS (task 5.1).
- On WSL2, reaching the loopback ports from Windows depends on WSL's localhost forwarding or mirrored networking. That is a documentation note, not stack code.
- TLS, authentication and gRPC proxying for Spark Connect are not implemented yet (task 5.1).

## Implementation

- `.env.example` and `scripts/gen-secrets.sh`: the three variables, the port variables and the secrets.
- `compose/*.yaml`: `ports:` bound to `${BIND_ADDRESS:-127.0.0.1}` or `${LOCAL_BIND_ADDRESS:-127.0.0.1}`; the two networks in `compose.yaml`.
- `scripts/check-pins.sh`, with its cases in `scripts/ci/test-check-pins.sh`; `tests/test_06_isolation.py` checks the network isolation of the test container.
- `conf/spark/spark-defaults.conf`: `spark.authenticate`, `spark.master.rest.enabled false`, `spark.ui.reverseProxy`, `spark.ui.killEnabled false`.

## References

- Spark security: <https://spark.apache.org/docs/latest/security.html>
- OpenSSH local port forwarding: <https://man.openbsd.org/ssh#L>
- Caddy `basic_auth` and reverse proxy: <https://caddyserver.com/docs/>
- [Plan, principle P5, section 3 and task 5.1](../roadmap/v2-plan.md)
