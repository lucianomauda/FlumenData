#!/opt/python/bin/python
"""bench-datagen: the TPC-H data of the engine lab (plan task 4.1, ADR-009). Run by `just bench-data [1|10]`.

    bench-datagen <scale factor>        (1 or 10)

Steps, each timed:
  1. generate  tpchgen-cli writes one Parquet file per table into /data/tpch/sf<N>/<table>/ (the staging area, a
               named volume). The directory is emptied first, so a run never mixes two generations.
  2. manifest  the sha256 of every file goes to /data/tpch/sf<N>/manifest.sha256 (`<sha256>  <table>/<file>`, sorted
               by path). The generator is deterministic: the same scale factor gives the same manifest, and this
               script says whether it is the same as the one the previous run left in the volume.
  3. upload    the files go to s3://bench/tpch/sf<N>/<table>/ (the one copy every engine reads) with the workload
               key; an object of the prefix that is not in the manifest stops the run; every object is read back and
               checked against the manifest; the manifest itself is uploaded last (a real manifest in RustFS is what
               tells a reader, and tests/test_13_bench_data.py, that the copy is complete: while an upload runs it
               holds a marker line).
  4. register  Spark Connect registers every table as an EXTERNAL Parquet table bench_tpch_sf<N>.<table> over
               s3a://bench/tpch/sf<N>/<table>/ (the column types come from the Parquet schema), and the row counts
               are checked against the TPC-H ones. Dropping such a table never deletes the files. Idempotent.

It prints one JSON line, BENCH-DATAGEN-SUMMARY, with the time of every step, the sizes, the manifest digest and the
peak memory (children of this process and the container's cgroup), and exits non-zero on the first failure.
Everything it needs is in the image; it downloads nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import shutil
import subprocess
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

TABLES = ("region", "nation", "supplier", "customer", "part", "partsupp", "orders", "lineitem")
# Row counts of the TPC-H data at each supported scale factor (the specification's, clause 4.2.5).
ROWS = {
    1: {
        "customer": 150_000,
        "lineitem": 6_001_215,
        "nation": 25,
        "orders": 1_500_000,
        "part": 200_000,
        "partsupp": 800_000,
        "region": 5,
        "supplier": 10_000,
    },
    10: {
        "customer": 1_500_000,
        "lineitem": 59_986_052,
        "nation": 25,
        "orders": 15_000_000,
        "part": 2_000_000,
        "partsupp": 8_000_000,
        "region": 5,
        "supplier": 100_000,
    },
}
# The reference: sha256 of the manifest (sha256 of every generated file) of each scale factor, recorded in task 4.1
# with the pinned tpchgen-cli and the layout below, identical in repeated generations. A run whose manifest differs
# FAILS before anything is uploaded: the data would no longer be the data the benchmark results were validated
# against. Update these two values together with any tpchgen-cli bump (uv.lock) or change of PARQUET_OPTIONS: run
# the generator with BENCH_MANIFEST_SHA256=any once, check the row counts, then commit the printed values.
MANIFEST_SHA256 = {
    1: "a5d8d9cc6b795e8558433c069fbf200c0837e108c77a6a8d358158047f423cdd",
    10: "7f3b848523ef7c2157978b5a96a618331f56ef0f28a0e3f0dcd559cd768710fe",
}
BUCKET = "bench"
TPCHGEN = "/opt/python/bin/tpchgen-cli"
# The layout is pinned here, not left to the defaults of the tool (it is pinned in uv.lock too): Snappy, which
# every engine reads, and 7 MiB row groups, so that the engines can read a table in parallel.
PARQUET_OPTIONS = ("--compression", "SNAPPY", "--row-group-bytes", "7MiB")
CHUNK = 8 * 1024 * 1024
THREADS = 4
# The content of s3://bench/tpch/sf<N>/manifest.sha256 while an upload is running (a real manifest has only
# `<sha256>  <path>` lines).
UPLOAD_MARKER = "# upload in progress\n"


def say(message: str) -> None:
    print(f"bench-datagen: {message}", flush=True)


def die(message: str) -> None:
    print(f"bench-datagen: ERROR: {message}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cgroup_value(name: str) -> int | None:
    try:
        return int(Path("/sys/fs/cgroup", name).read_text().strip())
    except (OSError, ValueError):
        return None


def cgroup_cpu_seconds() -> float | None:
    try:
        for line in Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "usage_usec":
                return int(value) / 1e6
    except (OSError, ValueError):
        pass
    return None


def generate(sf: int, out: Path) -> None:
    for table in TABLES:
        directory = out / table
        directory.mkdir(parents=True)
        started = time.monotonic()
        subprocess.run(
            [TPCHGEN, "parquet", "-s", str(sf), "-T", table, "-o", str(directory), *PARQUET_OPTIONS],
            check=True,
        )
        files = sorted(directory.iterdir())
        if [f.name for f in files] != [f"{table}.parquet"]:
            die(f"{table}: expected the single file {table}.parquet, found {[f.name for f in files]}")
        say(f"generated {table}: {files[0].stat().st_size / 1e6:.1f} MB in {time.monotonic() - started:.1f} s")


def build_manifest(out: Path) -> dict[str, str]:
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "manifest.sha256")
    with ThreadPoolExecutor(THREADS) as pool:
        digests = list(pool.map(sha256_of, files))
    manifest = {str(p.relative_to(out)): d for p, d in zip(files, digests, strict=True)}
    (out / "manifest.sha256").write_text("".join(f"{d}  {p}\n" for p, d in sorted(manifest.items())))
    return manifest


def s3_filesystem():
    import pyarrow.fs as pafs

    endpoint = urlparse(os.environ["AWS_ENDPOINT_URL"])
    return pafs.S3FileSystem(
        access_key=os.environ["AWS_ACCESS_KEY_ID"],
        secret_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        region=os.environ.get("AWS_REGION", "us-east-1"),
        endpoint_override=endpoint.netloc,
        scheme=endpoint.scheme,
        allow_bucket_creation=False,
        # Synchronous writes: with background writes pyarrow queues every chunk it is given while the network is
        # slower than the disk, and the whole file (2.5 GB for lineitem at scale factor 10) ended up in memory.
        background_writes=False,
        retry_strategy=pafs.AwsStandardS3RetryStrategy(max_attempts=3),
    )


def upload(sf: int, out: Path, manifest: dict[str, str]) -> dict[str, float]:
    import pyarrow.fs as pafs

    fs = s3_filesystem()
    prefix = f"{BUCKET}/tpch/sf{sf}"
    manifest_key = f"{prefix}/manifest.sha256"
    timing = {}

    # A reader must never take a half-written copy for a complete one: the manifest is replaced by a marker line
    # first and comes back last (tests/test_13_bench_data.py skips while it is the marker). It is overwritten and
    # not deleted: pyarrow leaves an empty "directory" object behind when it deletes the last file of a prefix.
    with fs.open_output_stream(manifest_key) as dst:
        dst.write(UPLOAD_MARKER.encode())

    started = time.monotonic()

    def put(rel: str) -> None:
        with (out / rel).open("rb") as src, fs.open_output_stream(f"{prefix}/{rel}") as dst:
            shutil.copyfileobj(src, dst, CHUNK)

    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(put, sorted(manifest)))
    timing["upload"] = time.monotonic() - started

    # Objects of the prefix that the manifest does not know (an older layout) would be read by the external tables:
    # stop and say which. (They are not deleted here: pyarrow leaves empty "directory" objects behind when it
    # deletes, and the files under tpch/ are the input of every engine.)
    selector = pafs.FileSelector(prefix, recursive=True, allow_not_found=True)
    wanted = {f"{prefix}/{rel}" for rel in manifest} | {manifest_key}
    extra = [i.path for i in fs.get_file_info(selector) if i.type == pafs.FileType.File and i.path not in wanted]
    if extra:
        die(f"s3://{prefix}/ holds objects that are not in the manifest: {extra[:10]} (remove them, then run again)")

    started = time.monotonic()

    def check(rel: str) -> str | None:
        h = hashlib.sha256()
        with fs.open_input_stream(f"{prefix}/{rel}") as src:
            while chunk := src.read(CHUNK):
                h.update(chunk)
        return None if h.hexdigest() == manifest[rel] else rel

    with ThreadPoolExecutor(THREADS) as pool:
        bad = [rel for rel in pool.map(check, sorted(manifest)) if rel]
    timing["verify"] = time.monotonic() - started
    if bad:
        die(f"the objects in RustFS differ from the manifest: {bad}")

    with (out / "manifest.sha256").open("rb") as src, fs.open_output_stream(manifest_key) as dst:
        shutil.copyfileobj(src, dst, CHUNK)
    return timing


def hive_type(arrow_type) -> str:
    import pyarrow as pa

    t = pa.types
    if t.is_int64(arrow_type):
        return "bigint"
    if t.is_int32(arrow_type):
        return "int"
    if t.is_decimal(arrow_type):
        return f"decimal({arrow_type.precision},{arrow_type.scale})"
    if t.is_date32(arrow_type):
        return "date"
    if t.is_float64(arrow_type):
        return "double"
    if t.is_string(arrow_type) or t.is_large_string(arrow_type) or t.is_string_view(arrow_type):
        return "string"
    raise ValueError(f"no Hive type for the Parquet column type {arrow_type}")


def register(sf: int, out: Path) -> dict[str, int]:
    import pyarrow.parquet as pq
    from pyspark.sql import SparkSession

    database = f"bench_tpch_sf{sf}"
    spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
    counts = {}
    try:
        # No LOCATION on the database (ADR-003): only the tables point at the files.
        spark.sql(f"CREATE DATABASE IF NOT EXISTS {database} COMMENT 'TPC-H data of the engine lab (external tables)'")
        for table in TABLES:
            schema = pq.read_schema(out / table / f"{table}.parquet")
            columns = ", ".join(f"`{field.name}` {hive_type(field.type)}" for field in schema)
            spark.sql(f"DROP TABLE IF EXISTS {database}.{table}")
            spark.sql(
                f"CREATE EXTERNAL TABLE {database}.{table} ({columns}) STORED AS PARQUET "
                f"LOCATION 's3a://{BUCKET}/tpch/sf{sf}/{table}/'"
            )
            counts[table] = spark.sql(f"SELECT count(*) FROM {database}.{table}").collect()[0][0]
            say(f"registered {database}.{table}: {counts[table]:,} rows")
            if counts[table] != ROWS[sf][table]:
                die(f"{database}.{table} has {counts[table]} rows, TPC-H scale factor {sf} has {ROWS[sf][table]}")
    finally:
        spark.stop()
    return counts


def main(argv: list[str]) -> None:
    if len(argv) != 2 or argv[1] not in ("1", "10"):
        die("usage: bench-datagen <scale factor: 1 or 10>")
    sf = int(argv[1])
    warnings.filterwarnings("ignore", category=FutureWarning)  # pandas with pyspark-client (see pyproject.toml)

    root = Path(os.environ.get("BENCH_DATA_DIR", "/data")) / "tpch"
    out = root / f"sf{sf}"
    previous = None
    if (out / "manifest.sha256").is_file():
        previous = (out / "manifest.sha256").read_text()
    free_before = shutil.disk_usage(root.parent).free
    started_all = time.monotonic()
    cpu_before = cgroup_cpu_seconds()
    timing: dict[str, float] = {}

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    say(f"scale factor {sf}: generating into {out}")
    started = time.monotonic()
    generate(sf, out)
    timing["generate"] = time.monotonic() - started

    started = time.monotonic()
    manifest = build_manifest(out)
    timing["manifest"] = time.monotonic() - started
    text = (out / "manifest.sha256").read_text()
    digest = hashlib.sha256(text.encode()).hexdigest()
    same = None if previous is None else previous == text
    say(f"manifest: {len(manifest)} files, sha256 of the manifest {digest}")
    if same is None:
        say("no previous manifest in the volume")
    elif same:
        say("the manifest is the same as the one of the previous run")
    else:
        say("WARNING: the manifest DIFFERS from the one of the previous run")

    override = os.environ.get("BENCH_MANIFEST_SHA256", "")
    if override == "any":
        say(f"WARNING: BENCH_MANIFEST_SHA256=any: the reference manifest ({MANIFEST_SHA256[sf]}) is not enforced")
    elif digest != (override or MANIFEST_SHA256[sf]):
        die(
            f"the manifest of scale factor {sf} is {digest}, the reference is {override or MANIFEST_SHA256[sf]}: "
            "the generated files differ from the reference data (a tpchgen-cli or layout change? then update "
            "MANIFEST_SHA256 in images/bench/datagen.py); nothing was uploaded"
        )
    else:
        say("the manifest equals the committed reference")

    timing.update(upload(sf, out, manifest))
    started = time.monotonic()
    counts = register(sf, out)
    timing["register"] = time.monotonic() - started
    timing["total"] = time.monotonic() - started_all

    sizes = {rel: (out / rel).stat().st_size for rel in manifest}
    cpu_after = cgroup_cpu_seconds()
    summary = {
        "scale_factor": sf,
        "seconds": {k: round(v, 1) for k, v in timing.items()},
        "files": len(manifest),
        "bytes": sum(sizes.values()),
        "bytes_by_table": {t: sum(s for rel, s in sizes.items() if rel.startswith(t + "/")) for t in TABLES},
        "rows": counts,
        "manifest_sha256": digest,
        "same_manifest_as_previous_run": same,
        "volume_free_bytes_before": free_before,
        "volume_free_bytes_after": shutil.disk_usage(root.parent).free,
        "peak_rss_mb_largest_child": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024, 1),
        "peak_rss_mb_self": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "cgroup_memory_peak_mb": None
        if cgroup_value("memory.peak") is None
        else round(cgroup_value("memory.peak") / 2**20, 1),
        "cgroup_cpu_seconds": None
        if cpu_before is None or cpu_after is None
        else round(cpu_after - cpu_before, 1),
    }
    print("BENCH-DATAGEN-SUMMARY " + json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main(sys.argv)
