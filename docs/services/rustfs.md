# RustFS

RustFS is the S3-compatible object store of the lakehouse: it holds the Delta and Parquet files, the Spark event logs and anything else you put in a bucket. It replaces MinIO, which 1.x used ([ADR-001](../adr/0001-rustfs-object-storage.md)). The image is pinned by tag and digest as `RUSTFS_IMAGE` in `versions.env`; the version is on the [compatibility page](../reference/compatibility.md).

## Ports and exposure

| Port | What | Published on | Authentication |
|---|---|---|---|
| `9000` (`RUSTFS_API_PORT`) | S3 API | `BIND_ADDRESS` | Access key and secret |
| `9001` (`RUSTFS_CONSOLE_PORT`) | Web console | `BIND_ADDRESS` | Root account login |

Both ports have native authentication, so they follow `BIND_ADDRESS` (loopback by default). On a headless server, reach them from your workstation with an SSH tunnel, or set `BIND_ADDRESS` to the server's LAN address on a trusted network. Plain HTTP crosses the wire: the root password is sent in clear at every console sign-in and all S3 data is unencrypted, so an SSH tunnel is the safer default even on a LAN. With the gateway on (`just gateway-on`) the S3 API and the console are also reachable over TLS, on `https://<PUBLIC_HOST>:8445` and `https://<PUBLIC_HOST>:8446/rustfs/console/index.html`; the console keeps its own port because it has its own origin. See [Remote access](../getting-started/remote-access.md).

Inside the stack, services reach RustFS at `http://rustfs:9000` with path-style access. It sits on both networks: `default` for clients and `cluster` for the Hive Metastore and Spark.

## Credentials

There are two identities, and they never mix.

| Identity | Variables in `.env` | Used by | Can do |
|---|---|---|---|
| Root | `RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD` | You (console login) and the `storage-init` one-shot | Everything |
| Workload | `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Spark, the Hive Metastore, the tests and every later service | Read, write, delete and multipart upload of objects, and list the buckets of `S3_BUCKETS`, under the policy `flumen-workload`. No bucket creation or deletion, no administration |

Workloads never receive the root keys. To sign in to the console, open `http://localhost:9001` (replace `localhost` on a remote host) and use the root account:

```bash
sed -n 's/^RUSTFS_ROOT_USER=//p' .env
sed -n 's/^RUSTFS_ROOT_PASSWORD=//p' .env
```

These commands print the root password: avoid them while you share your screen.

Use the workload key for any S3 client of your own. For rotation, see [Environment variables](../configuration/environment.md).

## Buckets and storage-init

`S3_BUCKETS` in `.env` lists the buckets, four by default:

| Bucket | Holds |
|---|---|
| `lakehouse` | The warehouse (`s3a://lakehouse/warehouse`, where managed tables and databases without a `LOCATION` live) and any table you place there |
| `storage` | General-purpose files |
| `spark-events` | Spark event logs, read by the History Server |
| `bench` | Data of the benchmark lab (phase 4) |

`storage-init` is a one-shot that runs on every `just up` and is idempotent. Using the `rc` CLI bundled in the RustFS image and authenticating as root, it:

1. validates each bucket name and creates the missing buckets (existing ones are left alone);
2. writes the policy `flumen-workload`, limited to the buckets of `S3_BUCKETS`, replacing any earlier version of it;
3. creates the workload user if it does not exist, sets its secret to `S3_SECRET_KEY` and attaches the policy.

The services that need storage (the Hive Metastore, Spark Connect, the History Server) wait for it to finish with `condition: service_completed_successfully`. To add a bucket, append its name to `S3_BUCKETS` and run `just up`; removing a name does not delete the bucket or its data.

## Data on disk

Objects are stored under `$DATA_DIR/rustfs`, created by `just init` with mode 700. The container runs as the host user (`HOST_UID`, `HOST_GID`), so the files are yours and need no `sudo` to inspect or delete. The container's root filesystem is read-only. Keep `DATA_DIR` on the Linux filesystem, not under `/mnt/c` on WSL2. To back up the objects, stop the stack with `just down` and copy the directory. `just clean --data` deletes it.

## CORS and PUBLIC_HOST

The console and the API allow one origin, `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, so the console works when you reach it under the server's name. In gateway mode the default also allows `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`, but only while `RUSTFS_CORS_ORIGINS` is unset: once you set it, it replaces the default and must list every origin you use. Set `RUSTFS_CORS_ORIGINS` (comma-separated, never `*`) for other names. `scripts/check-pins.sh` rejects a wildcard and checks the resolved value. FTP, FTPS and WebDAV listeners are off, and the vendor's startup version check is disabled.

## Health and sizing

The healthcheck calls `/health/ready` on the container itself, which reports readiness of storage and IAM, not only that the process is up. The container has a 1 GiB limit (`RUSTFS_MEM_LIMIT`); raise it when a Spark worker gets more than 4 cores, because a RustFS short of memory stalls the reads for minutes before the kernel kills it ([Memory for the storage](../configuration/environment.md#storage-memory)). The whole budget is in the [plan](../roadmap/v2-plan.md).

## After changing the image

Delta 4.5 relies on RustFS refusing a second conditional create (`If-None-Match: *`) of the same key. After any change of `RUSTFS_IMAGE`, run `just test -k conditional` before you trust the stack with writes; see the [ADR-003 amendment](../adr/0003-spark-delta-connect.md#amendment-2026-12-15).

## Notes for S3 clients

Use path-style addressing and any region (`us-east-1` works). A client that tries to create the bucket on its first write (rclone, for example) must be told not to, because the workload key cannot create buckets: for rclone, `no_check_bucket=true`.
