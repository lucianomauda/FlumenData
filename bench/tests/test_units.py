"""Unit tests of the harness pieces that need no engine: scenarios, secrets, the query catalogue, the validation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import pytest
from flumendata_bench import __version__, catalogue, redact, validate
from flumendata_bench.scenario import Scenario
from flumendata_bench.source import DataSource, S3Settings, scale_label

BENCH_DIR = Path(__file__).resolve().parents[1]


def test_scenarios():
    assert Scenario.parse("4x4").cpus == 4
    assert Scenario.parse("8x8").memory_bytes == 8 * 2**30
    assert Scenario.parse("4x4").engine_memory_mib == 3072
    for bad in ("4", "x4", "0x4", "4x0", "4x4x4", "four"):
        with pytest.raises(ValueError):
            Scenario.parse(bad)


def test_thread_environment(monkeypatch):
    Scenario.parse("3x3").apply_thread_environment()
    assert os.environ["POLARS_MAX_THREADS"] == "3"
    assert os.environ["TOKIO_WORKER_THREADS"] == "3"
    Scenario.parse("2x2").apply_thread_environment()


def test_data_source_layout():
    s3 = S3Settings("http://rustfs:9000", "bench", "us-east-1", "KEYKEYKEY1", "SECRETSECRET1")
    source = DataSource.rustfs(1, s3)
    assert source.file("lineitem") == "s3://bench/tpch/sf1/lineitem/lineitem.parquet"
    assert source.directory("orders") == "s3://bench/tpch/sf1/orders/"
    assert source.metastore_database == "bench_tpch_sf1"
    assert scale_label(10.0) == "10" and scale_label(0.01) == "0.01"
    assert "SECRETSECRET1" not in repr(s3) and "KEYKEYKEY1" not in repr(s3)
    assert "SECRETSECRET1" not in repr(source)


def test_scrub():
    redact.register("TOPSECRETVALUE")
    assert "TOPSECRETVALUE" not in redact.scrub("x TOPSECRETVALUE y")
    assert "TOPSECRETVALUE" not in redact.describe_error(RuntimeError("boom TOPSECRETVALUE"))


def test_query_files_and_lists():
    for n in catalogue.QUERY_IDS:
        text = catalogue.sql_text(n)
        assert text.lower().startswith(("select", "with")) and ";" not in text
    assert catalogue.parse_query_list("1,3,5-7") == [1, 3, 5, 6, 7]
    assert catalogue.parse_query_list("all") == list(range(1, 23))
    with pytest.raises(ValueError):
        catalogue.parse_query_list("0-3")
    with pytest.raises(ValueError):
        catalogue.parse_query_list("23")


HEADER_Q3 = "l_orderkey|revenue|o_orderdate|o_shippriority\n"
ANSWER_Q3 = HEADER_Q3 + "1|100.50|1995-01-01|0\n2|100.50|1995-01-02|0\n3|90.00|1995-02-01|0"


def test_compare_exact_and_tolerance():
    rows = [(1, Decimal("100.50"), "1995-01-01", 0), (2, 100.5000001, "1995-01-02", 0), (3, 90.0, "1995-02-01", 0)]
    cols = ["l_orderkey", "revenue", "o_orderdate", "o_shippriority"]
    assert validate.compare(3, cols, rows, ANSWER_Q3).passed
    rows[2] = (3, 90.02, "1995-02-01", 0)  # two cents off
    verdict = validate.compare(3, cols, rows, ANSWER_Q3)
    assert not verdict.passed and "revenue" in verdict.detail
    assert not validate.compare(3, cols, rows[:2], ANSWER_Q3).passed  # row count
    assert not validate.compare(3, ["a", "b", "c", "d"], rows, ANSWER_Q3).passed  # names


def test_compare_ties():
    cols = ["l_orderkey", "revenue", "o_orderdate", "o_shippriority"]
    # equal keys (revenue 100.50, same date) may come in either order inside a tie group
    answer = HEADER_Q3 + "1|100.50|1995-01-01|0\n2|100.50|1995-01-01|0\n3|90.00|1995-02-01|0"
    swapped = [(2, 100.5, "1995-01-01", 0), (1, 100.5, "1995-01-01", 0), (3, 90.0, "1995-02-01", 0)]
    assert validate.compare(3, cols, swapped, answer).passed
    wrong = [(2, 100.5, "1995-01-01", 0), (9, 100.5, "1995-01-01", 0), (3, 90.0, "1995-02-01", 0)]
    assert not validate.compare(3, cols, wrong, answer).passed  # a tie group that is not cut must match as a set
    # the group that the LIMIT cuts (Q3 has LIMIT 10): any member is a correct answer
    ten = "\n".join(f"{i}|50.00|1995-03-01|0" for i in range(10))
    cut = [(100 + i, 50.0, "1995-03-01", 0) for i in range(10)]
    verdict = validate.compare(3, cols, cut, HEADER_Q3 + ten)
    assert verdict.passed and verdict.ties_relaxed


def test_compare_null_and_names():
    assert validate.compare(17, ["avg_yearly"], [(None,)], "avg_yearly\n\n").passed
    assert not validate.compare(17, ["avg_yearly"], [(0,)], "avg_yearly\n\n").passed
    answer = "c_name|c_custkey|o_orderkey|o_orderdate|o_totalprice|sum\nx|1|2|1995-01-01|10.00|301.00"
    cols = ["c_name", "c_custkey", "o_orderkey", "o_orderdate", "o_totalprice", "sum_l_quantity"]
    assert validate.compare(18, cols, [("x", 1, 2, "1995-01-01", 10.0, 301.0)], answer).passed


def test_compare_two_engines_with_the_q18_alias():
    cols = ["c_name", "c_custkey", "o_orderkey", "o_orderdate", "o_totalprice", "sum_l_quantity"]
    one = [("x", 1, 2, "1995-01-01", Decimal("10.00"), Decimal("301.00"))]
    two = [("x", 1, 2, "1995-01-01", 10.0, 301.0)]
    assert validate.compare_results(18, cols, two, cols, one).passed
    bad = [("x", 1, 2, "1995-01-01", 10.0, 302.0)]
    assert not validate.compare_results(18, cols, bad, cols, one).passed


def test_cli_lists_engines():
    command = [sys.executable, "-m", "flumendata_bench", "engines"]
    done = subprocess.run(command, cwd=BENCH_DIR, capture_output=True, text=True, check=True)
    names = ["spark_connect", "spark_local", "sail", "duckdb", "datafusion", "daft", "polars", "pandas", "trino"]
    assert done.stdout.split()[:9] == names


def _run_cli(*arguments, env=None):
    return subprocess.run(
        [sys.executable, "-m", "flumendata_bench", *arguments],
        cwd=BENCH_DIR, capture_output=True, text=True, env={**os.environ, **(env or {})}, check=False, timeout=900,
    )


def _records(done):
    return [json.loads(line) for line in done.stdout.splitlines()]


def test_cli_run_prints_json_lines_with_run_kinds(data_dir):
    done = _run_cli(
        "run", "--engine", "duckdb", "--scale", "0.01", "--queries", "1,6", "--reps", "2", "--scenario", "2x2",
        "--data-dir", str(data_dir), env={"OTEL_EXPORTER_OTLP_ENDPOINT": "unix:///nonexistent"},
    )
    assert done.returncode == 0
    lines = _records(done)
    seen = [(r["query"], r["rep"], r["run_kind"]) for r in lines]
    # in one process only the first execution is cold; the first of a later query is not
    assert seen == [(1, 1, "cold"), (1, 2, "warm"), (6, 1, "first_of_query"), (6, 2, "warm")]
    assert all(r["status"] == "ok" and r["validation"]["status"] == "pass" for r in lines)
    assert all(r["wall_s"] > 0 and r["settings"]["threads"] == "2" for r in lines)


def test_cli_isolate_makes_every_query_cold(data_dir):
    done = _run_cli(
        "run", "--engine", "duckdb", "--scale", "0.01", "--queries", "1,6", "--reps", "2", "--scenario", "2x2",
        "--data-dir", str(data_dir), "--isolate", "--timeout", "300",
    )
    assert done.returncode == 0
    seen = [(r["query"], r["rep"], r["run_kind"]) for r in _records(done)]
    assert seen == [(1, 1, "cold"), (1, 2, "warm"), (6, 1, "cold"), (6, 2, "warm")]


def test_every_line_carries_the_fairness_and_provenance_fields(data_dir):
    done = _run_cli("run", "--engine", "pandas", "--scale", "0.01", "--queries", "11", "--scenario", "2x2",
                    "--data-dir", str(data_dir))
    assert done.returncode == 0
    (record,) = _records(done)
    assert record["data_access"] == "in_memory" and record["money_type"] == "float64"
    # measured from the test container's own cgroup (2x2 here is not what the container has): a bool, or null
    assert record["source"] == str(Path(data_dir).resolve()) and record["scenario_applied"] in (True, False, None)
    assert record["query_variant"] is None
    assert record["harness_version"] == __version__
    for field in ("queries_sha256", "package_sha256"):
        assert len(record[field]) == 64
    done = _run_cli("run", "--engine", "daft", "--scale", "0.01", "--queries", "21", "--scenario", "2x2",
                    "--data-dir", str(data_dir))
    (record,) = _records(done)
    assert record["query_variant"] == "daft/q21.sql" and record["data_access"] == "in_memory"
    assert record["settings"]["telemetry_opt_out"]["DO_NOT_TRACK"] == "true"


def test_polars_computes_money_as_decimal_by_default_and_float64_on_request(data_dir):
    exact = _records(_run_cli("run", "--engine", "polars", "--scale", "0.01", "--queries", "1", "--scenario", "2x2",
                              "--data-dir", str(data_dir)))[0]
    cheap = _records(_run_cli("run", "--engine", "polars_float64", "--scale", "0.01", "--queries", "1",
                              "--scenario", "2x2", "--data-dir", str(data_dir)))[0]
    assert exact["money_type"] == "decimal" and exact["settings"]["money_type"] == "decimal(38,6)"
    assert cheap["money_type"] == "float64" and cheap["status"] == "ok"


def test_without_an_official_answer_the_status_is_unvalidated(data_dir):
    done = _run_cli("run", "--engine", "duckdb", "--scale", "0.01", "--queries", "6", "--scenario", "2x2",
                    "--data-dir", str(data_dir), "--no-validate")
    assert done.returncode == 0
    (record,) = _records(done)
    assert record["status"] == "unvalidated" and record["validation"]["status"] == "skipped"


def test_version_is_one_string():
    import tomllib

    with open(BENCH_DIR / "pyproject.toml", "rb") as handle:
        assert tomllib.load(handle)["project"]["version"] == __version__


def test_q11_fraction_follows_the_scale_factor():
    assert catalogue.q11_fraction(0.01) == catalogue.q11_fraction(1) == 0.0001
    assert catalogue.q11_fraction(10) == 0.00001
    assert "{q11_fraction}" not in catalogue.sql_text(11, None, 10)
    assert "0.00001" in catalogue.sql_text(11, None, 10) and "0.0001" in catalogue.sql_text(11, None, 1)


def test_effective_duckdb_configuration_is_closed():
    from flumendata_bench.engines.duckdb_engine import open_connection

    connection = open_connection(None, threads=2, memory_limit_mib=512)
    try:
        values = dict(connection.execute(
            "SELECT name, value FROM duckdb_settings() WHERE name IN ('autoinstall_known_extensions', "
            "'autoload_known_extensions', 'allow_unsigned_extensions', 'allow_community_extensions', "
            "'lock_configuration')"
        ).fetchall())
        assert values == {
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "allow_unsigned_extensions": "false",
            "allow_community_extensions": "false",
            "lock_configuration": "true",
        }
        with pytest.raises(Exception, match="(?i)lock"):
            connection.execute("SET autoinstall_known_extensions = true")
    finally:
        connection.close()


def test_scratch_fails_fast_without_a_volume(monkeypatch, tmp_path):
    from flumendata_bench.util import scratch_directory

    monkeypatch.delenv("FD_BENCH_SCRATCH", raising=False)
    with pytest.raises(RuntimeError, match="FD_BENCH_SCRATCH"):
        scratch_directory("x")
    monkeypatch.setenv("FD_BENCH_SCRATCH", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="not a directory"):
        scratch_directory("x")


def test_aws_environment_is_put_back(monkeypatch):
    from flumendata_bench.source import restore_environment

    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-9")
    s3 = S3Settings("http://rustfs:9000", "bench", "us-east-1", "keykeykey1", "secretsecret1")
    previous = s3.export_aws_environment()
    assert os.environ["AWS_ACCESS_KEY_ID"] == "keykeykey1"
    restore_environment(previous)
    assert "AWS_ACCESS_KEY_ID" not in os.environ and os.environ["AWS_REGION"] == "eu-west-9"


# The fake key sits in the endpoint host, so that the connection error of every engine names it: the test then proves
# that the harness scrubbed it ("***" in the record) and that neither stream carries it.
FAKE_KEY, FAKE_SECRET = "akiafakekey0001", "fakesecretvalue0002"
FAKE_ENV = {
    "BENCH_S3_ACCESS_KEY": FAKE_KEY,
    "BENCH_S3_SECRET_KEY": FAKE_SECRET,
    "BENCH_S3_ENDPOINT": f"http://{FAKE_KEY}.{FAKE_SECRET}.invalid:1",
}
SCRUBBED_ENGINES = ("duckdb", "polars", "datafusion")


def _assert_no_secret(done):
    for stream in (done.stdout, done.stderr):
        assert FAKE_KEY not in stream and FAKE_SECRET not in stream


@pytest.mark.parametrize(
    "engine",
    ["datafusion", "polars", "pandas", "daft", "duckdb",
     pytest.param("spark_local", marks=pytest.mark.slow), pytest.param("sail", marks=pytest.mark.slow)],
)
@pytest.mark.parametrize("isolate", [False, True], ids=["in-process", "isolate"])
def test_a_failing_run_is_a_result_and_hides_the_key(engine, isolate):
    arguments = ["run", "--engine", engine, "--scale", "1", "--queries", "6", "--scenario", "2x2", "--no-validate"]
    if isolate:
        arguments += ["--isolate", "--timeout", "120"]
    done = _run_cli(*arguments, env=FAKE_ENV)
    assert done.returncode == 1
    record = _records(done)[0]
    assert record["status"] == "error"
    if engine in SCRUBBED_ENGINES:
        assert "***" in record["error"]
    _assert_no_secret(done)


def test_agree_with_unreachable_storage_reports_errors_and_hides_the_key():
    done = _run_cli("agree", "--engines", "duckdb,datafusion", "--scale", "1", "--queries", "6", "--scenario", "2x2",
                    env=FAKE_ENV)
    assert done.returncode == 1
    (record,) = _records(done)
    assert record["agree"]["status"] == "error"
    _assert_no_secret(done)


def test_stderr_is_scrubbed_too():
    from flumendata_bench import cli

    code = (
        "import os, sys; from flumendata_bench import cli, redact; redact.register('fakestderrsecret9');"
        "cm = cli._scrubbed_stderr(); cm.__enter__();"
        "os.write(2, b'native says fakestderrsecret9 here\\n'); sys.stderr.write('python says fakestderrsecret9\\n');"
        "cm.__exit__(None, None, None)"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=BENCH_DIR, capture_output=True, text=True, check=True)
    assert "fakestderrsecret9" not in done.stderr and done.stderr.count("***") == 2
    assert cli.GOOD_STATUSES == ("ok", "unvalidated")


def test_a_childs_stderr_is_scrubbed_and_the_exit_does_not_wait_for_the_reader():
    code = (
        "import subprocess, sys, time; from flumendata_bench import cli, redact; redact.register('fakechildsecret7');"
        "cm = cli._scrubbed_stderr(); cm.__enter__(); out = cli._claim_stdout();"
        "subprocess.run([sys.executable, '-c', 'import sys; sys.stderr.write(\"child says fakechildsecret7\\\\n\")']);"
        "t = time.perf_counter(); cm.__exit__(None, None, None); print(time.perf_counter() - t, file=sys.stderr)"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=BENCH_DIR, capture_output=True, text=True, check=True)
    assert "fakechildsecret7" not in done.stderr and "child says ***" in done.stderr
    assert float(done.stderr.strip().splitlines()[-1]) < 2.0  # not the 5 s join timeout


def test_one_query_run_exits_well_under_the_reader_timeout(data_dir):
    started = time.perf_counter()
    done = _run_cli("run", "--engine", "duckdb", "--scale", "0.01", "--queries", "6", "--scenario", "2x2",
                    "--data-dir", str(data_dir))
    elapsed = time.perf_counter() - started
    assert done.returncode == 0
    assert elapsed < 4.5, f"the process took {elapsed:.1f} s (the scrubbing reader must end at end of file)"


def test_a_late_traceback_is_scrubbed():
    # Scenario.parse raises with the value in its message; the value is the fake key, which is in the environment.
    done = _run_cli("run", "--engine", "duckdb", "--scenario", FAKE_SECRET, "--scale", "1", "--queries", "6",
                    env=FAKE_ENV)
    assert done.returncode == 2
    assert FAKE_SECRET not in done.stderr and FAKE_SECRET not in done.stdout and "***" in done.stderr


def test_init_errors_have_one_line_per_query_with_the_fields():
    env = {"BENCH_S3_ACCESS_KEY": "", "BENCH_S3_SECRET_KEY": ""}  # the key is missing: the run cannot start
    done = _run_cli("run", "--engine", "daft", "--scale", "1", "--queries", "15,21", "--scenario", "2x2", "--isolate",
                    env=env)
    lines = _records(done)
    assert [r["query"] for r in lines] == [15, 21] and all(r["stage"] == "init" for r in lines)
    assert [r["query_variant"] for r in lines] == ["daft/q15.sql", "daft/q21.sql"]
    assert all(r["data_access"] == "in_memory" and r["money_type"] == "float64" and r["source"] is None for r in lines)


def test_scenario_is_measured_from_the_cgroup(tmp_path):
    four = Scenario.parse("4x4")
    (tmp_path / "cpu.max").write_text("400000 100000\n")
    (tmp_path / "memory.max").write_text(f"{4 * 2**30}\n")
    assert four.matches_cgroup(tmp_path) is True
    assert Scenario.parse("8x8").matches_cgroup(tmp_path) is False
    (tmp_path / "memory.max").write_text("max\n")  # no limit
    assert four.matches_cgroup(tmp_path) is False
    (tmp_path / "memory.max").write_text(f"{4 * 2**30}\n")
    (tmp_path / "cpu.max").write_text("max 100000\n")
    assert four.matches_cgroup(tmp_path) is False
    assert four.matches_cgroup(tmp_path / "missing") is None
    (tmp_path / "cpu.max").write_text("garbage\n")
    assert four.matches_cgroup(tmp_path) is None
