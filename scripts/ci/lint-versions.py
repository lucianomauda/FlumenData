#!/usr/bin/env python3
"""Lint versions.env (plan task 1.8, "versions.env lint").

Checks, with no dependency beyond the standard library:

* format: plain KEY=VALUE lines, no export, no quotes, no spaces around "=",
  comments only on their own lines, LF line endings, no duplicate keys;
* every ``*_IMAGE`` is ``<registry>/<repo>:<tag>@sha256:<64 hex>``;
* every ``*_SHA256*`` is 64 lowercase hex characters;
* every ``*_SNAPSHOT`` is ``YYYYMMDDTHHMMSSZ``;
* values written twice agree: ``<NAME>_VERSION`` against the tag of
  ``<NAME>_IMAGE``, Hadoop against hadoop-aws, the Scala/Spark suffix of the
  Maven artifacts, the Python minor of the CI tools and the Spark image locks,
  and ``pyspark-client`` against ``SPARK_VERSION``;
* renovate.json stays in step with versions.env (fail closed): every ``*_IMAGE`` is extracted
  by a manager, and every rule scoped to a package (versioning regex, ``allowedVersions``,
  ``matchCurrentValue``) accepts that package's current value.

Usage: lint-versions.py [path/to/versions.env]   (exit 1 on any finding)
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINE_RE = re.compile(r"^([A-Z][A-Z0-9_]*)=(\S*)$")
IMAGE_RE = re.compile(
    r"^(?P<repo>[a-z0-9][a-z0-9.\-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._\-]*)+)"
    r":(?P<tag>[A-Za-z0-9][A-Za-z0-9._\-]*)@sha256:(?P<digest>[0-9a-f]{64})$"
)
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
SNAPSHOT_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z$")
# Every key of versions.env is exported into the environment of docker, buildx and git by the
# build scripts (scripts/ci/build-plan.sh), so a key that changes how those tools or the shell
# behave must never be declared there. BUILDKIT_IMAGE is the one known, harmless exception.
DENIED_KEY_RE = re.compile(
    r"^(PATH|HOME|IFS|ENV|BASH_ENV|SHELLOPTS|BASHOPTS|TMPDIR|GODEBUG|LD_\w*"
    r"|DOCKER_HOST|DOCKER_CONTEXT|DOCKER_CONFIG|DOCKER_API_VERSION|DOCKER_CERT_PATH|DOCKER_TLS\w*"
    r"|DOCKER_DEFAULT_PLATFORM|DOCKER_CONTENT_TRUST\w*|BUILDX_\w*|BUILDKIT_\w*|GIT_\w*"
    r"|HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY|SSL_CERT_FILE|SSL_CERT_DIR)$",
    re.IGNORECASE,
)
ALLOWED_SENSITIVE_KEYS = {"BUILDKIT_IMAGE"}
# Fixture of the deny-list self-test (it runs with every lint of versions.env): these keys
# must be rejected, and the real, harmless keys next to them must not.
DENIED_FIXTURE = [
    *("PATH", "HOME", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "TMPDIR", "GODEBUG"),
    *("LD_PRELOAD", "LD_LIBRARY_PATH", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG"),
    *("DOCKER_API_VERSION", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY", "DOCKER_DEFAULT_PLATFORM"),
    *("DOCKER_CONTENT_TRUST", "DOCKER_CONTENT_TRUST_SERVER", "BUILDX_BUILDER", "BUILDKIT_HOST"),
    *("GIT_DIR", "GIT_CONFIG_GLOBAL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"),
    *("http_proxy", "https_proxy", "all_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR"),
]
ALLOWED_FIXTURE = ["BUILDKIT_IMAGE", "DOCKER_CE_VERSION", "UV_IMAGE", "PYTHON_VERSION", "PROXY_NOTE_IMAGE"]


def parse(path: Path, errors: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    first_seen: dict[str, int] = {}
    raw = path.read_bytes()
    if b"\r" in raw:
        errors.append(f"{path.name}: CRLF line endings; use LF")
    for n, line in enumerate(raw.decode("utf-8").split("\n"), start=1):
        line = line.rstrip("\r")
        if not line.strip() or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if not m:
            errors.append(
                f"{path.name}:{n}: not a plain KEY=VALUE line (no export, quotes, "
                f"spaces around '=' or trailing comments): {line!r}"
            )
            continue
        key, value = m.groups()
        if key in first_seen:
            errors.append(f"{path.name}:{n}: {key} is already defined on line {first_seen[key]}")
            continue
        if not value:
            errors.append(f"{path.name}:{n}: {key} is empty")
        if re.search(r"""["'#$`\\]""", value):
            errors.append(f"{path.name}:{n}: {key} contains a quote, '#', '$', backtick or backslash")
        first_seen[key] = n
        values[key] = value
    return values


