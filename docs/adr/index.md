# Architecture Decision Records

An Architecture Decision Record (ADR) is a short document that captures one decision that shaped FlumenData 2.0: the context that forced a choice, what was decided, which alternatives were rejected and what the decision costs. ADRs are not user guides. They explain *why* the repository looks the way it does, so a later change can start from the reasons instead of guessing them.

Every ADR has the same layout: a table with the status, the date and the plan tasks that implement it, followed by the sections Context, Decision, Alternatives considered, Consequences (positive and negative), Implementation (where the decision lives in the repository) and References (first-party sources).

An ADR is not rewritten when the stack changes. A new decision that replaces an old one gets its own ADR and the old one is marked as superseded. When only some decisions of an ADR change and the rest stands, as with ADR-003, the ADR keeps its original text and gets a dated amendment section. The summary table of decisions is in section 3 of the [2.0 plan](../roadmap/v2-plan.md); the files below are the full write-ups. The ADRs for phases 0 and 1 are written in task 1.9. The others are written together with the task that implements them, except ADR-004, which was written in task 3.3, after the task that implemented it.

## All decisions

| ADR | Decision | Status |
|---|---|---|
| [ADR-001](0001-rustfs-object-storage.md) | RustFS replaces MinIO as the S3-compatible storage | Accepted |
| [ADR-002](0002-hive-metastore-catalog.md) | Hive Metastore is the catalog in phases 1 to 4; Unity Catalog is a phase 5 proof of concept | Accepted |
| [ADR-003](0003-spark-delta-connect.md) | Spark and Delta Lake with Spark Connect as the entry point; since 2026-12-15 Spark 4.3.0 and Delta 4.5.0 with conditional-write commits | Accepted, amended 2026-12-15 (decision 5 superseded; decision 2 kept, its reason changed; Trino may write a table Spark also writes, after a race test) |
| [ADR-004](0004-airflow-orchestration.md) | Apache Airflow for orchestration: the LocalExecutor, the FAB login, one container with a small supervisor and one memory limit, and a socket proxy as the only way to Docker | Accepted, implemented in tasks 3.1 and 3.2 |
| [ADR-005](0005-compose-include-profiles.md) | One `compose.yaml` with `include` and profiles, `just` as the command line | Accepted |
| [ADR-006](0006-reproducibility.md) | Reproducibility: one version file, digests, checksums, lockfiles | Accepted |
| [ADR-007](0007-spark-workers.md) | Two Spark workers of 4 GB, the second one behind the `scale` profile | Accepted |
| [ADR-008](0008-remote-access.md) | Remote access: four address variables and an authenticated gateway | Accepted — bind addresses implemented in task 1.1; the gateway implemented in task 5.1 |
| [ADR-009](0009-engine-benchmark.md) | Engine benchmark: queries derived from TPC-H, one CPU and memory budget for every engine, the same Parquet files from RustFS | Accepted, implemented in tasks 4.0 to 4.5 ([plan](../roadmap/v2-plan.md)) |
| [ADR-010](0010-docs-mkdocs-i18n.md) | Documentation with MkDocs Material and static i18n | Accepted |
| [ADR-011](0011-python-313.md) | Python 3.13 everywhere PySpark runs | Accepted |
| [ADR-012](0012-unity-catalog.md) | Unity Catalog OSS 0.8 proof of concept (profile `uc`): what works, what does not, and the go/no-go | Accepted (2026-12-20, owner confirmed the no-go), implemented in task 5.3 |
