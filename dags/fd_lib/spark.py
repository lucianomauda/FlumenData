"""What the DAGs that write Delta tables through Spark Connect have in common.

Three rules, each one from a measurement in task 3.2:

1. ONE WRITER AT A TIME. The pool `fd_writer` has one slot (airflow-init sets it on every `up`). Every task that
   writes a table, VACUUM and the benchmark trigger run in it. It protects only against other Airflow tasks: a
   notebook that writes at the same time is your responsibility.

2. A TASK THAT IS CUT OFF LEAVES ITS WRITE RUNNING. Killing a task (`docker compose stop`, a crash, an out-of-
   memory kill, "mark as failed") kills only the Spark Connect CLIENT. The server keeps the operation and finishes
   it, and the pool slot is free at once, so a new task could write together with the old one. Remedy: the
   Airflow Variable `fd_writer_session` exists only while a writer works, or after one was cut off: a writer that
   ends well releases its session and deletes it. A task that writes and finds it cancels what that session still
   runs (`interruptAll()`), releases it (the server never accepts a released id again, so a client that is still
   alive cannot start anything more), stores a new random id, and WAITS 30 s before it opens its own session with
   that id, because flows that are already writing still commit (measured: up to 6 s later). No Variable: no wait.
   The limit: a flow that needs longer than the wait can still commit after the new writer started. `check_gold`
   of the medallion DAG then fails on a repeated key in silver or gold (not in bronze: silver removes its
   duplicates), and a rerun repairs the tables. What the old writer committed stays: that is why every write is
   idempotent.

3. A DELTA CONFLICT IS REPEATED, ANYTHING ELSE FAILS. `retry_on_delta_conflict` repeats a call at most 3 times
   (4 calls in all), and only when the error is one of the conflict errors of Delta Lake. The class of the error
   is read from the exception (`getCondition()`), never from its text. Tasks that write have `retries=0`:
   Airflow's own retry would repeat ANY error.
"""

from __future__ import annotations

import contextlib
import os
import signal
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

POOL = "fd_writer"
WRITER_VARIABLE = "fd_writer_session"
SETTLE_SECONDS = 30
#: Attempts to release the session of a writer that was cut off, and the seconds between them.
RELEASE_TRIES = 5
RELEASE_PAUSE = 2.0

#: Repeats after the first call (so 4 calls in all).
CONFLICT_RETRIES = 3

#: The Delta Lake version the list below was read from. tests/test_12_retry_helper.py fails when the stack runs
#: another one: read the list again from the jar of the new version, then change this number.
DELTA_VERSION_OF_THE_LIST = "4.5.0"

#: The commit conflicts of Delta Lake 4.5.0 (delta-spark_4.3_2.13-4.5.0.jar). The jar has nine direct subclasses
#: of `DeltaConcurrentModificationException`: ConcurrentAppend, ConcurrentDeleteDelete, ConcurrentDeleteRead,
#: ConcurrentTransaction, ConcurrentWrite, MetadataChanged and ProtocolChanged have an error class in
#: `error/delta-error-classes.json`; ConcurrentAMTCheckpointLanded and FullAMTWriteFailedWithConflict have none
#: and cannot be told apart from other errors, so they are not repeated. A tenth class,
#: ConflictingMetadataDomainException (a subclass of ConcurrentTransaction), has DELTA_CONFLICTING_METADATA_DOMAIN.
#: Another writer won the commit in all of them, and every write of these DAGs is safe to repeat. A conflict
#: arrives at the client as `<class>` or `<class>.<SUBCLASS>` (DELTA_CONCURRENT_APPEND.WITHOUT_HINT), so only the
#: part before the first dot is compared. The identity-column errors are not conflicts of a commit.
DELTA_CONFLICT_CLASSES = frozenset(
    {
        "DELTA_CONCURRENT_APPEND",
        "DELTA_CONCURRENT_DELETE_DELETE",
        "DELTA_CONCURRENT_DELETE_READ",
        "DELTA_CONCURRENT_TRANSACTION",
        "DELTA_CONCURRENT_WRITE",
        "DELTA_METADATA_CHANGED",
        "DELTA_PROTOCOL_CHANGED",
        "DELTA_CONFLICTING_METADATA_DOMAIN",
    }
)


def error_class(exc: BaseException) -> str | None:
    """The error class a PySpark exception carries (None when it has none)."""
    getter = getattr(exc, "getCondition", None)
    value = getter() if callable(getter) else None
    return str(value) if value else None


def is_delta_conflict(exc: BaseException) -> bool:
    """True for a Delta commit conflict (the exception carries the class)."""
    cls = error_class(exc)
    return cls is not None and cls.split(".", 1)[0] in DELTA_CONFLICT_CLASSES