def image_tag(values: dict[str, str], key: str) -> str | None:
    m = IMAGE_RE.match(values.get(key, ""))
    return m.group("tag") if m else None


def check_formats(values: dict[str, str], errors: list[str]) -> None:
    for key, value in values.items():
        if DENIED_KEY_RE.match(key) and key not in ALLOWED_SENSITIVE_KEYS:
            errors.append(f"{key}: a key that changes how the shell, docker, buildx or git behave when exported")
        if key.endswith("_IMAGE") and not IMAGE_RE.match(value):
            errors.append(f"{key}: expected <registry>/<repo>:<tag>@sha256:<64 hex>, got {value!r}")
        if "_SHA256" in key and not SHA_RE.match(value):
            errors.append(f"{key}: not 64 lowercase hex characters")
        if key.endswith("_SNAPSHOT") and not SNAPSHOT_RE.match(value):
            errors.append(f"{key}: expected YYYYMMDDTHHMMSSZ, got {value!r}")
        if "sha256:" in value and not key.endswith("_IMAGE"):
            errors.append(f"{key}: a digest belongs only in a *_IMAGE entry")


def selftest_denylist(errors: list[str]) -> None:
    """The deny-list rejects the fixture's forbidden keys and accepts its harmless ones."""
    for key in DENIED_FIXTURE:
        found: list[str] = []
        check_formats({key: "x"}, found)
        if not any("changes how the shell" in e for e in found):
            errors.append(f"deny-list self-test: {key} is not rejected")
    for key in ALLOWED_FIXTURE:
        found = []
        check_formats({key: "x"}, found)
        if any("changes how the shell" in e for e in found):
            errors.append(f"deny-list self-test: {key} is rejected but harmless")


def release_tuple(version: str) -> tuple[int, ...] | None:
    """The numeric release of a version ("3.4.0.post1" -> (3, 4, 0)), or None if it has none."""
    m = re.match(r"\d+(?:\.\d+)*", version)
    return tuple(int(part) for part in m.group().split(".")) if m else None


def is_newer(version: str, base: str) -> bool:
    """True if the numeric release of `version` is greater than the one of `base` ("1.10" > "1.9",
    "2.0" == "2.0.0"). A version without a numeric release is never newer."""
    new, old = release_tuple(version), release_tuple(base)
    if new is None or old is None:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


def selftest_upgrades(errors: list[str]) -> None:
    """An upgrade must be newer than the base version: numeric, not textual, comparison."""
    for version, base, newer in (
        ("1.10.0", "1.9.9", True),
        ("2.0", "1.99.99", True),
        ("3.0.1", "3.0.0", True),
        ("3.0.0", "3.0.0", False),
        ("2.0", "2.0.0", False),
        ("1.9.9", "1.10.0", False),
        ("46.0.0", "47.0.1", False),
        ("x", "1.0", False),
    ):
        if is_newer(version, base) != newer:
            errors.append(f"upgrade self-test: is_newer({version!r}, {base!r}) should be {newer}")


def expect(errors: list[str], ok: bool, message: str) -> None:
    if not ok:
        errors.append(message)


def first_number(tag: str) -> str | None:
    m = re.search(r"[0-9]+(?:\.[0-9]+)*", tag)
    return m.group(0) if m else None


