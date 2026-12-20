"""Small helpers shared by the adapters."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from flumendata_bench.catalogue import QUERIES_DIR
from flumendata_bench.source import DataSource, S3Settings

# Daft 0.7.26 phones daft.gateway.scarf.sh on import (daft/scarf_telemetry.py) unless one of these is set.
DAFT_TELEMETRY_OFF = {"DO_NOT_TRACK": "true", "SCARF_NO_ANALYTICS": "true", "DAFT_ANALYTICS_ENABLED": "0"}


def disable_daft_telemetry() -> None:
    """Opt out of Daft's telemetry. Call before `import daft`."""
    for key, value in DAFT_TELEMETRY_OFF.items():
        os.environ[key] = value


def scratch_directory(name: str) -> str:
    """A private directory for spill files, under FD_BENCH_SCRATCH: a volume, so that spilling does not fill the
    memory-backed /tmp of a read-only container, and one that allows executables (snappy-java and lz4-java dlopen a
    library they unpack there). Fails fast when the variable is unset or the directory is `noexec`."""
    root = os.environ.get("FD_BENCH_SCRATCH")
    if not root:
        raise RuntimeError("FD_BENCH_SCRATCH is not set: name a writable volume that allows executables (spill files)")
    if not Path(root).is_dir():
        raise RuntimeError(f"FD_BENCH_SCRATCH={root} is not a directory")
    if os.statvfs(root).f_flag & os.ST_NOEXEC:
        raise RuntimeError(f"FD_BENCH_SCRATCH={root} is mounted noexec (native libraries cannot be loaded from it)")
    path = Path(root) / f"fd-bench-{name}-{os.getpid()}"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def without_process_ids(value: Any) -> Any:
    """`value` with the process id of the scratch directories (`.../fd-bench-<name>-<pid>`) cut out, in every string
    of a dict or list: the settings of two rounds can then be compared across containers and paths."""
    if isinstance(value, str):
        return re.sub(r"(fd-bench-[A-Za-z0-9_]+)-\d+", r"\1", value)
    if isinstance(value, dict):
        return {key: without_process_ids(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [without_process_ids(item) for item in value]
    return value


def remove_directory(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)


def load_query_module(name: str) -> ModuleType:
    """Import `bench/queries/<name>.py` by path (the DataFrame implementations of Polars and pandas)."""
    module_name = f"fd_bench_queries_{name}"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, QUERIES_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {QUERIES_DIR / (name + '.py')}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def pyarrow_filesystem(s3: S3Settings | None) -> Any:
    """The pyarrow S3 filesystem of the read-only key, or None for local files."""
    if s3 is None:
        return None
    import pyarrow.fs as pafs

    return pafs.S3FileSystem(
        access_key=s3.access_key,
        secret_key=s3.secret_key,
        region=s3.region,
        endpoint_override=s3.host,
        scheme=s3.scheme,
        allow_bucket_creation=False,
    )


def pyarrow_path(source: DataSource, table: str) -> str:
    """The path of a table's file as pyarrow wants it (`bucket/key` for S3)."""
    path = source.file(table)
    return path.removeprefix("s3://")


def arrow_schema(source: DataSource, table: str) -> Any:
    """The Arrow schema of a table's Parquet file (reads the footer only)."""
    import pyarrow.parquet as pq

    return pq.read_schema(pyarrow_path(source, table), filesystem=pyarrow_filesystem(source.s3))
