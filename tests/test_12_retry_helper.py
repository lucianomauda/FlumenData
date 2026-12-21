"""The helpers of the example DAGs (dags/fd_lib/spark.py), without Airflow: the retry on Delta conflicts and the
session of the one writer. dags/ is mounted read-only at /dags in the tests container (compose/tests.yaml; the DAG
processor reads dags/, so no test file may live there), and these tests FAIL, not skip, when it is not.

* Only the Delta conflict errors are repeated, at most 3 times (4 calls in all), and the decision reads the error
  CLASS the exception carries, never its text: a RuntimeError whose message says DELTA_CONCURRENT_APPEND is not
  repeated, a conflict with a sub-class (DELTA_CONCURRENT_APPEND.WITHOUT_HINT) is. The list was read from the jar
  of one Delta version: the test fails when the stack runs another one.
* One test provokes REAL conflicts on a Delta table through Spark Connect (several writers on one file) and
  checks that the class arrives as the helper expects: the set of classes is not only read from the jar, it is
  seen working.
* The writer's session: a new writer releases the session of the last one (the server then refuses that id for
  good), stores a new id in the Variable, and a session that is already released is one log line, not an error.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import os
import signal
import sys
import time
import types
import uuid
from pathlib import Path

import pyspark.sql
import pytest
from pyspark.errors import PySparkException
from pyspark.errors.exceptions.connect import UnknownException
from pyspark.sql import SparkSession

DAGS = Path("/dags")
MOUNTED = (DAGS / "fd_lib" / "spark.py").is_file()
if MOUNTED:
    sys.path.insert(0, str(DAGS))
    from fd_lib import spark as fd  # noqa: E402


@pytest.fixture(autouse=True)
def _dags_are_mounted():
    assert MOUNTED, "dags/ is not mounted at /dags: the tests container needs `./dags:/dags:ro` (compose/tests.yaml)"

EXPECTED_CONFLICTS = {
    "DELTA_CONCURRENT_APPEND",
    "DELTA_CONCURRENT_DELETE_DELETE",
    "DELTA_CONCURRENT_DELETE_READ",
    "DELTA_CONCURRENT_TRANSACTION",
    "DELTA_CONCURRENT_WRITE",
    "DELTA_METADATA_CHANGED",
    "DELTA_PROTOCOL_CHANGED",
    "DELTA_CONFLICTING_METADATA_DOMAIN",
}


def failure(error_class: str | None, message: str = "boom") -> Exception:
    """What the Connect client raises for a server error that carries `error_class`."""
    return UnknownException(message, errorClass=error_class, messageParameters={"k": "v"} if error_class else None)


class Flaky:
    """A call that raises `errors` in turn, then returns "ok"; counts its calls."""

    def __init__(self, *errors: Exception):
        self.errors, self.calls = list(errors), 0

    def __call__(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def run(call, **kwargs):
    pauses: list[float] = []
    messages: list[str] = []
    try:
        result = fd.retry_on_delta_conflict(call, sleep=pauses.append, log=messages.append, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return exc, pauses, messages
    return result, pauses, messages


def test_the_list_of_conflicts_was_read_from_the_delta_version_of_the_stack():
    assert os.environ.get("DELTA_VERSION"), "DELTA_VERSION is not set in the tests container (compose/tests.yaml)"
    assert os.environ["DELTA_VERSION"] == fd.DELTA_VERSION_OF_THE_LIST, (
        f"the stack runs Delta {os.environ['DELTA_VERSION']}, but DELTA_CONFLICT_CLASSES (dags/fd_lib/spark.py) was "
        f"read from Delta {fd.DELTA_VERSION_OF_THE_LIST}: read the subclasses of DeltaConcurrentModificationException "
        "and their error classes from the new delta-spark jar, update the list, DELTA_VERSION_OF_THE_LIST and "
        "EXPECTED_CONFLICTS here"
    )


def test_the_conflict_classes_are_the_ones_read_from_the_jar():
    assert set(fd.DELTA_CONFLICT_CLASSES) == EXPECTED_CONFLICTS
    assert fd.CONFLICT_RETRIES == 3


@pytest.mark.parametrize("cls", sorted(EXPECTED_CONFLICTS))
def test_every_conflict_class_is_repeated_with_or_without_a_sub_class(cls):
    for name in (cls, cls + ".WITHOUT_HINT", cls + ".WITH_PARTITION_HINT"):
        call = Flaky(failure(name))
        result, pauses, _ = run(call)
        assert result == "ok" and call.calls == 2, name
        assert pauses == [5.0], name


def test_it_stops_after_three_repeats_and_raises_the_last_conflict():
    call = Flaky(*[failure("DELTA_CONCURRENT_APPEND.WITHOUT_HINT", f"c{i}") for i in range(10)])
    result, pauses, messages = run(call)
    assert isinstance(result, UnknownException) and "c3" in str(result), result
    assert call.calls == 4, "the first call and three repeats"
    assert pauses == [5.0, 10.0, 15.0]
    assert len(messages) == 3


def test_three_conflicts_and_then_success_is_a_success():
    call = Flaky(*[failure("DELTA_CONCURRENT_WRITE") for _ in range(3)])
    result, pauses, _ = run(call)
    assert result == "ok" and call.calls == 4 and pauses == [5.0, 10.0, 15.0]


@pytest.mark.parametrize(
    "error",
    [
        failure("TABLE_OR_VIEW_NOT_FOUND"),
        failure("DELTA_CONCURRENT_IDENTITY_COLUMN_SERVICE_TIMEOUT"),  # a Delta error, but not a commit conflict
        failure("DELTA_CONCURRENT_APPENDS"),  # a longer name is not the class
        failure(None, "Transaction conflict detected. DELTA_CONCURRENT_APPEND ConcurrentAppendException"),
        RuntimeError("DELTA_CONCURRENT_APPEND: a concurrent operation added data (text only)"),
        ValueError("DELTA_METADATA_CHANGED"),
        KeyboardInterrupt(),
    ],
    ids=["analysis", "identity-col", "longer-name", "text-in-spark", "text-in-runtime", "text-in-value", "interrupt"],
)
def test_anything_that_is_not_a_conflict_fails_at_once(error):
    call = Flaky(error)
    try:
        fd.retry_on_delta_conflict(call, sleep=lambda s: pytest.fail("it must not wait"), log=lambda m: None)
    except BaseException as exc:  # noqa: BLE001
        assert exc is error
    else:
        pytest.fail("the error was swallowed")
    assert call.calls == 1


def test_the_connect_url_carries_the_session_id_only_when_given():
    sid = str(uuid.uuid4())
    assert fd.connect_url(sid, "sc://spark-connect:15002") == f"sc://spark-connect:15002/;session_id={sid}"
    assert fd.connect_url(sid, "sc://spark-connect:15002/") == f"sc://spark-connect:15002/;session_id={sid}"
    assert fd.connect_url(None, "sc://spark-connect:15002/") == "sc://spark-connect:15002"


# ---- the session of the one writer --------------------------------------------------------------------------


class FakeVariable:
    """What `airflow.sdk.Variable` offers these helpers: get(key, default=) and set(key, value)."""

    def __init__(self, value: str | None = None):
        self.value = value

    def get(self, key, default=None):
        assert key == fd.WRITER_VARIABLE
        return self.value if self.value is not None else default

    def set(self, key, value):
        assert key == fd.WRITER_VARIABLE
        self.value = value

    def delete(self, key):
        assert key == fd.WRITER_VARIABLE
        self.value = None


def no_wait(seconds):
    """A `sleep` for the tests that use the real server: never wait for real."""


class Steps:
    """Fake release and sleep that record the order of the steps of claim_writer_session."""

    def __init__(self, variable, interrupted=2):
        self.variable, self.interrupted, self.steps = variable, interrupted, []

    def release(self, sid):
        self.steps.append(("release", sid, self.variable.value))
        return self.interrupted

    def sleep(self, seconds):
        self.steps.append(("sleep", seconds, self.variable.value))


def test_a_writer_that_finds_the_variable_releases_then_records_its_own_id_then_waits():
    old = str(uuid.uuid4())
    variable, log = FakeVariable(old), []
    fake = Steps(variable)
    new = fd.claim_writer_session(log.append, variable, release=fake.release, sleep=fake.sleep)
    # the old id is on record while it is released, the new one BEFORE the wait: a writer that comes during the wait
    # must find (and release) the one that waits
    assert fake.steps == [("release", old, old), ("sleep", fd.SETTLE_SECONDS, new)]
    assert fd.SETTLE_SECONDS == 30 and new != old and variable.value == new
    assert len(log) == 1 and old in log[0] and "2 operation(s)" in log[0] and "30 s" in log[0], log


def test_a_writer_that_finds_no_variable_does_not_wait():
    variable, log = FakeVariable(), []
    fake = Steps(variable)
    new = fd.claim_writer_session(log.append, variable, release=fake.release, sleep=fake.sleep)
    assert fake.steps == [] and log == [] and variable.value == new


def test_the_variable_is_gone_after_a_clean_end_and_present_after_a_failure():
    class Spark:
        stopped = False

        def __init__(self, session_id):
            self.session_id = session_id

        def stop(self):
            self.stopped = True

    variable = FakeVariable()
    fake = Steps(variable)
    fd.claim_writer_session(print, variable, release=fake.release, sleep=fake.sleep)
    assert variable.value is not None  # the writer works: on record
    spark = Spark(variable.value)
    fd.finish_writer(spark, variable=variable)  # a clean end
    assert variable.value is None and spark.stopped
    fd.finish_writer(sid=fd.claim_writer_session(print, variable), variable=variable)  # a writer without a session
    assert variable.value is None
    fd.claim_writer_session(print, variable, release=fake.release, sleep=fake.sleep)
    # a writer that fails or is killed never reaches finish_writer: the Variable stays for the next one
    assert variable.value is not None
    nxt = Steps(variable)
    fd.claim_writer_session(print, variable, release=nxt.release, sleep=nxt.sleep)
    assert [s[0] for s in nxt.steps] == ["release", "sleep"]


def test_a_writer_that_ends_late_does_not_delete_the_id_of_the_next_one():
    other = str(uuid.uuid4())
    variable = FakeVariable(other)
    fd.finish_writer(sid=str(uuid.uuid4()), variable=variable)
    assert variable.value == other


def test_a_stop_during_the_wait_ends_the_task_although_the_handler_of_airflow_returns():
    """Airflow's handler of SIGTERM calls on_kill and returns: without stop_ends_the_wait() the sleep would go on, and
    a task marked failed during its wait would write afterwards."""
    old, seen = str(uuid.uuid4()), []
    variable = FakeVariable(old)

    def returns(signum, frame):
        seen.append(signum)

    def stopped_while_waiting(seconds):
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.2)  # the handler runs here at the latest
        seen.append("the wait went on")

    before = signal.signal(signal.SIGTERM, returns)
    try:
        with pytest.raises(SystemExit) as stop:
            fd.claim_writer_session(print, variable, release=lambda sid: 0, sleep=stopped_while_waiting)
        assert stop.value.code == 128 + signal.SIGTERM and seen == []
        assert signal.getsignal(signal.SIGTERM) is returns, "the handler of Airflow is back after the wait"
        assert variable.value not in (None, old), "the id of the one that waited is on record for the next writer"
        variable.value = old
        with pytest.raises(SystemExit):  # the same while it releases the session of the last writer
            fd.claim_writer_session(print, variable, release=stopped_while_waiting, sleep=no_wait)
        assert seen == [] and variable.value == old, "the next writer finds the same session and releases it again"
    finally:
        signal.signal(signal.SIGTERM, before)


def open_session(sid: str) -> SparkSession:
    """A session of its own with this id (never the shared `spark` fixture) that has done some work."""
    session = SparkSession.builder.remote(fd.connect_url(sid)).create()
    assert session.range(3).count() == 3
    return session


def refused_as_closed(sid: str) -> bool:
    """True when the server refuses this session id because its session was released."""
    other = SparkSession.builder.remote(fd.connect_url(sid)).create()
    try:
        other.range(1).count()
    except Exception as exc:  # noqa: BLE001
        return (fd.error_class(exc) or "").startswith("INVALID_HANDLE.SESSION_CLOSED")
    finally:
        with contextlib.suppress(Exception):
            other.stop()
    return False


def test_a_new_writer_releases_the_session_of_the_last_one_and_the_server_refuses_it_afterwards():
    variable, log = FakeVariable(), []
    first = fd.claim_writer_session(log.append, variable, sleep=no_wait)
    assert uuid.UUID(first).version == 4 and variable.value == first and log == []  # nobody to release
    last = open_session(first)  # the first writer works, and is cut off (never finishes)
    second = fd.claim_writer_session(log.append, variable, sleep=no_wait)
    assert second != first and variable.value == second, "the new id is on record"
    assert any(first in line and "released" in line for line in log), log
    assert refused_as_closed(first), "a client that is still alive must not be able to start anything more"
    try:
        with pytest.raises(PySparkException):
            last.range(1).count()
    finally:
        with contextlib.suppress(Exception):
            last.stop()  # never leave a released session as the process's default: the `spark` fixture would get it
    third = fd.claim_writer_session(log.append, variable, sleep=no_wait)  # `second` opened no session
    assert third not in (first, second) and variable.value == third


def test_a_session_that_is_already_released_is_reported_as_none_not_an_error():
    sid = str(uuid.uuid4())
    open_session(sid).stop()
    assert fd.release_session(sid) is None
    live = str(uuid.uuid4())
    session = open_session(live)
    try:
        assert fd.release_session(live) == 0  # nothing was running: 0 operations interrupted
        assert fd.release_session(live) is None
    finally:
        with contextlib.suppress(Exception):
            session.stop()  # never leave a released session as the process's default (the `spark` fixture)


def test_something_that_is_not_a_session_id_is_logged_and_ignored():
    variable, log = FakeVariable("not-a-uuid"), []
    new = fd.claim_writer_session(log.append, variable, sleep=no_wait)
    assert uuid.UUID(new) and variable.value == new
    assert len(log) == 1 and "not-a-uuid" in log[0], log


@pytest.mark.parametrize("fails", ["interruptAll", "release_session"])
def test_an_error_that_is_not_a_released_session_fails_and_never_says_released(monkeypatch, fails):
    def answer(name):
        if name == fails:
            raise failure("INVALID_HANDLE.OPERATION_NOT_FOUND", "the server did not answer as it should")
        return []

    class Client:
        def release_session(self):
            answer("release_session")

    class Session:
        client = Client()

        def interruptAll(self):  # noqa: N802
            return answer("interruptAll")

        def stop(self):
            pass

    class Builder:
        def remote(self, url):
            return self

        def create(self):
            return Session()

    class FakeSparkSession:
        builder = Builder()

    monkeypatch.setattr(pyspark.sql, "SparkSession", FakeSparkSession)  # release_session imports it when it runs
    with pytest.raises(UnknownException):
        fd.release_session(str(uuid.uuid4()), sleep=no_wait)


def test_a_release_that_fails_while_the_server_closes_the_session_is_asked_again(monkeypatch):
    """Closing a session stops its pipeline, which fails when the interrupt has already closed the event channel
    ("Cannot send event after shutdown"). The session is closed all the same: the second attempt says so."""
    answers = [
        ("interruptAll", ["operation 1"]),
        ("release_session", failure("SPARK_CONNECT_ILLEGAL_STATE.STREAM_LIFECYCLE_EVENT_SEND_AFTER_SHUTDOWN", "late")),
        ("interruptAll", failure("INVALID_HANDLE.SESSION_CLOSED", "the session was closed")),
    ]

    def answer(name):
        expected, result = answers.pop(0)
        assert name == expected
        if isinstance(result, Exception):
            raise result
        return result

    class Session:
        client = types.SimpleNamespace(release_session=lambda: answer("release_session"))

        def interruptAll(self):  # noqa: N802
            return answer("interruptAll")

        def stop(self):
            pass

    builder = types.SimpleNamespace(remote=lambda url: types.SimpleNamespace(create=Session))
    monkeypatch.setattr(pyspark.sql, "SparkSession", types.SimpleNamespace(builder=builder))
    waits: list[float] = []
    assert fd.release_session(str(uuid.uuid4()), sleep=waits.append) == 1, "one operation was interrupted"
    assert answers == [] and waits == [fd.RELEASE_PAUSE]


def test_real_delta_conflicts_arrive_with_a_class_the_helper_repeats(spark, mdb):
    """Several writers update the same one-file table at once through Spark Connect: some commits lose and fail
    with a Delta conflict, and the class of THAT error, as the client sees it, must be one the helper repeats."""
    table = f"{mdb}.conflict_{uuid.uuid4().hex[:6]}"
    spark.sql(f"CREATE TABLE {table} (id BIGINT, v BIGINT) USING delta")
    spark.sql(f"INSERT INTO {table} VALUES (1, 0), (2, 0), (3, 0)")
    seen: list[BaseException] = []

    def update(_):
        try:
            spark.newSession().sql(f"UPDATE {table} SET v = v + 1").collect()
        except Exception as exc:  # noqa: BLE001
            seen.append(exc)

    for _round in range(6):
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            list(pool.map(update, range(8)))
        if seen:
            break
    assert seen, "8 concurrent UPDATEs of one file in 6 rounds produced no conflict: the test proves nothing"
    classes = {fd.error_class(e) for e in seen}
    assert all(fd.is_delta_conflict(e) for e in seen), f"errors that are not Delta conflicts: {classes}"
    assert {c.split(".")[0] for c in classes if c} <= EXPECTED_CONFLICTS, classes