def check_pairs(values: dict[str, str], errors: list[str]) -> None:
    get = values.get
    # <NAME>_VERSION against the tag of <NAME>_IMAGE (the tag contains the version).
    for name in ("UV", "SPARK", "HIVE", "AIRFLOW", "UNITYCATALOG", "SUPERSET", "PYTHON"):
        image = "PYTHON_SLIM_IMAGE" if name == "PYTHON" else f"{name}_IMAGE"
        version, tag = get(f"{name}_VERSION"), image_tag(values, image)
        if version is None or tag is None:
            errors.append(f"{name}_VERSION or {image} is missing")
            continue
        if name == "SUPERSET":
            # Exact: the tag is "<version>-pyNNN", so 6.1 or 1.0 must not pass for 6.1.0-py312.
            expect(
                errors,
                tag.split("-", 1)[0] == version,
                f"SUPERSET_VERSION={version} is not the version part of the tag of {image} ({tag})",
            )
            continue
        expect(
            errors,
            version in tag,
            f"{name}_VERSION={version} does not appear in the tag of {image} ({tag})",
        )

    expect(
        errors,
        get("HADOOP_VERSION") == get("HADOOP_AWS_VERSION"),
        "HADOOP_AWS_VERSION must equal HADOOP_VERSION (S3A is built against Hadoop internals)",
    )
    expect(
        errors,
        get("HIVE_HADOOP_VERSION") == get("HIVE_HADOOP_AWS_VERSION"),
        "HIVE_HADOOP_AWS_VERSION must equal HIVE_HADOOP_VERSION",
    )

    # Scala binary version and Spark minor in the Spark image tag and in the Maven artifacts.
    spark, scala = get("SPARK_VERSION", ""), get("SCALA_BINARY_VERSION", "")
    spark_minor = ".".join(spark.split(".")[:2])
    spark_tag = image_tag(values, "SPARK_IMAGE") or ""
    expect(errors, f"scala{scala}" in spark_tag, f"SPARK_IMAGE tag {spark_tag!r} lacks scala{scala}")
    for key, prefix in (
        ("DELTA_SPARK_ARTIFACT", "delta-spark"),
        ("UNITYCATALOG_SPARK_ARTIFACT", "unitycatalog-spark"),
    ):
        expect(
            errors,
            get(key) == f"{prefix}_{spark_minor}_{scala}",
            f"{key}={get(key)!r}, expected {prefix}_{spark_minor}_{scala} (SPARK_VERSION and SCALA_BINARY_VERSION)",
        )

    # Python minor: tag of the Airflow image and the standalone CPython are the same minor.
    py_minor = ".".join(get("PYTHON_VERSION", "").split(".")[:2])
    airflow_tag = image_tag(values, "AIRFLOW_IMAGE") or ""
    expect(
        errors,
        airflow_tag.endswith(f"python{py_minor}"),
        f"AIRFLOW_IMAGE tag {airflow_tag!r} does not end with python{py_minor} (PYTHON_VERSION)",
    )
    # The Python of the base image is exactly PYTHON_VERSION (checked by its tag above);
    # the Superset image is outside the rule (it never runs PySpark; see check_locks).


