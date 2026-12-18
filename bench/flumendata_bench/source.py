"""Where the TPC-H Parquet files are: RustFS (the read-only key) or a local directory (unit tests).

Layout (both): `<base>/<table>/<table>.parquet`, the layout `bench-datagen` writes to `s3://bench/tpch/sf<N>/`. Engines
that read files themselves name the single file of the table, so none of them lists a prefix (the read-only key may list
only `tpch/*`, and never the bare `tpch`); Spark and Trino read the directory through the metastore tables of task 4.1.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from flumendata_bench import redact

TABLES = ("region", "nation", "supplier", "customer", "part", "partsupp", "orders", "lineitem")


@dataclass(frozen=True)
class S3Settings:
    """The S3 endpoint and the READ-ONLY benchmark key. The key is never part of `repr`, of a log or of a JSON line."""

    endpoint: str
    bucket: str
    region: str
    access_key: str
    secret_key: str

    def __repr__(self) -> str:
        return f"S3Settings(endpoint={self.endpoint!r}, bucket={self.bucket!r}, region={self.region!r}, key=***)"

    @classmethod
    def from_env(cls) -> S3Settings:
        """BENCH_S3_ACCESS_KEY and BENCH_S3_SECRET_KEY (required), BENCH_S3_ENDPOINT, BENCH_S3_BUCKET, AWS_REGION."""
        missing = [v for v in ("BENCH_S3_ACCESS_KEY", "BENCH_S3_SECRET_KEY") if not os.environ.get(v)]
        if missing:
            raise RuntimeError(f"the read-only benchmark key is not in the environment: {', '.join(missing)}")
        settings = cls(
            endpoint=os.environ.get("BENCH_S3_ENDPOINT", "http://rustfs:9000"),
            bucket=os.environ.get("BENCH_S3_BUCKET", "bench"),
            region=os.environ.get("AWS_REGION", "us-east-1"),
            access_key=os.environ["BENCH_S3_ACCESS_KEY"],
            secret_key=os.environ["BENCH_S3_SECRET_KEY"],
        )
        redact.register(settings.access_key, settings.secret_key)
        return settings

    @property
    def host(self) -> str:
        """`host:port` of the endpoint."""
        return urlparse(self.endpoint).netloc

    @property
    def scheme(self) -> str:
        return urlparse(self.endpoint).scheme

    @property
    def use_ssl(self) -> bool:
        return self.scheme == "https"

    def export_aws_environment(self) -> dict[str, str | None]:
        """AWS_* variables for the engines that read them (Spark's S3A in a JVM, Sail). Never printed.

        Returns the previous values (None: was not set) for `restore_environment`, so that the key does not stay in the
        environment of the process (and of anything it starts) longer than the engine needs it."""
        values = {
            "AWS_ACCESS_KEY_ID": self.access_key,
            "AWS_SECRET_ACCESS_KEY": self.secret_key,
            "AWS_REGION": self.region,
            "AWS_DEFAULT_REGION": self.region,
            "AWS_ENDPOINT_URL": self.endpoint,
            "AWS_ENDPOINT": self.endpoint,  # Sail
            "AWS_ALLOW_HTTP": "false" if self.use_ssl else "true",
        }
        previous = {key: os.environ.get(key) for key in values}
        os.environ.update(values)
        return previous


def restore_environment(previous: dict[str, str | None]) -> None:
    """Put back what `export_aws_environment` replaced."""
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def scale_label(scale: float) -> str:
    """`1`, `10` or `0.01`: the text used in `sf<label>`."""
    return str(int(scale)) if float(scale).is_integer() else str(scale)


@dataclass(frozen=True)
class DataSource:
    scale: float
    base: str
    s3: S3Settings | None = None

    @classmethod
    def rustfs(cls, scale: float, s3: S3Settings) -> DataSource:
        return cls(scale=scale, base=f"s3://{s3.bucket}/tpch/sf{scale_label(scale)}", s3=s3)

    @classmethod
    def local(cls, scale: float, directory: str | Path) -> DataSource:
        return cls(scale=scale, base=str(Path(directory).resolve()))

    @property
    def is_s3(self) -> bool:
        return self.s3 is not None

    def directory(self, table: str) -> str:
        """The directory of a table, with a trailing slash (S3 prefix or local path)."""
        return f"{self.base}/{table}/"

    def file(self, table: str) -> str:
        """The single Parquet file of a table (a URL for S3, a path for a local directory)."""
        return f"{self.base}/{table}/{table}.parquet"

    @property
    def metastore_database(self) -> str:
        """The database of the external tables that task 4.1 registers (Spark Connect and Trino)."""
        return f"bench_tpch_sf{scale_label(self.scale)}"

    @property
    def label(self) -> str:
        return self.base if not self.is_s3 else f"{self.base}/"
