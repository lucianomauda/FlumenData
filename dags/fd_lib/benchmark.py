"""The operator of the benchmark DAG: start the runner container, watch it, copy its log, fail with its exit code.

Airflow does not create containers. Compose creates the runner (`just bench-create`); this operator only
starts it, inspects it, reads its log and, when it must, stops it, through docker-socket-proxy (fd_lib.docker_api).

THE RUNNER IS NOT A CHILD OF AIRFLOW. It is a container of its own, so:

* When the Airflow service stops or crashes (`docker compose stop`, `docker kill`, an out-of-memory kill) the
  runner goes on. The scheduler runs the task again by itself (a new try, even with `retries=0`), and the new
  try ATTACHES to the running container instead of starting a second round. A round that ended while Airflow was
  down is attached to as well: its exit code is the result of the task.
  How a new try knows a round is "its own": the Airflow Variable `fd_bench_round` = {"run_id", "requested"}
  (the DAG run, and the time the round was requested). A round is written there before it is started, and also
  when the task attaches to a running container it did not start (it takes the round over). A later try of the
  SAME DAG run that finds a container started after `requested` attaches to it. An own round whose container is
  gone (a `just down` in the middle) FAILS the task ("the round was lost"); without a round of its own, a missing
  container only SKIPS the task.
* When a person marks the task failed or clears it, or when the round runs longer than `timeout_seconds` (counted
  from the start of the round, not of the task try), the task STOPS the runner and forgets the round, so that a
  task cleared and run again starts a new round. If the state of the task cannot be read, the runner is left alone.
* A started round claims the writers' slot of the Spark sessions too (`fd_lib.spark.claim_writer_session`): a
  new round cancels the last writer's work first, so nothing writes while the benchmark is measured.

THE RUNNER IS THE ENGINE LAB'S (compose/bench.yaml, task 4.3): one container per scenario, `flumendata-bench-runner-1`
(4x4) and `flumendata-bench-runner-2-1` (4x8), whose command is a round of bench/rounds. A START CARRIES NO PARAMETERS:
a round is described by a file of the repository, never by the DAG run's `conf`, so nobody who can trigger the DAG can
change what the container runs. The runner's exit code is the result: 0 the round ran, 1 an answer was invalid or an
engine had no good result, 2 the round was refused (the live Spark cluster or Trino is not at the scenario's budget,
the data is not the reference, or another round is running), 3 the round file is wrong.
"""

from __future__ import annotations

import contextlib
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from airflow.sdk import BaseOperator, Variable
from airflow.sdk.exceptions import AirflowFailException, AirflowSkipException

from fd_lib import docker_api
from fd_lib.spark import claim_writer_session, finish_writer

ROUND_VARIABLE = "fd_bench_round"
#: Failed `inspect` calls in a row that the task tolerates before it fails (the runner may go on without us).
INSPECT_TOLERANCE_SECONDS = 300