def check_superset_constraints(pyproject: Path, data: dict, values: dict[str, str], errors: list[str]) -> None:
    """base-packages.txt (the package list of the pinned base image) is the source of the
    constraint-dependencies of pyproject.toml, and it describes the SUPERSET_VERSION of versions.env."""
    base = pyproject.with_name("base-packages.txt")
    rel = pyproject.parent.relative_to(ROOT)
    if not base.is_file():
        errors.append(f"{rel}/base-packages.txt is missing")
        return
    pins = [ln.strip() for ln in base.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    unconstrained = {"apache-superset", "apache-superset-core"}
    # Security upgrades of base packages ([tool.flumendata] upgrades): exact pins that must also be
    # dependencies (so they are locked and installed), must be NEWER than the base version (else they
    # are not upgrades: drop them from the list) and are left out of the constraints (a constraint
    # would contradict them).
    base_versions = dict(p.split("==", 1) for p in pins)
    upgrades = data.get("tool", {}).get("flumendata", {}).get("upgrades", [])
    dependencies = data.get("project", {}).get("dependencies", [])
    upgrade_names = set()
    for pin in upgrades:
        name, _, version = pin.partition("==")
        upgrade_names.add(name)
        where = f"{rel}/pyproject.toml: upgrade {pin}"
        expect(errors, bool(version) and pin in dependencies, f"{where} is not a dependency")
        expect(errors, name in base_versions, f"{where} is not a package of the base image")
        if name in base_versions:
            expect(
                errors,
                is_newer(version, base_versions[name]),
                f"{where} is not newer than the base version {base_versions[name]} (drop it from upgrades)",
            )
    expect(
        errors,
        len(upgrade_names) == len(upgrades) and upgrades == sorted(upgrades),
        f"{rel}/pyproject.toml: [tool.flumendata] upgrades must be sorted and without duplicates",
    )
    expected = [p for p in pins if p.split("==")[0] not in unconstrained | upgrade_names]
    actual = data.get("tool", {}).get("uv", {}).get("constraint-dependencies", [])
    expect(
        errors,
        actual == expected,
        f"{rel}/pyproject.toml: constraint-dependencies differ from base-packages.txt minus the upgrades "
        "(python3 images/superset/list-packages.py --write-constraints)",
    )
    expect(
        errors,
        f"apache-superset=={values.get('SUPERSET_VERSION')}" in pins,
        f"{rel}/base-packages.txt: apache-superset is not {values.get('SUPERSET_VERSION')} (SUPERSET_VERSION): "
        "regenerate it from the pinned base image (see its header)",
    )


def check_locks(values: dict[str, str], errors: list[str]) -> None:
    py_minor = ".".join(values.get("PYTHON_VERSION", "").split(".")[:2])
    for pyproject in sorted(ROOT.glob("images/*/pyproject.toml")) + [ROOT / "tools/ci/pyproject.toml"]:
        if not pyproject.is_file():
            continue
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        rel = pyproject.relative_to(ROOT)
        requires = data.get("project", {}).get("requires-python", "")
        if pyproject.parent.name == "superset":
            # The Superset image runs the Python of its base image (the "-pyNNN" part of the
            # SUPERSET_IMAGE tag, 3.12 for 6.1.0-py312), not PYTHON_VERSION: it never runs PySpark.
            # The lock is made in the repository's Python container (PYTHON_VERSION), and uv wants
            # an interpreter that satisfies requires-python, so the bound is ">=" the Superset minor.
            m = re.search(r"-py([0-9])([0-9]+)$", image_tag(values, "SUPERSET_IMAGE") or "")
            want = f">={m.group(1)}.{m.group(2)}" if m else ""
            expect(
                errors,
                bool(want) and requires == want,
                f"{rel}: requires-python={requires!r}, expected {want!r} (the -pyNNN tag of SUPERSET_IMAGE)",
            )
            check_superset_constraints(pyproject, data, values, errors)
        else:
            expect(
                errors,
                requires == f"=={py_minor}.*",
                f"{rel}: requires-python={requires!r}, expected '=={py_minor}.*' (PYTHON_VERSION)",
            )
        for dep in data.get("project", {}).get("dependencies", []):
            if dep.startswith("pyspark-client"):
                expect(
                    errors,
                    dep.replace(" ", "") == f"pyspark-client=={values.get('SPARK_VERSION')}",
                    f"{rel}: {dep!r} must be pyspark-client=={values.get('SPARK_VERSION')} (SPARK_VERSION)",
                )
        if pyproject.parent.name == "bench":
            # DuckDB loads only extensions built for its own version, and the image bakes httpfs and tpch
            # with the checksums of DUCKDB_VERSION: the Python package, its lock and the pin must agree.
            want = f"duckdb=={values.get('DUCKDB_VERSION')}"
            deps = [d.replace(" ", "") for d in data.get("project", {}).get("dependencies", [])]
            expect(errors, want in deps, f"{rel}: dependencies must contain {want} (DUCKDB_VERSION)")
            bench_lock = pyproject.with_name("uv.lock")
            if bench_lock.is_file():
                m = re.search(r'name = "duckdb"\nversion = "([^"]+)"', bench_lock.read_text(encoding="utf-8"))
                expect(
                    errors,
                    bool(m) and m.group(1) == values.get("DUCKDB_VERSION"),
                    f"{bench_lock.relative_to(ROOT)}: duckdb {m.group(1) if m else None} != DUCKDB_VERSION",
                )
        if pyproject.parent.name == "airflow":
            # The Airflow image installs Airflow's own release, resolved against that release's official
            # constraints (images/airflow/gen-constraints.py): the pin, the constraints block and AIRFLOW_VERSION
            # must be one release, or a bump that forgot the block would pass every other check.
            want = f"apache-airflow=={values.get('AIRFLOW_VERSION')}"
            deps = [d.replace(" ", "") for d in data.get("project", {}).get("dependencies", [])]
            expect(errors, want in deps, f"{rel}: dependencies must contain {want} (AIRFLOW_VERSION)")
            block = pyproject.read_text(encoding="utf-8")
            m = re.search(r"^# source: \S*/constraints-([0-9.]+)/constraints-([0-9.]+)\.txt$", block, re.M)
            expect(
                errors,
                bool(m) and m.group(1) == values.get("AIRFLOW_VERSION") and m.group(2) == py_minor,
                f"{rel}: the constraints block is for {m.groups() if m else None}, expected "
                f"({values.get('AIRFLOW_VERSION')}, {py_minor}): run python3 images/airflow/gen-constraints.py",
            )
        lock = pyproject.with_name("uv.lock")
        if lock.is_file():
            text = lock.read_text(encoding="utf-8")
            m = re.search(r'^requires-python = "([^"]+)"', text, re.M)
            expect(errors, bool(m) and m.group(1) == requires, f"{lock.relative_to(ROOT)}: stale, run the lock script")
            m = re.search(r'name = "pyspark-client"\nversion = "([^"]+)"', text)
            if m:
                expect(
                    errors,
                    m.group(1) == values.get("SPARK_VERSION"),
                    f"{lock.relative_to(ROOT)}: pyspark-client {m.group(1)} != SPARK_VERSION",
                )
    check_bench_harness(values, py_minor, errors)


def check_bench_harness(values: dict[str, str], py_minor: str, errors: list[str]) -> None:
    """The harness (bench/) runs inside the engine-lab image and has no lock of its own: its Python matches
    PYTHON_VERSION, it declares no dependency (the image's uv.lock is the only lock) and there is no bench/uv.lock."""
    pyproject = ROOT / "bench" / "pyproject.toml"
    if not pyproject.is_file():
        return
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data.get("project", {})
    expect(
        errors,
        project.get("requires-python", "") == f"=={py_minor}.*",
        f"bench/pyproject.toml: requires-python={project.get('requires-python')!r}, expected '=={py_minor}.*' "
        "(PYTHON_VERSION)",
    )
    expect(
        errors,
        project.get("dependencies", None) == [],
        "bench/pyproject.toml: dependencies must be [] (the engines are locked in images/bench/uv.lock)",
    )
    expect(
        errors,
        data.get("tool", {}).get("uv", {}).get("managed") is False,
        "bench/pyproject.toml: [tool.uv] managed must be false (no project environment, no second lock)",
    )
    expect(errors, not (ROOT / "bench" / "uv.lock").exists(), "bench/uv.lock must not exist (use images/bench/uv.lock)")


def re2(pattern: str) -> re.Pattern[str]:
    """Compile a Renovate (RE2, JavaScript-style) regex; named groups become Python's."""
    if pattern.startswith("/") and pattern.endswith("/") and len(pattern) > 2:
        pattern = pattern[1:-1]
    return re.compile(re.sub(r"\(\?<([A-Za-z_]\w*)>", r"(?P<\1>", pattern))


def renovate_deps(config: dict, env_text: str) -> list[tuple[str, str, str]]:
    """(depName, currentValue, key) of every dependency the regex managers extract from versions.env."""
    deps = []
    for manager in config.get("customManagers", []):
        for pattern in manager.get("matchStrings", []):
            for m in re2(pattern).finditer(env_text):
                groups = m.groupdict()
                name = groups.get("depName") or manager.get("depNameTemplate", "")
                key = env_text[m.start() : m.end()].split("=", 1)[0]
                deps.append((name, groups.get("currentValue", ""), key))
    return deps


def package_matches(names: list[str], dep: str) -> bool:
    from fnmatch import fnmatchcase

    return any(fnmatchcase(dep, n.replace("**", "*")) for n in names)


def check_renovate(env_text: str, errors: list[str]) -> None:
    """Fail closed: a Renovate rule scoped to a package must accept the value versions.env has now.

    renovate.json repeats a few format facts of versions.env (tag suffixes such as
    -jre-noble). When versions.env moves to a form a rule no longer matches, Renovate
    would silently stop proposing updates for that package; this check makes it loud.
    """
    import json

    path = ROOT / "renovate.json"
    if not path.is_file():
        errors.append("renovate.json is missing")
        return
    config = json.loads(path.read_text(encoding="utf-8"))
    deps = renovate_deps(config, env_text)
    keys = {key for _, _, key in deps}
    # Every *_IMAGE entry must be extracted (the generic image manager), or it never gets updates.
    for line in env_text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*_IMAGE)=", line)
        if m and m.group(1) not in keys:
            errors.append(f"renovate.json: no manager extracts {m.group(1)} from versions.env")
    checked = 0
    for n, rule in enumerate(config.get("packageRules", [])):
        label = f"renovate.json packageRules[{n}]"
        for field in ("versioning", "allowedVersions", "matchCurrentValue", "matchPackageNames"):
            value = rule.get(field)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str) and re.search(r"\(\?[=!]|\(\?<[=!]", item):
                    errors.append(f"{label}: {field} uses a lookaround, which RE2 (Renovate) rejects")
        names = [*rule.get("matchPackageNames", []), *rule.get("matchDepNames", [])]
        scoped = (
            rule.get("versioning", "").startswith("regex:") or "allowedVersions" in rule or "matchCurrentValue" in rule
        )
        # A rule limited to files (a pyproject.toml) concerns the Python locks, not versions.env.
        if not scoped or not names or "*" in names or rule.get("matchFileNames"):
            continue
        current = re2(rule["matchCurrentValue"]) if "matchCurrentValue" in rule else None
        matching = [
            (d, v, k) for d, v, k in deps if package_matches(names, d) and (current is None or current.search(v))
        ]
        if not matching:
            errors.append(f"{label}: scoped to {names} but matches no dependency of versions.env (stale rule?)")
            continue
        for dep, value, key in matching:
            checked += 1
            if rule.get("versioning", "").startswith("regex:") and not re2(rule["versioning"][6:]).match(value):
                errors.append(f"{label}: versioning regex does not accept {key}={value} ({dep})")
            allowed = rule.get("allowedVersions")
            if isinstance(allowed, str) and allowed.startswith("/") and not re2(allowed).search(value):
                errors.append(f"{label}: allowedVersions {allowed} does not accept {key}={value} ({dep})")
    print(f"lint-versions: renovate.json: {checked} scoped rule/dependency pairs accept the current values")


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else ROOT / "versions.env"
    errors: list[str] = []
    values = parse(path, errors)
    check_formats(values, errors)
    selftest_denylist(errors)
    selftest_upgrades(errors)
    check_pairs(values, errors)
    if path.resolve() == (ROOT / "versions.env").resolve():
        check_locks(values, errors)
        check_renovate(path.read_text(encoding="utf-8"), errors)
    for e in errors:
        print(f"lint-versions: {e}", file=sys.stderr)
    if errors:
        print(f"lint-versions: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    images = sum(1 for k in values if k.endswith("_IMAGE"))
    print(f"lint-versions: ok ({len(values)} keys, {images} images)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
