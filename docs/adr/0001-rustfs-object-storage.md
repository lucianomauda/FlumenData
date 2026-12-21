# ADR-001: RustFS as object storage

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-11 |
| Tasks | 1.2 (storage), 1.9 (migration from MinIO) |

## Context

FlumenData 1.x stored its lakehouse in MinIO. In 2026 the MinIO Community edition was archived and its images were removed from Docker Hub, so a fresh `docker pull` of the 1.x stack no longer works and no further fixes will arrive. The lakehouse needs an S3-compatible store with a path-style API, multipart upload, directory-style rename through S3A and a web console, running in one container on a 16 GB host.

## Decision

Use **RustFS** as the S3-compatible store of the core stack. It is the closest thing to a drop-in replacement for MinIO: same S3 API, a web console, Apache-2.0 license, generally available since September 2026.

The choice came with a go/no-go. Task 1.2 had to pass an S3A test (write, read, multipart upload, directory rename) from a Spark container using the **workload key**, not the root credentials. It passed in the cluster built in task 1.6, so SeaweedFS, the fallback, was not needed.

Three rules shape how RustFS is used:

- **Workloads never receive root credentials.** The one-shot `storage-init` creates the buckets and a least-privilege workload user and policy with the `rc` CLI bundled in the RustFS image. Spark, Hive Metastore and the tests use only the workload key.
- **Explicit, minimal exposure.** CORS origins are explicit (the image defaults to `*`), the FTP, FTPS and WebDAV listeners are disabled and the vendor update check is off.
- **Plain bind mount for data.** The container runs as the host user and stores its objects under `DATA_DIR`, so the files are owned by the host user and a stopped stack can be backed up by copying the directory.

## Alternatives considered

| Alternative | Why not |
|---|---|
| SeaweedFS | Kept as the fallback if the S3A go/no-go failed. It did not fail, so it was never needed |
| Garage | Listed in the plan as a candidate and not selected: RustFS offers the S3 API and a web console as a near drop-in for MinIO |
| Staying on MinIO | Its images are gone from Docker Hub, which breaks the reproducibility rule (ADR-006), and no fixes will arrive |

## Consequences

Positive:

- The S3 endpoint is a single container of about 112 MiB idle. Under load its memory grows with the Spark cores that read at once and with the size of the data: the first limit, 512 MB, was not enough for workers of 6 cores, so since 2026-12-15 it is 1 GB and configurable (`RUSTFS_MEM_LIMIT`).
- Credentials are separated: a leaked workload key cannot administer the store.
- The data lives in `DATA_DIR`, outside Docker volumes.

Negative:

- The bundled `rc` CLI is pre-1.0, so its commands can change between releases. **Every `RUSTFS_IMAGE` bump must re-test `storage-init`** (buckets, user, policy).
- The default image is the Alpine (musl) variant. A glibc variant exists if the musl build shows a problem.
- Existing 1.x data has to be copied from MinIO. The [upgrade guide](../getting-started/upgrade-from-1x.md) does this with rclone from the image pinned as `S3_CLI_IMAGE`.

## Implementation

- `compose/storage.yaml`: the `rustfs` service (read-only root filesystem, host uid, health check) and the `storage-init` one-shot.
- `.env.example` and `scripts/gen-secrets.sh`: root and workload credentials, generated at `just init`.
- `scripts/check-pins.sh`: refuses a `*` CORS origin and a non-loopback bind of services without authentication.
- `tests/test_01_storage.py`: S3 read and write with the workload key.
- `versions.env`: `RUSTFS_IMAGE`, `S3_CLI_IMAGE`. Versions and their constraints are in the [compatibility matrix](../reference/compatibility.md).

## References

- RustFS repository and documentation: <https://github.com/rustfs/rustfs>, <https://github.com/rustfs/docs.rustfs.com>
- [Plan, section 3 and task 1.2](../roadmap/v2-plan.md)
- [Compatibility matrix](../reference/compatibility.md)
