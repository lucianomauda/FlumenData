# Testing and CI

Two kinds of checks protect the repository: **smoke tests** that exercise the running stack (`just test`), and **static and reproducibility checks** (lint, version pins, documentation parity, image builds, vulnerability scan) that need no stack. CI runs both on every push; everything it runs can be run locally with the same pinned tools.

## Smoke tests

The suite lives in `tests/` and runs with pytest inside a container, against the stack that is up. It checks what a user depends on, through the same entry points a user has: Spark Connect and the S3 API.

| Module | What it covers |
|---|---|
| `test_01_storage.py` | The S3 API with the workload key: put, get, ranges, listing and pagination, multipart upload and abort, copy; the key is least-privilege; the stack's buckets exist |
| `test_02_connect.py` | The Spark Connect session: client and server versions agree, the server runs the configuration the design depends on, Python workers match the client interpreter, DataFrame round trips, a clean error for invalid SQL |
| `test_03_delta.py` | Delta Lake: create, insert, update, delete, merge, time travel by version and timestamp, restore, schema enforcement and evolution, path-based tables, `OPTIMIZE`, `VACUUM`, properties and CTAS |
| `test_04_catalog.py` | The Hive Metastore through the Hive client shim: databases, partitions, views, statistics, rename, truncate, drop and re-create, with the metadata transformer off; plus three strict `xfail` tests that pin the [explicit-`LOCATION` limitation](../reference/known-limitations.md#explicit-location) |
| `test_05_cluster.py` | Executors and where they run: tasks run on every active worker, a shuffle across executors, S3 reads from executors, a Parquet overwrite |
| `test_06_isolation.py` | Network isolation seen from a client: Spark Connect and RustFS are reachable and nothing of the engine network is |
| `test_90_large_data.py` | Large payloads through the shared Connect driver: a 56 MB upload works, an upload above the limit is rejected cleanly, a 256 MB `toPandas()` and a million-row `collect()` |

Files run in name order, cheap checks first and the large module last, so a failure there cannot hide the other results. Two markers are defined in `tests/pytest.ini`:

- `large` marks the module that loads the shared driver; `-m "not large"` skips it.
- `scale` marks the test that needs the second worker; it is skipped unless `spark-worker-2` is running.

A healthy run on the core stack ends with everything passed except one skipped test (`scale`) and three `xfailed` tests. The `xfail` markers are **strict**: if the stack ever fixes the limitation, the test starts passing and the run fails until the marker (and the [known-limitations](../reference/known-limitations.md#explicit-location) entry) is removed. A single test may take up to 10 minutes before pytest gives up, because Spark waits for executors to start.

### Safety on a stack with your data

Every object a test creates lives in a database named `fdsmoke_<8 hex>` (at `s3a://lakehouse/fdsmoke/<run id>/` or in the warehouse) or under the S3 prefix `fdsmoke/<run id>/`, and teardown removes only those. Leftovers of a crashed earlier run are removed only when they match the strict name pattern, carry the marker database property `flumendata.smoke` and are over an hour old. Run it on an idle stack or with `-m "not large"` ([why](../reference/known-limitations.md#busy-stack-tests)).

### The tests container

`just test` builds the image `flumendata.local/tests:<SPARK_VERSION>` (locked client libraries only) and runs `docker compose --profile test run --rm --no-deps tests pytest ...`. The container is a one-shot that exists only while the tests run, and it is built to be a plain client:

- profile `test` (never started by `just up`, which refuses it), client network only, no published port, so the engine network is unreachable from it by construction;
- a non-root user (uid 10003), read-only root filesystem, a 256 MB `/tmp`, `cap_drop: ALL`, `no-new-privileges`, a 2 GiB limit;
- `tests/` mounted read-only, so editing a test needs no rebuild;
- the workload S3 key, never the root account; the server is `sc://spark-connect:15002`.

Run the container only through its Compose service `tests`, in one of three ways: `just test`; its Compose equivalent ([installation](../getting-started/installation.md), offline option 2); or the quickstart client exactly as written. Never add `-p`/`--service-ports`, `-v`/`--mount`, `--user`, `--cap-add`, `--privileged` or `--network` to `run`. An interactive session runs only your own code, which must not feed untrusted input to `sqlite3`, `infocmp` or Perl.

These conditions are hard condition **H7** of the [compatibility page](../reference/compatibility.md): the scanner's accepted findings for this image hold only while they are kept ([known limitations](../reference/known-limitations.md#tests-image-findings)).

### Running the tests

```bash
just up
just test
just test -m "not large"
just test -k delta
just test test_03_delta.py
```

Arguments go to pytest. `just test` reads which Spark workers are running and tells the suite to expect tasks on each; with `just up scale` it expects two. After pytest it runs `scripts/ci/check-hms-log.sh`, even when a test failed, because the log often explains the failure.

### The metastore log check

`scripts/ci/check-hms-log.sh [service...]` (default: `hive-metastore`) fails when the service's log since its container started contains `ClassNotFoundException` or `NoClassDefFoundError`. The Hive image removes the jars the metastore does not need, and a class that something still asks for shows up only when that code path runs, which the suite does. It also fails when the log has fewer than five lines, since an empty log proves nothing.

### Measuring memory

`scripts/ci/measure-memory.sh` reports per-service memory in MiB:

```bash
scripts/ci/measure-memory.sh snapshot
scripts/ci/measure-memory.sh run -- just test
```

`snapshot` is one reading (idle, once the stack settled). `run` samples every 2 seconds while the command runs and prints, for each service: idle, peak, the kernel's high-water mark (`cgroup`), swap, the limit, container restarts and OOM kills. A service whose peak is at or above 90% of its limit is flagged `NEAR LIMIT`, and restarts and OOM kills are listed under the table as `ATTENTION`. The exit status is the command's. The memory figures in the [plan](../roadmap/v2-plan.md) and in [Host setup](../getting-started/host-setup.md) come from it.

## Static checks

- **`scripts/check-pins.sh`** guards the single source of versions and secure defaults on every `just init`, `just up`, `just config` and `just test`. It fails when `.env` or the shell defines a key that `versions.env` owns, when an image of the resolved configuration is not pinned by digest, when `LOCAL_BIND_ADDRESS` is not loopback, when `PUBLIC_HOST` or the CORS origins contain `*`, and when the resolved configuration publishes a port wrongly (an unauthenticated service on a non-loopback address, or any of PostgreSQL, the metastore or the Spark RPC ports at all). It prints keys and verdicts, never values.
- **`scripts/check-bilingual.py [root]`** checks that every `docs/**/*.md` has its `.pt.md` twin (and `README.md` its `README_PT.md`) with the same structure: heading levels, table sizes, code block languages and lengths, and links. It uses only the standard library.
- **`scripts/ci/lint.sh [check...]`** runs the lint and consistency checks in pinned tool containers: `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint`, `versions` (format and cross-checks of `versions.env`), `docs-versions` (the compatibility page agrees with `versions.env`), `bilingual`, `trivyignore`, `renovate`, `pins` (tests of `check-pins.sh`), `conf` (no runtime-download settings in `conf/`), `relock` (every `uv.lock` reproduces) and `mkdocs` (`mkdocs build --strict`, with anchor validation). No argument runs them all.

## Scripts in `scripts/ci/`

| Script | What it does |
|---|---|
| `lint.sh` | Runs the lint and consistency checks listed above |
| `py.sh` | Runs a command in the CI tools image (mkdocs, ruff, the Python checks), built from `tools/ci/uv.lock` |
| `lib.sh` | Helpers sourced by the others: repository root, `versions.env` lookups, running a tool image |
| `load-versions.sh` | Exports named `versions.env` keys to a GitHub Actions job, so workflows never repeat a version |
| `lint-versions.py` | Lints `versions.env`: format, digests and checksums, duplicated values that must agree |
| `check-docs-versions.py` | Checks that the compatibility pages agree with `versions.env` |
| `check-pins-remote.sh` | Network checks of `versions.env` (checksums for both architectures, image digests and platforms) |
| `check-checksums.py` | Downloads every artifact `versions.env` has a checksum for and verifies it |
| `check-image-index.py` | Validates the manifests of every `*_IMAGE`: digest matches, multi-arch index, amd64 and arm64 |
| `lock-tools.sh` | Regenerates `tools/ci/uv.lock` |
| `gen-trivyignore.sh`, `gen-trivyignore.py` | Generate `.trivyignore.yaml` from the accepted-risk table of the compatibility page |
| `scan.sh` | Verifies Trivy with cosign and scans the built images |
| `verify-signatures.sh` | cosign verification of the pinned third-party images that publish signatures |
| `bake-images.py`, `image-list.sh` | List the images of the default bake group |
| `image-record.py`, `record-images.sh` | Record and compare the digests of the images built from a commit |
| `repro-check.sh` | Rebuilds with `--no-cache` and requires the same digests as the cached build |
| `check-buildkit.sh` | Asserts that the buildx builder uses the pinned BuildKit |
| `check-tools.sh` | Compares Docker, Buildx and Compose with the pins (a warning; an error with `CI_STRICT_TOOLS=1`) |
| `install-docker.sh` | Installs the pinned Docker Engine, Buildx and Compose on a CI runner, through `bootstrap-host.sh` |
| `install-just.sh` | Installs the pinned `just` with a checksum check |
| `test-bootstrap-host.sh`, `bootstrap-checks.sh` | Function tests of `bootstrap-host.sh` in clean distribution containers (the first starts them, the second runs inside) |
| `test-check-pins.sh` | Tests of `check-pins.sh`, including every way of writing a setting that could bypass it |
| `changed.sh` | Decides whether an expensive job must run: on the weekly run, manually, or when given paths changed |
| `size-for-ci.sh` | Applies `CI_ENV_OVERRIDES` to `.env` (for example the shrunk executors of the `scale` run) |
| `mask-secrets.sh` | Masks the generated secrets in CI logs and redacts them in uploaded artifacts |
| `measure-memory.sh` | Memory per service, idle and peak (see above) |
| `check-hms-log.sh` | The metastore log check (see above) |
| `collect-logs.sh` | Collects states, logs and the secret-free configuration of a failed stack job |

## CI jobs

The workflow is `.github/workflows/ci.yml`. It runs on a push to `main` or `v2`, on a pull request to those branches, manually, and on a weekly schedule (Monday 03:17 UTC). No job uses secrets, so pull requests from forks run the same pipeline. Tool versions are never written in the workflow: tools run as digest-pinned images from `versions.env`, and the GitHub Actions are pinned by commit SHA.

| Job | What it runs |
|---|---|
| `lint` | `hadolint`, `shellcheck`, `yamllint`, `ruff`, `actionlint` |
| `versions` | `versions`, `trivyignore`, `renovate`, `pins`, `conf` and `relock` checks |
| `pins-remote` | `check-pins-remote.sh`, only when `versions.env` or a Dockerfile changed, and on the weekly and manual runs (it downloads hundreds of MB) |
| `docs` | `docs-versions`, `bilingual` and `mkdocs` |
| `bootstrap` | `bootstrap-host.sh` function tests, one matrix entry per supported distribution |
| `signatures` | cosign verification of the pinned third-party images |
| `bake` | Installs the pinned Docker, builds all images with `just build`, records their digests; on the weekly and manual runs, also a `--no-cache` rebuild that must give the same digests |
| `scan` | Trivy scan of the images the `bake` job built |
| `stack` | `just init`, `just up` and `just test` on a runner, with memory measured, and `just down`. Matrix: `core` on every run; `core + scale` (two workers, executors shrunk to fit a hosted runner) on the weekly and manual runs only |

The stack job rebuilds the images from the bake job's cache and checks that their digests equal the recorded ones, so the stack under test is the stack that was built. When a stack job fails, it uploads the logs of every service as an artifact.

## Running the same checks locally

| CI job | Locally |
|---|---|
| `lint`, `versions`, `docs` | `just lint` (all), or name the checks: `just lint mkdocs bilingual docs-versions` |
| `pins-remote` | `just pins-remote` |
| `bootstrap` | `just test-bootstrap` |
| `signatures` | `scripts/ci/verify-signatures.sh` |
| `bake` | `just build` (add `--metadata-file /tmp/bake-metadata.json` to record digests) |
| `scan` | `just scan` |
| `stack` | `just init`, `just up`, `just test`, `just down` |

To run the `scale` entry as CI does, shrink the executors first. The script edits `.env` in place, so use a throw-away checkout or revert the two lines afterwards:

```bash
CI_ENV_OVERRIDES="SPARK_EXECUTOR_MEMORY=2g SPARK_WORKER_MEM_LIMIT=3584m" scripts/ci/size-for-ci.sh
just up scale
just test
```