def retry_on_delta_conflict(
    call: Callable[[], Any],
    *,
    retries: int = CONFLICT_RETRIES,
    pause: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> Any:
    """Return `call()`. If it raises a Delta conflict, call it again after `pause * n` seconds (n = 1, 2, 3), at
    most `retries` times; the conflict is raised when the last call fails too. Every other error is raised at
    once. `call` must be safe to repeat (every write of these DAGs is: overwrite, or MERGE on a key)."""
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as exc:
            if not is_delta_conflict(exc) or attempt == retries:
                raise
            wait = pause * (attempt + 1)
            log(f"retry: Delta conflict ({error_class(exc)}), call {attempt + 2} of {retries + 1} in {wait:g} s")
            sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


# ---- the Spark Connect session of a writer ----------------------------------------------------------------


def connect_url(sid: str | None = None, base: str | None = None) -> str:
    """SPARK_REMOTE, with `;session_id=<uuid>` when a session id is given."""
    base = (base or os.environ.get("SPARK_REMOTE") or "sc://spark-connect:15002").rstrip("/")
    return base if sid is None else f"{base}/;session_id={sid}"


def release_session(sid: str, sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Cancel what the session `sid` still runs on the Connect server, then release it. Returns the number of
    operations interrupted, or None when the session was already released.

    The release can answer with an error although the session is closed (measured: SPARK_CONNECT_ILLEGAL_STATE,
    "Cannot send event after shutdown"): closing the session stops its pipeline, and that fails when the interrupt
    has already closed the client's event channel. The id is refused from then on, but flows that are writing go
    on: hence the wait of the caller. So an error is not the end: ask again, until the server says that the
    session is closed. When it never does, the last error is raised: the log must never say "released" when the
    server did not confirm it."""
    from pyspark.sql import SparkSession

    interrupted: int | None = None
    for attempt in range(1, RELEASE_TRIES + 1):
        session = SparkSession.builder.remote(connect_url(sid)).create()  # never the session of the process
        try:
            interrupted = (interrupted or 0) + len(session.interruptAll())
            session.client.release_session()  # not stop() alone: it hides an error of the release in a warning
            return interrupted
        except Exception as exc:
            if (error_class(exc) or "").startswith("INVALID_HANDLE.SESSION_CLOSED"):
                return interrupted
            if attempt == RELEASE_TRIES:
                raise
        finally:
            session.stop()  # closes the connection, and forgets the session as the default of this process
        sleep(RELEASE_PAUSE)
    raise AssertionError("not reached")


@contextlib.contextmanager
def stop_ends_the_wait() -> Iterator[None]:
    """Airflow's handler of SIGTERM calls `on_kill` and returns, so a plain `sleep` would go on, and a task that a
    person marked failed while it cleans up after the last writer and waits would write afterwards. Inside this
    block SIGTERM ends the process."""

    def leave(signum: int, frame: Any) -> None:
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, leave)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous or signal.SIG_DFL)


def claim_writer_session(
    log: Callable[[str], None] = print,
    variable: Any = None,
    release: Callable[[str], int | None] = release_session,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Become the writer. The Variable `fd_writer_session` exists only while a writer works, or after one was cut
    off (see rule 2 in the module docstring). A Variable that is there is the session of a writer that did not
    end well: cancel it and release it, store a new random id, WAIT `SETTLE_SECONDS`, and return the new id. The
    id is on record before the wait, so that a writer that comes while this one waits releases this one too. No
    Variable: no wait. `variable` is `airflow.sdk.Variable` unless a test gives another one."""
    if variable is None:
        from airflow.sdk import Variable as variable
    sid = str(uuid.uuid4())
    last = variable.get(WRITER_VARIABLE, default=None)
    if last:
        try:
            uuid.UUID(last)
        except ValueError:
            log(f"spark: {WRITER_VARIABLE} holds {last!r}, not a session id: ignored")
            last = None
    if not last:
        variable.set(WRITER_VARIABLE, sid)
        return sid
    with stop_ends_the_wait():
        interrupted = release(last)
        what = "already released" if interrupted is None else f"{interrupted} operation(s) interrupted, released"
        log(f"spark: session {last} of a writer that was cut off: {what}; waiting {SETTLE_SECONDS} s")
        variable.set(WRITER_VARIABLE, sid)
        # The release refuses new requests, but flows that are already writing still commit (measured: up to
        # 6 s after the release; the slowest flow of the medallion pipeline takes about 16 s on a cold cluster).
        sleep(SETTLE_SECONDS)
    return sid


def finish_writer(spark: Any = None, *, sid: str | None = None, variable: Any = None) -> None:
    """A writer that ends well: release its session (`spark`; a writer without one gives the id it claimed, `sid`)
    and delete the Variable, unless another writer's id is in it by now. A writer that fails or is killed never gets
    here, so the Variable stays and the next writer cleans up."""
    if variable is None:
        from airflow.sdk import Variable as variable
    if spark is not None:
        sid = spark.session_id
        spark.stop()
    if variable.get(WRITER_VARIABLE, default=None) == sid:
        variable.delete(WRITER_VARIABLE)


def check_client_version(spark: Any) -> None:
    """Stop when the client and the Connect server are not the same Spark version (a stale image)."""
    import pyspark

    if pyspark.__version__ != spark.version:
        raise RuntimeError(
            f"pyspark-client {pyspark.__version__} of this image is not the Spark {spark.version} of the Connect "
            "server: rebuild the image with `just build airflow` (it takes SPARK_VERSION from versions.env) and "
            "recreate the service with `just up orchestration`"
        )


def spark_session(*, writer: bool = False, log: Callable[[str], None] = print):
    """The Spark Connect session of a task. A task that WRITES passes `writer=True`: it becomes the one writer
    first (see rule 2) and its session has the id on record in the Variable. A task that only reads gets a plain
    session and never touches the Variable. The session is not stopped at the end: the process ends."""
    from pyspark.sql import SparkSession

    sid = claim_writer_session(log) if writer else None
    spark = SparkSession.builder.remote(connect_url(sid)).getOrCreate()
    check_client_version(spark)
    log(f"spark: server version {spark.version}" + (f", session {sid}" if sid else ""))
    return spark
