# FlumenData - docker-bake.hcl
#
# Build definitions for every FlumenData-built image. Versions, digests and
# checksums are NOT written here: each `variable` below has no default and takes
# its value from the environment variable of the same name, which is how
# versions.env reaches bake (CLAUDE.md rule 3). versions.env is parsed, never
# sourced. `just build` does it (scripts/ci/build-plan.sh): it passes every key as an
# environment variable and gives each target its own SOURCE_DATE_EPOCH and revision label
# with bake overrides (--set <target>.args.SOURCE_DATE_EPOCH=..., --set
# <target>.labels.org.opencontainers.image.revision=...), derived from the last commit that
# changed what that target consumes: images/<target>, conf/<target>, this file, and the
# versions.env keys the target uses (found from this file's args, labels and tags, so no
# second list exists; bake arg names must equal their versions.env key). Always build
# through `scripts/ci/build-plan.sh bake` (that is `just build`): a bake run by hand has one
# epoch and revision for every target and does not describe the inputs of any of them. The
# two variables below are only the baseline for a target that is not overridden (lock) and
# for such a run; label it GIT_REVISION=manual so that `just up` never takes it for current:
#
#   env $(grep -E '^[A-Z][A-Z0-9_]*=' versions.env | xargs) \
#       SOURCE_DATE_EPOCH=1767225600 GIT_REVISION=manual docker buildx bake [target...]
#
# build-plan.sh reads this file in two ways that put limits on it:
#   - it prints the definition with every versions.env key set to a marker to find the keys
#     a target uses: a variable validation must accept any non-empty string, and labels,
#     tags and args must use ${KEY} plainly, with no function applied to a key (that would
#     hide the marker, and the key would not count);
#   - it requires, for every target of the "default" group: context ".", no named contexts,
#     dockerfile images/<target>/Dockerfile, and images/<target>/Dockerfile.dockerignore
#     that starts with "*" and re-includes only images/<target>/ and conf/<target>/. Every
#     target of the "stack" group must also be in "default".
#
# EVERY variable is validated: unset or empty stops the build before anything
# runs, instead of building with an empty value.
#
# Reproducibility: SOURCE_DATE_EPOCH (the commit time) is a build argument and
# the image exporter rewrites file timestamps to it; provenance and SBOM
# attestations are off because they embed build times. Image tags carry the
# component version only; the git revision is an OCI label. Every stage of a
# Dockerfile that has a RUN declares ARG SOURCE_DATE_EPOCH (scripts/ci/check-dockerfile-epoch.sh).
#
# Targets are multi-arch ready (amd64 and arm64: the architecture-specific
# downloads are selected inside the Dockerfiles). Build both with
#   ... docker buildx bake --set '*.platform=linux/amd64,linux/arm64' <target>
# (needs a builder with the docker-container driver for multi-platform output;
# the default builds for the host architecture and loads into the local Docker).
#
# Image names: flumendata.local/<name>:<component version>. The ".local" registry
# name makes it impossible to confuse them with an image from a registry; Compose
# (task 1.6) runs them with pull_policy: never.