class BenchmarkRunnerOperator(BaseOperator):
    """Start the runner (or attach to it), wait for it to end, copy its log, and fail with its exit code.

    `timeout_seconds` is the time limit of a round: write it in the DAG, so that it is visible there."""

    def __init__(
        self, *, timeout_seconds: float, container: str = docker_api.RUNNER, poll_seconds: float = 5.0, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.timeout_seconds = timeout_seconds
        self.container = container
        self.poll_seconds = poll_seconds
        self._ti: Any = None
        self._timed_out = False

    # -- the round -----------------------------------------------------------------------------------------

    def execute(self, context: Any) -> dict:
        self._ti = context["ti"]
        run_id = context["run_id"]
        try:
            info = docker_api.inspect(self.container)
        except (OSError, docker_api.DockerApiError) as exc:
            raise AirflowFailException(
                f"docker-socket-proxy did not answer ({docker_api.PROXY_URL}): {exc}. Is the service running? "
                "`just up orchestration` starts it together with Airflow."
            ) from exc
        if info is None:
            self._missing(run_id)
        labels = (info.get("Config") or {}).get("Labels") or {}
        self.log.info(
            "runner: image %s, revision %s, compose config hash %s",
            info.get("Image"),
            labels.get("org.opencontainers.image.revision"),
            labels.get("com.docker.compose.config-hash"),
        )
        started_at = self._attach_or_start(info, run_id)
        deadline = docker_api.parse_time(started_at) + timedelta(seconds=self.timeout_seconds)
        self.log.info(
            "runner: round of %s started at %s (time limit %g s, until %s)",
            self.container, started_at, self.timeout_seconds, deadline.isoformat(timespec="seconds"),
        )
        failing_since: float | None = None
        while True:
            try:
                info = docker_api.inspect(self.container)
                failing_since = None
            except (OSError, docker_api.DockerApiError) as exc:
                failing_since = failing_since or time.monotonic()
                if time.monotonic() - failing_since > INSPECT_TOLERANCE_SECONDS:
                    raise AirflowFailException(
                        f"{INSPECT_TOLERANCE_SECONDS} s without an answer from docker-socket-proxy ({exc}). The "
                        f"runner {self.container} may STILL BE RUNNING: look at it with `docker ps`."
                    ) from exc
                self.log.warning("runner: inspect failed (%s); trying again", exc)
                time.sleep(self.poll_seconds)
                continue
            if info is None:
                self._lost()
            state = info["State"]
            if state.get("StartedAt") != started_at:
                self._forget_round()
                raise AirflowFailException(
                    f"{self.container} was started again by someone else (StartedAt {state.get('StartedAt')}, "
                    f"this round {started_at})"
                )
            if not state.get("Running") and state.get("Status") in ("exited", "dead"):
                break
            if datetime.now(UTC) > deadline:
                self._timed_out = True
                self.log.error("runner: time limit of %g s reached: stopping the runner", self.timeout_seconds)
                self._stop_runner("time limit")
                self._copy_log(started_at)
                self._forget_round()  # a later try or a cleared task starts a new round, it does not read this one
                raise AirflowFailException(
                    f"the round did not end within {self.timeout_seconds:g} s; the runner was stopped"
                )
            time.sleep(self.poll_seconds)
        code = int(state.get("ExitCode", -1))
        self._copy_log(started_at)
        self._forget_round()
        result = {"exit_code": code, "started_at": started_at, "finished_at": state.get("FinishedAt")}
        if state.get("OOMKilled") and code != 0:
            raise AirflowFailException(f"the runner was killed for lack of memory (exit code {code})")
        if state.get("OOMKilled"):
            # Docker marks the container when the kernel killed ANY process in it: a query child that used more than
            # the scenario's memory is a RESULT (an error row of that engine and query), not a failed round. The round
            # itself ended with exit code 0.
            self.log.warning(
                "runner: a process of the container was killed for lack of memory (a query that did not fit the "
                "scenario's memory: its row says so); the round itself ended with exit code 0"
            )
        if code != 0:
            raise AirflowFailException(f"the runner exited with code {code}")
        self.log.info("runner: exit code 0")
        return result

    def _missing(self, run_id: str) -> None:
        if self._my_round(run_id) is not None:
            self._lost()
        message = (
            f"The container {self.container} does not exist, so there is nothing to start. Compose creates it: run "
            "`just bench-create` first (profile `bench`). `just down` removes it, so run the recipe again after "
            "every `just down`. This task is skipped, not failed."
        )
        self.log.warning(message)
        raise AirflowSkipException(message)

    def _lost(self) -> None:
        self._forget_round()
        raise AirflowFailException(
            f"the round was lost: {self.container} was removed while it ran (a `just down`?). Run "
            "`just bench-create` and trigger the DAG again."
        )

    def _attach_or_start(self, info: dict, run_id: str) -> str:
        """Return the StartedAt of the round this try follows."""
        state = info["State"]
        mine = self._my_round(run_id)
        own = mine is not None and self._started_after(state, mine["requested"])
        if state.get("Running"):
            if own:
                self.log.info("runner: running since %s: attaching, no second round", state["StartedAt"])
            else:
                self.log.info("runner: running since %s, not started by this task: taking it over", state["StartedAt"])
                self._remember_round(run_id, docker_api.parse_time(state["StartedAt"]).isoformat())
            return state["StartedAt"]
        if own:
            self.log.info(
                "runner: this DAG run already ran a round (started %s, now %s): reading its result, no second round",
                state["StartedAt"],
                state.get("Status"),
            )
            return state["StartedAt"]
        # A new round: the last writer's work is cancelled, and the request is written FIRST, so that a crash
        # between the start and the next line is found.
        sid = claim_writer_session(self.log.info)
        finish_writer(sid=sid)  # the operator never opens a Spark session: nothing is left to clean up after the wait
        requested = datetime.now(UTC).isoformat()
        self._remember_round(run_id, requested)
        self.log.info("runner: starting %s (round of DAG run %s)", self.container, run_id)
        docker_api.start(self.container)
        for _ in range(60):  # the start call returns when the process is started: a moment, not a wait
            try:
                now = docker_api.inspect(self.container)
            except (OSError, docker_api.DockerApiError) as exc:
                self.log.warning("runner: inspect failed (%s); trying again", exc)
                now = None
            if now is not None and self._started_after(now["State"], requested):
                return now["State"]["StartedAt"]
            time.sleep(0.5)
        raise AirflowFailException(f"{self.container} did not start")

    @staticmethod
    def _started_after(state: dict, requested: str) -> bool:
        started = docker_api.parse_time(state.get("StartedAt", "0001-01-01T00:00:00Z"))
        return started.year > 1 and started >= datetime.fromisoformat(requested)

    @staticmethod
    def _remember_round(run_id: str, requested: str) -> None:
        Variable.set(ROUND_VARIABLE, json.dumps({"run_id": run_id, "requested": requested}))

    @staticmethod
    def _my_round(run_id: str) -> dict | None:
        try:
            value = json.loads(Variable.get(ROUND_VARIABLE, default="null"))
        except ValueError:
            return None
        return value if isinstance(value, dict) and value.get("run_id") == run_id else None

    @staticmethod
    def _forget_round() -> None:
        with contextlib.suppress(Exception):
            Variable.delete(ROUND_VARIABLE)

    def _copy_log(self, started_at: str) -> None:
        try:
            lines = docker_api.log_lines(self.container, started_at)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("runner: the log could not be read: %s", exc)
            return
        self.log.info("runner log (%d lines, at most the last 2000):", len(lines))
        for line in lines:
            self.log.info("  | %s", line)

    def _stop_runner(self, why: str) -> None:
        try:
            docker_api.stop(self.container)
            self.log.info("runner: stopped (%s)", why)
        except Exception as exc:  # noqa: BLE001
            self.log.error("runner: could not stop %s: %s", self.container, exc)

    # -- killed by Airflow -----------------------------------------------------------------------------------

    def on_kill(self) -> None:
        """Called when the task is stopped from outside (marked failed, cleared). The service stopping or crashing
        finds the task still `running` in the database: then the runner is left alone, and so it is when the state
        cannot be read (the API server or the database may be down: that is the service going down too)."""
        if self._timed_out:
            return
        state = self._own_state()
        if state in (None, "running"):
            self.log.warning(
                "runner: the task is stopped but its state is %s (the service is going down): leaving the runner",
                state or "unknown",
            )
            return
        self.log.warning("runner: the task was stopped from outside (state %s): stopping the runner", state)
        self._stop_runner("task " + str(state))
        self._forget_round()

    def _own_state(self) -> str | None:
        ti = self._ti
        if ti is None:
            return None
        try:
            states = ti.get_task_states(dag_id=ti.dag_id, task_ids=[ti.task_id], run_ids=[ti.run_id])
            return states[ti.run_id][ti.task_id]
        except Exception as exc:  # noqa: BLE001
            self.log.warning("runner: the state of the task could not be read (%s)", exc)
            return None