# ---- inputs: versions.env + build context -------------------------------------
variable "SOURCE_DATE_EPOCH" {
  validation {
    condition     = SOURCE_DATE_EPOCH != null && SOURCE_DATE_EPOCH != ""
    error_message = "SOURCE_DATE_EPOCH is not set: build through 'just build' (see the header)."
  }
}
variable "GIT_REVISION" {
  validation {
    condition     = GIT_REVISION != null && GIT_REVISION != ""
    error_message = "GIT_REVISION is not set: build through 'just build' (see the header)."
  }
}
variable "UBUNTU_SNAPSHOT" {
  validation {
    condition     = UBUNTU_SNAPSHOT != null && UBUNTU_SNAPSHOT != ""
    error_message = "UBUNTU_SNAPSHOT is not set: build through 'just build' (see the header)."
  }
}
variable "DEBIAN_SNAPSHOT" {
  validation {
    condition     = DEBIAN_SNAPSHOT != null && DEBIAN_SNAPSHOT != ""
    error_message = "DEBIAN_SNAPSHOT is not set: build through 'just build' (see the header)."
  }
}
variable "SUPERSET_IMAGE" {
  validation {
    condition     = SUPERSET_IMAGE != null && SUPERSET_IMAGE != ""
    error_message = "SUPERSET_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "SUPERSET_VERSION" {
  validation {
    condition     = SUPERSET_VERSION != null && SUPERSET_VERSION != ""
    error_message = "SUPERSET_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "AIRFLOW_IMAGE" {
  validation {
    condition     = AIRFLOW_IMAGE != null && AIRFLOW_IMAGE != ""
    error_message = "AIRFLOW_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "AIRFLOW_VERSION" {
  validation {
    condition     = AIRFLOW_VERSION != null && AIRFLOW_VERSION != ""
    error_message = "AIRFLOW_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "SCALA_BINARY_VERSION" {
  validation {
    condition     = SCALA_BINARY_VERSION != null && SCALA_BINARY_VERSION != ""
    error_message = "SCALA_BINARY_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "SPARK_IMAGE" {
  validation {
    condition     = SPARK_IMAGE != null && SPARK_IMAGE != ""
    error_message = "SPARK_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "SPARK_VERSION" {
  validation {
    condition     = SPARK_VERSION != null && SPARK_VERSION != ""
    error_message = "SPARK_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "SPARK_HIVE_METASTORE_SHIM" {
  validation {
    condition     = SPARK_HIVE_METASTORE_SHIM != null && SPARK_HIVE_METASTORE_SHIM != ""
    error_message = "SPARK_HIVE_METASTORE_SHIM is not set: build through 'just build' (see the header)."
  }
}
variable "UV_IMAGE" {
  validation {
    condition     = UV_IMAGE != null && UV_IMAGE != ""
    error_message = "UV_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "PYTHON_SLIM_IMAGE" {
  validation {
    condition     = PYTHON_SLIM_IMAGE != null && PYTHON_SLIM_IMAGE != ""
    error_message = "PYTHON_SLIM_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "PYTHON_VERSION" {
  validation {
    condition     = PYTHON_VERSION != null && PYTHON_VERSION != ""
    error_message = "PYTHON_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "PYTHON_STANDALONE_RELEASE" {
  validation {
    condition     = PYTHON_STANDALONE_RELEASE != null && PYTHON_STANDALONE_RELEASE != ""
    error_message = "PYTHON_STANDALONE_RELEASE is not set: build through 'just build' (see the header)."
  }
}
variable "PYTHON_STANDALONE_SHA256_X86_64" {
  validation {
    condition     = PYTHON_STANDALONE_SHA256_X86_64 != null && PYTHON_STANDALONE_SHA256_X86_64 != ""
    error_message = "PYTHON_STANDALONE_SHA256_X86_64 is not set: build through 'just build' (see the header)."
  }
}
variable "PYTHON_STANDALONE_SHA256_AARCH64" {
  validation {
    condition     = PYTHON_STANDALONE_SHA256_AARCH64 != null && PYTHON_STANDALONE_SHA256_AARCH64 != ""
    error_message = "PYTHON_STANDALONE_SHA256_AARCH64 is not set: build through 'just build' (see the header)."
  }
}
variable "HADOOP_VERSION" {
  validation {
    condition     = HADOOP_VERSION != null && HADOOP_VERSION != ""
    error_message = "HADOOP_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HADOOP_AWS_VERSION" {
  validation {
    condition     = HADOOP_AWS_VERSION != null && HADOOP_AWS_VERSION != ""
    error_message = "HADOOP_AWS_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HADOOP_AWS_SHA256" {
  validation {
    condition     = HADOOP_AWS_SHA256 != null && HADOOP_AWS_SHA256 != ""
    error_message = "HADOOP_AWS_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "AWS_SDK_BUNDLE_VERSION" {
  validation {
    condition     = AWS_SDK_BUNDLE_VERSION != null && AWS_SDK_BUNDLE_VERSION != ""
    error_message = "AWS_SDK_BUNDLE_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "AWS_SDK_BUNDLE_SHA256" {
  validation {
    condition     = AWS_SDK_BUNDLE_SHA256 != null && AWS_SDK_BUNDLE_SHA256 != ""
    error_message = "AWS_SDK_BUNDLE_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "ANALYTICS_ACCELERATOR_S3_VERSION" {
  validation {
    condition     = ANALYTICS_ACCELERATOR_S3_VERSION != null && ANALYTICS_ACCELERATOR_S3_VERSION != ""
    error_message = "ANALYTICS_ACCELERATOR_S3_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "ANALYTICS_ACCELERATOR_S3_SHA256" {
  validation {
    condition     = ANALYTICS_ACCELERATOR_S3_SHA256 != null && ANALYTICS_ACCELERATOR_S3_SHA256 != ""
    error_message = "ANALYTICS_ACCELERATOR_S3_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_VERSION" {
  validation {
    condition     = DELTA_VERSION != null && DELTA_VERSION != ""
    error_message = "DELTA_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_SPARK_ARTIFACT" {
  validation {
    condition     = DELTA_SPARK_ARTIFACT != null && DELTA_SPARK_ARTIFACT != ""
    error_message = "DELTA_SPARK_ARTIFACT is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_SPARK_SHA256" {
  validation {
    condition     = DELTA_SPARK_SHA256 != null && DELTA_SPARK_SHA256 != ""
    error_message = "DELTA_SPARK_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_STORAGE_SHA256" {
  validation {
    condition     = DELTA_STORAGE_SHA256 != null && DELTA_STORAGE_SHA256 != ""
    error_message = "DELTA_STORAGE_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_KERNEL_API_SHA256" {
  validation {
    condition     = DELTA_KERNEL_API_SHA256 != null && DELTA_KERNEL_API_SHA256 != ""
    error_message = "DELTA_KERNEL_API_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_KERNEL_DEFAULTS_SHA256" {
  validation {
    condition     = DELTA_KERNEL_DEFAULTS_SHA256 != null && DELTA_KERNEL_DEFAULTS_SHA256 != ""
    error_message = "DELTA_KERNEL_DEFAULTS_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_KERNEL_UNITYCATALOG_SHA256" {
  validation {
    condition     = DELTA_KERNEL_UNITYCATALOG_SHA256 != null && DELTA_KERNEL_UNITYCATALOG_SHA256 != ""
    error_message = "DELTA_KERNEL_UNITYCATALOG_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_UNITYCATALOG_VERSION" {
  validation {
    condition     = DELTA_UNITYCATALOG_VERSION != null && DELTA_UNITYCATALOG_VERSION != ""
    error_message = "DELTA_UNITYCATALOG_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_UNITYCATALOG_CLIENT_SHA256" {
  validation {
    condition     = DELTA_UNITYCATALOG_CLIENT_SHA256 != null && DELTA_UNITYCATALOG_CLIENT_SHA256 != ""
    error_message = "DELTA_UNITYCATALOG_CLIENT_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DELTA_UNITYCATALOG_HADOOP_SHA256" {
  validation {
    condition     = DELTA_UNITYCATALOG_HADOOP_SHA256 != null && DELTA_UNITYCATALOG_HADOOP_SHA256 != ""
    error_message = "DELTA_UNITYCATALOG_HADOOP_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "JACKSON_DATATYPE_JDK8_VERSION" {
  validation {
    condition     = JACKSON_DATATYPE_JDK8_VERSION != null && JACKSON_DATATYPE_JDK8_VERSION != ""
    error_message = "JACKSON_DATATYPE_JDK8_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "JACKSON_DATATYPE_JDK8_SHA256" {
  validation {
    condition     = JACKSON_DATATYPE_JDK8_SHA256 != null && JACKSON_DATATYPE_JDK8_SHA256 != ""
    error_message = "JACKSON_DATATYPE_JDK8_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_VERSION" {
  validation {
    condition     = UNITYCATALOG_VERSION != null && UNITYCATALOG_VERSION != ""
    error_message = "UNITYCATALOG_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_IMAGE" {
  validation {
    condition     = UNITYCATALOG_IMAGE != null && UNITYCATALOG_IMAGE != ""
    error_message = "UNITYCATALOG_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_SPARK_ARTIFACT" {
  validation {
    condition     = UNITYCATALOG_SPARK_ARTIFACT != null && UNITYCATALOG_SPARK_ARTIFACT != ""
    error_message = "UNITYCATALOG_SPARK_ARTIFACT is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_SPARK_SHA256" {
  validation {
    condition     = UNITYCATALOG_SPARK_SHA256 != null && UNITYCATALOG_SPARK_SHA256 != ""
    error_message = "UNITYCATALOG_SPARK_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_CLIENT_SHA256" {
  validation {
    condition     = UNITYCATALOG_CLIENT_SHA256 != null && UNITYCATALOG_CLIENT_SHA256 != ""
    error_message = "UNITYCATALOG_CLIENT_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "UNITYCATALOG_HADOOP_SHA256" {
  validation {
    condition     = UNITYCATALOG_HADOOP_SHA256 != null && UNITYCATALOG_HADOOP_SHA256 != ""
    error_message = "UNITYCATALOG_HADOOP_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "POSTGRES_JDBC_VERSION" {
  validation {
    condition     = POSTGRES_JDBC_VERSION != null && POSTGRES_JDBC_VERSION != ""
    error_message = "POSTGRES_JDBC_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "POSTGRES_JDBC_SHA256" {
  validation {
    condition     = POSTGRES_JDBC_SHA256 != null && POSTGRES_JDBC_SHA256 != ""
    error_message = "POSTGRES_JDBC_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_VERSION" {
  validation {
    condition     = HIVE_VERSION != null && HIVE_VERSION != ""
    error_message = "HIVE_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_IMAGE" {
  validation {
    condition     = HIVE_IMAGE != null && HIVE_IMAGE != ""
    error_message = "HIVE_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_RUNTIME_BASE_IMAGE" {
  validation {
    condition     = HIVE_RUNTIME_BASE_IMAGE != null && HIVE_RUNTIME_BASE_IMAGE != ""
    error_message = "HIVE_RUNTIME_BASE_IMAGE is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_HADOOP_VERSION" {
  validation {
    condition     = HIVE_HADOOP_VERSION != null && HIVE_HADOOP_VERSION != ""
    error_message = "HIVE_HADOOP_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_HADOOP_AWS_VERSION" {
  validation {
    condition     = HIVE_HADOOP_AWS_VERSION != null && HIVE_HADOOP_AWS_VERSION != ""
    error_message = "HIVE_HADOOP_AWS_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_HADOOP_AWS_SHA256" {
  validation {
    condition     = HIVE_HADOOP_AWS_SHA256 != null && HIVE_HADOOP_AWS_SHA256 != ""
    error_message = "HIVE_HADOOP_AWS_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_AWS_SDK_BUNDLE_VERSION" {
  validation {
    condition     = HIVE_AWS_SDK_BUNDLE_VERSION != null && HIVE_AWS_SDK_BUNDLE_VERSION != ""
    error_message = "HIVE_AWS_SDK_BUNDLE_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "HIVE_AWS_SDK_BUNDLE_SHA256" {
  validation {
    condition     = HIVE_AWS_SDK_BUNDLE_SHA256 != null && HIVE_AWS_SDK_BUNDLE_SHA256 != ""
    error_message = "HIVE_AWS_SDK_BUNDLE_SHA256 is not set: build through 'just build' (see the header)."
  }
}
variable "DUCKDB_VERSION" {
  validation {
    condition     = DUCKDB_VERSION != null && DUCKDB_VERSION != ""
    error_message = "DUCKDB_VERSION is not set: build through 'just build' (see the header)."
  }
}
variable "DUCKDB_HTTPFS_SHA256_X86_64" {
  validation {
    condition     = DUCKDB_HTTPFS_SHA256_X86_64 != null && DUCKDB_HTTPFS_SHA256_X86_64 != ""
    error_message = "DUCKDB_HTTPFS_SHA256_X86_64 is not set: build through 'just build' (see the header)."
  }
}
variable "DUCKDB_HTTPFS_SHA256_AARCH64" {
  validation {
    condition     = DUCKDB_HTTPFS_SHA256_AARCH64 != null && DUCKDB_HTTPFS_SHA256_AARCH64 != ""
    error_message = "DUCKDB_HTTPFS_SHA256_AARCH64 is not set: build through 'just build' (see the header)."
  }
}
variable "DUCKDB_TPCH_SHA256_X86_64" {
  validation {
    condition     = DUCKDB_TPCH_SHA256_X86_64 != null && DUCKDB_TPCH_SHA256_X86_64 != ""
    error_message = "DUCKDB_TPCH_SHA256_X86_64 is not set: build through 'just build' (see the header)."
  }
}
variable "DUCKDB_TPCH_SHA256_AARCH64" {
  validation {
    condition     = DUCKDB_TPCH_SHA256_AARCH64 != null && DUCKDB_TPCH_SHA256_AARCH64 != ""
    error_message = "DUCKDB_TPCH_SHA256_AARCH64 is not set: build through 'just build' (see the header)."
  }
}

# Inputs of the lock target only (set by `just lock`, which refuses an empty
# image). They have no validation: bake evaluates every target of the file, and a
# build of the images must not need them.
variable "IMAGE_DIR" {
  default = ""
}
# Extra arguments for `uv lock` (may be empty).
variable "UV_LOCK_ARGS" {
  default = ""
}

# ---- targets --------------------------------------------------------------------
# Every image: what CI builds, scans, records and checks for reproducibility.
group "default" {
  targets = ["hive", "spark", "tests", "jupyter", "superset", "airflow", "bench", "unitycatalog"]
}

# The images of the core stack (`just build stack`); the tests image is built by `just test`.
# Superset and Airflow are not here: they belong to the optional `bi` and `orchestration` profiles. `just up` builds the images of
# the services Compose selects (docker compose config --images), whatever the profiles.
group "stack" {
  targets = ["hive", "spark", "jupyter"]
}

# Common settings of the images we build.
target "_common" {
  context = "."
  # Provenance/SBOM attestations embed timestamps: off, so two builds of the same
  # commit can produce the same digest.
  attest = ["type=provenance,disabled=true", "type=sbom,disabled=true"]
}

# Hive Metastore (task 1.4)
target "hive" {
  inherits   = ["_common"]
  dockerfile = "images/hive/Dockerfile"
  tags       = ["flumendata.local/hive:${HIVE_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"        = "FlumenData Hive Metastore"
    "org.opencontainers.image.version"      = HIVE_VERSION
    "org.opencontainers.image.revision"     = GIT_REVISION
    "io.flumendata.component.hive"          = HIVE_VERSION
    "io.flumendata.component.hadoop"        = HIVE_HADOOP_VERSION
    "io.flumendata.component.hadoop-aws"    = HIVE_HADOOP_AWS_VERSION
    "io.flumendata.component.aws-sdk"       = HIVE_AWS_SDK_BUNDLE_VERSION
    "io.flumendata.component.postgres-jdbc" = POSTGRES_JDBC_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH           = SOURCE_DATE_EPOCH
    UBUNTU_SNAPSHOT             = UBUNTU_SNAPSHOT
    HIVE_IMAGE                  = HIVE_IMAGE
    HIVE_RUNTIME_BASE_IMAGE     = HIVE_RUNTIME_BASE_IMAGE
    HIVE_VERSION                = HIVE_VERSION
    HIVE_HADOOP_VERSION         = HIVE_HADOOP_VERSION
    HIVE_HADOOP_AWS_VERSION     = HIVE_HADOOP_AWS_VERSION
    HIVE_HADOOP_AWS_SHA256      = HIVE_HADOOP_AWS_SHA256
    HIVE_AWS_SDK_BUNDLE_VERSION = HIVE_AWS_SDK_BUNDLE_VERSION
    HIVE_AWS_SDK_BUNDLE_SHA256  = HIVE_AWS_SDK_BUNDLE_SHA256
    POSTGRES_JDBC_VERSION       = POSTGRES_JDBC_VERSION
    POSTGRES_JDBC_SHA256        = POSTGRES_JDBC_SHA256
  }
}

# Spark (task 1.5): master, workers, Spark Connect, history server, pipelines.
target "spark" {
  inherits   = ["_common"]
  dockerfile = "images/spark/Dockerfile"
  tags       = ["flumendata.local/spark:${SPARK_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"           = "FlumenData Spark"
    "org.opencontainers.image.version"         = SPARK_VERSION
    "org.opencontainers.image.revision"        = GIT_REVISION
    "io.flumendata.component.spark"            = SPARK_VERSION
    "io.flumendata.component.scala"            = SCALA_BINARY_VERSION
    "io.flumendata.component.hadoop"           = HADOOP_VERSION
    "io.flumendata.component.hadoop-aws"       = HADOOP_AWS_VERSION
    "io.flumendata.component.aws-sdk"          = AWS_SDK_BUNDLE_VERSION
    "io.flumendata.component.delta"            = DELTA_VERSION
    "io.flumendata.component.unitycatalog"     = UNITYCATALOG_VERSION
    "io.flumendata.component.python"           = PYTHON_VERSION
    "io.flumendata.component.hive-client"      = HIVE_VERSION
    "io.flumendata.component.hive-client-shim" = SPARK_HIVE_METASTORE_SHIM
    "io.flumendata.component.postgres-jdbc"    = POSTGRES_JDBC_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH                = SOURCE_DATE_EPOCH
    UBUNTU_SNAPSHOT                  = UBUNTU_SNAPSHOT
    SPARK_IMAGE                      = SPARK_IMAGE
    HIVE_IMAGE                       = HIVE_IMAGE
    HIVE_VERSION                     = HIVE_VERSION
    SPARK_HIVE_METASTORE_SHIM        = SPARK_HIVE_METASTORE_SHIM
    UV_IMAGE                         = UV_IMAGE
    SPARK_VERSION                    = SPARK_VERSION
    SCALA_BINARY_VERSION             = SCALA_BINARY_VERSION
    PYTHON_VERSION                   = PYTHON_VERSION
    PYTHON_STANDALONE_RELEASE        = PYTHON_STANDALONE_RELEASE
    PYTHON_STANDALONE_SHA256_X86_64  = PYTHON_STANDALONE_SHA256_X86_64
    PYTHON_STANDALONE_SHA256_AARCH64 = PYTHON_STANDALONE_SHA256_AARCH64
    HADOOP_VERSION                   = HADOOP_VERSION
    HADOOP_AWS_VERSION               = HADOOP_AWS_VERSION
    HADOOP_AWS_SHA256                = HADOOP_AWS_SHA256
    AWS_SDK_BUNDLE_VERSION           = AWS_SDK_BUNDLE_VERSION
    AWS_SDK_BUNDLE_SHA256            = AWS_SDK_BUNDLE_SHA256
    ANALYTICS_ACCELERATOR_S3_VERSION = ANALYTICS_ACCELERATOR_S3_VERSION
    ANALYTICS_ACCELERATOR_S3_SHA256  = ANALYTICS_ACCELERATOR_S3_SHA256
    DELTA_VERSION                    = DELTA_VERSION
    DELTA_SPARK_ARTIFACT             = DELTA_SPARK_ARTIFACT
    DELTA_SPARK_SHA256               = DELTA_SPARK_SHA256
    DELTA_STORAGE_SHA256             = DELTA_STORAGE_SHA256
    DELTA_KERNEL_API_SHA256          = DELTA_KERNEL_API_SHA256
    DELTA_KERNEL_DEFAULTS_SHA256     = DELTA_KERNEL_DEFAULTS_SHA256
    DELTA_KERNEL_UNITYCATALOG_SHA256 = DELTA_KERNEL_UNITYCATALOG_SHA256
    DELTA_UNITYCATALOG_VERSION       = DELTA_UNITYCATALOG_VERSION
    DELTA_UNITYCATALOG_CLIENT_SHA256 = DELTA_UNITYCATALOG_CLIENT_SHA256
    DELTA_UNITYCATALOG_HADOOP_SHA256 = DELTA_UNITYCATALOG_HADOOP_SHA256
    JACKSON_DATATYPE_JDK8_VERSION    = JACKSON_DATATYPE_JDK8_VERSION
    JACKSON_DATATYPE_JDK8_SHA256     = JACKSON_DATATYPE_JDK8_SHA256
    UNITYCATALOG_VERSION             = UNITYCATALOG_VERSION
    UNITYCATALOG_SPARK_ARTIFACT      = UNITYCATALOG_SPARK_ARTIFACT
    UNITYCATALOG_SPARK_SHA256        = UNITYCATALOG_SPARK_SHA256
    UNITYCATALOG_CLIENT_SHA256       = UNITYCATALOG_CLIENT_SHA256
    UNITYCATALOG_HADOOP_SHA256       = UNITYCATALOG_HADOOP_SHA256
    POSTGRES_JDBC_VERSION            = POSTGRES_JDBC_VERSION
    POSTGRES_JDBC_SHA256             = POSTGRES_JDBC_SHA256
  }
}

# Smoke tests (task 1.7): pytest with the Spark Connect and S3 clients. The tests
# themselves are mounted by compose (tests/), so the image only changes with its lock.
target "tests" {
  inherits   = ["_common"]
  dockerfile = "images/tests/Dockerfile"
  tags       = ["flumendata.local/tests:${SPARK_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"    = "FlumenData smoke tests"
    "org.opencontainers.image.version"  = SPARK_VERSION
    "org.opencontainers.image.revision" = GIT_REVISION
    "io.flumendata.component.spark"     = SPARK_VERSION
    "io.flumendata.component.python"    = PYTHON_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH = SOURCE_DATE_EPOCH
    PYTHON_SLIM_IMAGE = PYTHON_SLIM_IMAGE
    UV_IMAGE          = UV_IMAGE
    SPARK_VERSION     = SPARK_VERSION
    PYTHON_VERSION    = PYTHON_VERSION
    DEBIAN_SNAPSHOT   = DEBIAN_SNAPSHOT
  }
}

# JupyterLab (task 2.1): the notebook client. Python libraries only (pyspark-client talks to
# Spark Connect); no Java, no Spark distribution. The server configuration (conf/jupyter) is
# mounted by compose, so it is not an input of the image.
target "jupyter" {
  inherits   = ["_common"]
  dockerfile = "images/jupyter/Dockerfile"
  tags       = ["flumendata.local/jupyter:${SPARK_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"    = "FlumenData JupyterLab"
    "org.opencontainers.image.version"  = SPARK_VERSION
    "org.opencontainers.image.revision" = GIT_REVISION
    "io.flumendata.component.spark"     = SPARK_VERSION
    "io.flumendata.component.python"    = PYTHON_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH = SOURCE_DATE_EPOCH
    PYTHON_SLIM_IMAGE = PYTHON_SLIM_IMAGE
    UV_IMAGE          = UV_IMAGE
    SPARK_VERSION     = SPARK_VERSION
    PYTHON_VERSION    = PYTHON_VERSION
    DEBIAN_SNAPSHOT   = DEBIAN_SNAPSHOT
  }
}

# Superset (task 2.4): the pinned lean apache/superset image plus the Trino and PostgreSQL
# drivers installed from images/superset/uv.lock, minus the compile-only -dev packages and with the
# OS packages that have a fix upgraded from DEBIAN_SNAPSHOT. The configuration (conf/superset) is mounted by
# compose. Not PySpark: its Python (the -pyNNN of the SUPERSET_IMAGE tag) is not PYTHON_VERSION.
target "superset" {
  inherits   = ["_common"]
  dockerfile = "images/superset/Dockerfile"
  tags       = ["flumendata.local/superset:${SUPERSET_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"    = "FlumenData Superset"
    "org.opencontainers.image.version"  = SUPERSET_VERSION
    "org.opencontainers.image.revision" = GIT_REVISION
    "io.flumendata.component.superset"  = SUPERSET_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH = SOURCE_DATE_EPOCH
    SUPERSET_IMAGE    = SUPERSET_IMAGE
    SUPERSET_VERSION  = SUPERSET_VERSION
    UV_IMAGE          = UV_IMAGE
    DEBIAN_SNAPSHOT   = DEBIAN_SNAPSHOT
  }
}

# Airflow (task 3.1): the pinned slim apache/airflow image plus the FAB and PostgreSQL providers
# and pyspark-client, installed from images/airflow/uv.lock (resolved with Airflow's official constraints
# for this release). The configuration (conf/airflow) and the DAGs (dags/) are mounted by compose. The
# image's Python has the minor of PYTHON_VERSION (the AIRFLOW_IMAGE tag says python3.13; verify-build.sh checks the minor, and the image carries no label with a patch version that may differ from it) and
# pyspark-client is SPARK_VERSION, so the DAGs run the same client as JupyterLab and the tests.
target "airflow" {
  inherits   = ["_common"]
  dockerfile = "images/airflow/Dockerfile"
  tags       = ["flumendata.local/airflow:${AIRFLOW_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"    = "FlumenData Airflow"
    "org.opencontainers.image.version"  = AIRFLOW_VERSION
    "org.opencontainers.image.revision" = GIT_REVISION
    "io.flumendata.component.airflow"   = AIRFLOW_VERSION
    "io.flumendata.component.spark"     = SPARK_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH = SOURCE_DATE_EPOCH
    AIRFLOW_IMAGE     = AIRFLOW_IMAGE
    AIRFLOW_VERSION   = AIRFLOW_VERSION
    UV_IMAGE          = UV_IMAGE
    SPARK_VERSION     = SPARK_VERSION
    PYTHON_VERSION    = PYTHON_VERSION
    DEBIAN_SNAPSHOT   = DEBIAN_SNAPSHOT
  }
}

# Engine lab (task 4.1): every engine of the benchmark, the TPC-H data generator and the DuckDB extensions
# (httpfs, tpch), on the official Spark image (Java and PySpark for Spark local mode) plus the S3A jars. It is
# not the FlumenData Spark image: a target that starts from another local image would depend on the order of a
# parallel bake. Not in the "stack" group: the core does not run it; `just bench-data` builds it.
target "bench" {
  inherits   = ["_common"]
  dockerfile = "images/bench/Dockerfile"
  tags       = ["flumendata.local/bench:${SPARK_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"     = "FlumenData engine lab"
    "org.opencontainers.image.version"   = SPARK_VERSION
    "org.opencontainers.image.revision"  = GIT_REVISION
    "io.flumendata.component.spark"      = SPARK_VERSION
    "io.flumendata.component.python"     = PYTHON_VERSION
    "io.flumendata.component.hadoop-aws" = HADOOP_AWS_VERSION
    "io.flumendata.component.aws-sdk"    = AWS_SDK_BUNDLE_VERSION
    "io.flumendata.component.duckdb"     = DUCKDB_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH                = SOURCE_DATE_EPOCH
    UBUNTU_SNAPSHOT                  = UBUNTU_SNAPSHOT
    SPARK_IMAGE                      = SPARK_IMAGE
    UV_IMAGE                         = UV_IMAGE
    SPARK_VERSION                    = SPARK_VERSION
    PYTHON_VERSION                   = PYTHON_VERSION
    PYTHON_STANDALONE_RELEASE        = PYTHON_STANDALONE_RELEASE
    PYTHON_STANDALONE_SHA256_X86_64  = PYTHON_STANDALONE_SHA256_X86_64
    PYTHON_STANDALONE_SHA256_AARCH64 = PYTHON_STANDALONE_SHA256_AARCH64
    HADOOP_VERSION                   = HADOOP_VERSION
    HADOOP_AWS_VERSION               = HADOOP_AWS_VERSION
    HADOOP_AWS_SHA256                = HADOOP_AWS_SHA256
    AWS_SDK_BUNDLE_VERSION           = AWS_SDK_BUNDLE_VERSION
    AWS_SDK_BUNDLE_SHA256            = AWS_SDK_BUNDLE_SHA256
    ANALYTICS_ACCELERATOR_S3_VERSION = ANALYTICS_ACCELERATOR_S3_VERSION
    ANALYTICS_ACCELERATOR_S3_SHA256  = ANALYTICS_ACCELERATOR_S3_SHA256
    DUCKDB_VERSION                   = DUCKDB_VERSION
    DUCKDB_HTTPFS_SHA256_X86_64      = DUCKDB_HTTPFS_SHA256_X86_64
    DUCKDB_HTTPFS_SHA256_AARCH64     = DUCKDB_HTTPFS_SHA256_AARCH64
    DUCKDB_TPCH_SHA256_X86_64        = DUCKDB_TPCH_SHA256_X86_64
    DUCKDB_TPCH_SHA256_AARCH64       = DUCKDB_TPCH_SHA256_AARCH64
  }
}

# Unity Catalog server (task 5.3, profile `uc`, a proof of concept): the jars of the pinned upstream image on the patched
# Temurin JRE of the Hive Metastore image. Not in the "stack" group; `just up uc` builds it.
target "unitycatalog" {
  inherits   = ["_common"]
  dockerfile = "images/unitycatalog/Dockerfile"
  tags       = ["flumendata.local/unitycatalog:${UNITYCATALOG_VERSION}"]
  output     = ["type=docker,rewrite-timestamp=true"]
  labels = {
    "org.opencontainers.image.title"       = "FlumenData Unity Catalog"
    "org.opencontainers.image.version"     = UNITYCATALOG_VERSION
    "org.opencontainers.image.revision"    = GIT_REVISION
    "io.flumendata.component.unitycatalog" = UNITYCATALOG_VERSION
  }
  args = {
    SOURCE_DATE_EPOCH       = SOURCE_DATE_EPOCH
    UBUNTU_SNAPSHOT         = UBUNTU_SNAPSHOT
    UNITYCATALOG_IMAGE      = UNITYCATALOG_IMAGE
    UNITYCATALOG_VERSION    = UNITYCATALOG_VERSION
    HIVE_RUNTIME_BASE_IMAGE = HIVE_RUNTIME_BASE_IMAGE
  }
}

# Regenerates images/<IMAGE_DIR>/uv.lock (`just lock <image> [uv lock args]`). Not
# part of the default group. uv runs in a container built from PYTHON_SLIM_IMAGE
# (the Python of PYTHON_VERSION) with the uv binary copied from UV_IMAGE (which has
# no shell or Python), so the lock does not depend on any host tool. Every image
# with a pyproject.toml reuses this one target. The lock file is written into
# images/<IMAGE_DIR>/ owned by the user who runs the build.
target "lock" {
  context    = "."
  dockerfile = "images/lock.Dockerfile"
  target     = "out"
  output     = ["type=local,dest=images/${IMAGE_DIR}"]
  attest     = ["type=provenance,disabled=true", "type=sbom,disabled=true"]
  args = {
    PYTHON_SLIM_IMAGE = PYTHON_SLIM_IMAGE
    UV_IMAGE          = UV_IMAGE
    IMAGE_DIR         = IMAGE_DIR
    UV_LOCK_ARGS      = UV_LOCK_ARGS
  }
}
