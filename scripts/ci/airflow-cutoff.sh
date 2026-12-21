#!/usr/bin/env bash
# Cut-off scenarios of the example DAGs on a RUNNING stack. Run it by hand (about 35 minutes); it is not part of
# `just test`, because it stops and kills the Airflow container, the proxy and the benchmark runner.
#
#   just up orchestration sql && just bench-create smoke 4x4 && scripts/ci/airflow-cutoff.sh [pipeline|benchmark|all]
#
# (The stack must NOT be in a benchmark scenario: the "refused" case runs the smoke-servers round and expects the
# runner to refuse it. `just up` puts the defaults back. The runner that was there is recreated with its own round and
# scenario when the script ends.)
#
# PIPELINE (example_medallion_pipeline): the task is cut while the pipeline writes, three ways: `docker kill` and
# `docker compose stop` of airflow (the scheduler runs the task again by itself, as a new try), and "a person
# marks the task failed and triggers a new run at once", a few seconds after the pipeline process appears; once the
# task is marked failed while it WAITS for the writer before it (it must never start its pipeline). Passes only when
# NO commit of the old run lands after the new run started (its first log line, after the wait of the new writer),
# and the figures of tests/test_08_pipelines.py hold (312, 294, 31, 30 rows, one row per key): see
# scripts/ci/airflow-cutoff-hist.py. A task marked failed does not stop at once; the fence of dags/fd_lib/spark.py
# (release, then wait) is what keeps the new run from writing together with it. A case in which the old run ended
# before the cut proves nothing: it is reported as "not cut", which is a failure (run it again, cut earlier).
# `stop` is the exception: the scheduler gives a running task 18 s (images/airflow/serve.sh), and on a warm cluster
# the pipeline ends inside them. Then the case shows that a stop cuts nothing short, and says so.
#
# BENCHMARK (example_benchmark_trigger and fdsmoke_bench_limit, the REAL runner with the `smoke` round: two engines,
# three queries, and BENCH_HOLD_SECONDS keeps the container up after the round so that it lasts long enough to be
# cut): the runner is not a child of Airflow. airflow stopped or killed in the middle of a round (the new try
# attaches, one round only); the round ends while airflow is down (its exit code is read); the task marked failed (the
# runner is stopped); cleared (the runner is stopped, a NEW round starts, and the task log holds only the lines of that
# round); the time limit (the runner is stopped, the task fails); a round the runner REFUSES (exit code 2: the stack is
# not in a scenario); the container removed in the middle ("the round was lost"); the proxy stopped for a minute and
# back (the task goes on). A DAG run that succeeds also runs the loader, so the smoke rows land in bench.results (with
# round_name = smoke; a round that was cut has round_complete = false).
#
# It leaves the stack as it found it: DAGs paused or not as they were, its runs deleted, the marker of the round
# deleted, the runner container as it was (created or not), airflow running and healthy. The Variable of the writer
# is NOT deleted: after an interrupted script it is the only record of a write that may still run, and the next
# writer needs it. It writes only the tables of example_medallion_pipeline (rebuilt by the scenarios themselves).
set -uo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
set +e # lib.sh enables errexit; a failing check must not end the script
cd "$REPO_ROOT" || exit 1
require_cmd docker

WHAT="${1:-all}"
CI="$REPO_ROOT/scripts/ci"
PIPE=example_medallion_pipeline
BENCH=example_benchmark_trigger
LIMIT=fdsmoke_bench_limit
RUNNER=flumendata-bench-runner-1
failures=0
uncut=0 # cases that ended before the cut although that is not a failure (`stop`)
runs=() # "<dag> <run id>" to delete at the end
declare -A was_paused
RUN=""

step() { printf '\n######## %s  %s\n' "$*" "$(date +%T)"; }
check() { # check <description> <command...>: PASS when the command succeeds
  local what=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$what"; else printf '  FAIL  %s\n' "$what"; failures=$((failures + 1)); fi
}
# shellcheck disable=SC2329  # has and var_gone are run by `check`
has() { grep -q -- "$1" <<<"$2"; } # has <fixed text> <text>
service_running() { local list; list="$(docker compose --profile orchestration ps --status running --services)"; grep -qx "$1" <<<"$list"; }
# The scripts travel on stdin: the tests container never gets a volume (H7), and airflow-init needs none either.
api() { docker compose --profile orchestration run --rm --no-deps -T --entrypoint python airflow-init - "$@" <"$CI/airflow-api.py" 2>&1 | grep -v '^ Container\|^ Network'; }
hist() { docker compose --profile test run --rm --no-deps -T --entrypoint python tests - "$@" <"$CI/airflow-cutoff-hist.py" 2>&1 | grep -E '^(SNAPSHOT|COMMIT|FIGURE|RESULT)|Error'; }
cid() { docker compose --profile orchestration ps -aq airflow; }
healthy() { for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$(cid)" 2>/dev/null)" = healthy ] && return 0; sleep 4; done; return 1; }
start_airflow() { docker compose --profile orchestration start airflow >/dev/null 2>&1; healthy || echo "  airflow did NOT become healthy"; }
rstate() { docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' "$RUNNER" 2>&1; }
ROUND0=""  # when the scenario began: `just bench-create` keeps a container (and its log) whose settings did not change
# One line "round <id>: preflight ..." per round the runner started (the log of a stopped container survives a start).
rounds() { docker logs --since "$ROUND0" "$RUNNER" 2>&1 | grep -c ': preflight '; }
# shellcheck disable=SC2329
var_gone() { [ "$(api var-get "$1")" = "(none)" ]; }

wait_run() { # wait_run <dag> <run> <seconds>: prints the final state (or the last one seen)
  local end=$((SECONDS + $3)) s=""
  while [ $SECONDS -lt "$end" ]; do
    s="$(api run "$1" "$2")"
    case "$s" in success | failed) break ;; esac
    sleep 6
  done
  echo "$s"
}
wait_ti() { # wait_ti <dag> <run> <task> <regex of "state try"> <seconds>
  local end=$((SECONDS + $5)) s=""
  while [ $SECONDS -lt "$end" ]; do
    s="$(api ti "$1" "$2" "$3")"
    grep -Eq "$4" <<<"$s" && return 0
    sleep 3
  done
  echo "  (waited for '$4', last: $s)"
  return 1
}
tlog() { # tlog <dag> <run> <task>: the log of the last try
  local try
  try="$(api ti "$1" "$2" "$3" | awk '{print $2}')"
  api log "$1" "$2" "$3" "${try:-1}"
}
new_run() { # new_run <dag> <label>: unpause, trigger; sets RUN
  RUN="cutoff_${2}_$(date +%s)"
  runs+=("$1 $RUN")
  api unpause "$1" >/dev/null
  api trigger "$1" "$RUN" >/dev/null
}
wait_process() { # the pipeline client appears in the process list of the container
  local end=$((SECONDS + 150)) top
  while [ $SECONDS -lt $end ]; do
    top="$(docker top "$(cid)" -eo pid,args 2>/dev/null)"
    grep -q 'pipelines/run.py run' <<<"$top" && return 0
    sleep 0.3
  done
  echo "  PIPELINE PROCESS NOT SEEN"
  return 1
}

# ---- the state to restore ------------------------------------------------------------------------------------
service_running airflow \
  || { echo "airflow is not running: start the stack with 'just up orchestration' first" >&2; exit 2; }
healthy || { echo "airflow is not healthy" >&2; exit 2; }
for d in $PIPE $BENCH $LIMIT; do was_paused[$d]="$(api paused "$d")"; done
runner_before=no
runner_round="" runner_scenario=""
# The runner as it was found: its round and scenario are its command (`round <name> --scenario <s>`), read from the
# container's Config.Cmd only (never its environment, which holds the S3 key of the runner).
for found in "$RUNNER" flumendata-bench-runner-2-1; do
  cmd="$(docker inspect -f '{{json .Config.Cmd}}' "$found" 2>/dev/null)" || continue
  runner_round="$(sed -n 's/^\["round","\([^"]*\)","--scenario","\([^"]*\)"\]$/\1/p' <<<"$cmd")"
  runner_scenario="$(sed -n 's/^\["round","\([^"]*\)","--scenario","\([^"]*\)"\]$/\2/p' <<<"$cmd")"
  [ -n "$runner_round" ] && [ -n "$runner_scenario" ] && { runner_before=yes; break; }
done
if [ "$WHAT" != pipeline ] && [ "$runner_before" = no ]; then just bench-create smoke 4x4 >/dev/null 2>&1; fi

# shellcheck disable=SC2329  # called by the trap
restore() {
  step "restoring the stack"
  service_running airflow || start_airflow
  service_running docker-socket-proxy \
    || docker compose --profile orchestration start docker-socket-proxy >/dev/null 2>&1
  local entry dag id
  for entry in "${runs[@]}"; do
    read -r dag id <<<"$entry"
    api delete-run "$dag" "$id" >/dev/null
  done
  for dag in $PIPE $BENCH $LIMIT; do
    if [ "${was_paused[$dag]}" != false ]; then api pause "$dag" >/dev/null; fi
  done
  api var-del fd_bench_round >/dev/null
  docker stop -t 1 "$RUNNER" >/dev/null 2>&1
  # The runner as it was found: the same round and scenario (a stack that had none gets none).
  if [ "$runner_before" = yes ]; then
    just bench-create "$runner_round" "$runner_scenario" >/dev/null 2>&1 \
      || echo "could not recreate the runner of round $runner_round, scenario $runner_scenario" >&2
  else
    docker compose --profile bench rm -sf bench-runner bench-runner-2 >/dev/null 2>&1
  fi
}
trap restore EXIT

# ---- the pipeline ----------------------------------------------------------------------------------------------
pipe_case() { # pipe_case <kill|stop|failnew|failwait> <seconds after the pipeline process appears>
  local how=$1 after=$2 snap run run2 waiting="" state out stamp started
  step "pipeline: $how, $after s after the pipeline process appears"
  snap="$(hist snapshot | sed -n 's/^SNAPSHOT //p')" # BEFORE the trigger: every commit of the old run is counted
  check "$how $after: the tables could be read before the cut" test -n "$snap"
  new_run $PIPE "pipe_${how}_${after}"
  run=$RUN
  wait_process || { check "$how $after: the pipeline started" false; return; }
  sleep "$after"
  case "$how" in
    kill) docker kill "$(cid)" >/dev/null; start_airflow ;;
    stop) docker compose --profile orchestration stop airflow >/dev/null 2>&1; start_airflow ;;
    failnew)
      api fail $PIPE "$run" run_pipeline >/dev/null
      run2="${run}_new"
      runs+=("$PIPE $run2")
      api trigger $PIPE "$run2" >/dev/null
      run=$run2 ;;
    failwait) # the second run is marked failed while it waits for the first one; a third run follows at once
      api fail $PIPE "$run" run_pipeline >/dev/null
      waiting="${run}_waits"
      runs+=("$PIPE $waiting")
      api trigger $PIPE "$waiting" >/dev/null
      for _ in $(seq 1 20); do has "waiting 30 s" "$(tlog $PIPE "$waiting" run_pipeline)" && break; sleep 1; done
      api fail $PIPE "$waiting" run_pipeline >/dev/null
      run2="${run}_new"
      runs+=("$PIPE $run2")
      api trigger $PIPE "$run2" >/dev/null
      run=$run2 ;;
  esac
  state="$(wait_run $PIPE "$run" 900)"
  echo "  run $run: $state; run_pipeline: $(api ti $PIPE "$run" run_pipeline)"
  check "$how $after: the run that follows the cut-off succeeded" test "$state" = success
  sleep 20 # an old write would land here
  # The new run starts when its pipeline prints its first line (after the wait of the new writer): the boundary
  # between the old run's commits and the new run's. The log line carries its time.
  out="$(tlog $PIPE "$run" run_pipeline)"
  stamp="$(grep -m1 'setup: CREATE' <<<"$out" | sed 's/.*| //')"
  started="$(date -d "$stamp" +%s 2>/dev/null)"
  echo "  the new run started at $stamp"
  check "$how $after: the start of the new run is known" test -n "$started"
  out="$(hist check "$snap" "${started:-0}")"
  printf '%s\n' "$out" | sed 's/^/  /'
  check "$how $after: no commit of the old run after the first of the new one; the figures of test_08 hold" has "RESULT PASS" "$out"
  check "$how $after: the writer's Variable is gone after the clean run" var_gone fd_writer_session
  out="$(tlog $PIPE "$run" run_pipeline)"
  if [ "$how" = stop ] && [ "$(api ti $PIPE "$run" run_pipeline)" = "success 1" ]; then
    echo "  NOTE  $how $after: the run ended inside the grace period of the stop: nothing was cut"
    uncut=$((uncut + 1))
  else
    check "$how $after: the old run was really cut (the new one waited for it)" has "waiting 30 s" "$out"
  fi
  grep -E "waiting [0-9]+ s" <<<"$out" | cut -c1-200 | sed 's/^/  log: /' | head -3
  if [ -n "$waiting" ]; then
    out="$(tlog $PIPE "$waiting" run_pipeline)"
    check "$how $after: the run marked failed was waiting" has "waiting 30 s" "$out"
    check "$how $after: it never started its pipeline" bash -c '! grep -q "setup: CREATE" <<<"$1"' _ "$out"
  fi
}

# ---- the benchmark ---------------------------------------------------------------------------------------------
begin() { # begin <dag> <label> <hold seconds> <round>: creates the runner, triggers a run; sets RUN
  step "benchmark: $2"
  docker stop -t 1 "$RUNNER" >/dev/null 2>&1
  ROUND0="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  BENCH_HOLD_SECONDS=$3 just bench-create "$4" 4x4 >/dev/null 2>&1
  api var-del fd_bench_round >/dev/null
  new_run "$1" "bench_$2"
  wait_ti "$1" "$RUN" run_benchmark '^running' 120
}
bench_attach() { # bench_attach <stop|kill>
  local how=$1 during state log
  begin $BENCH "$how" 100 smoke
  sleep 20
  if [ "$how" = kill ]; then docker kill "$(cid)" >/dev/null; else docker compose --profile orchestration stop airflow >/dev/null 2>&1; fi
  during="$(rstate)"
  start_airflow
  state="$(wait_run $BENCH "$RUN" 600)"
  log="$(tlog $BENCH "$RUN" run_benchmark)"
  echo "  runner while airflow was down: $during; run: $state; rounds in the container log: $(rounds)"
  check "$how: the runner went on while airflow was down" test "${during:0:7}" = running
  check "$how: the new try attached: the run succeeded" test "$state" = success
  check "$how: one round only" test "$(rounds)" = 1
  check "$how: the log says it attached" has "attaching, no second round" "$log"
  check "$how: the round marker is gone" var_gone fd_bench_round
}
bench_ended_while_down() {
  local state log
  begin $BENCH ended-while-down 30 smoke
  sleep 6
  docker compose --profile orchestration stop airflow >/dev/null 2>&1
  for _ in $(seq 1 30); do [[ "$(rstate)" == exited* ]] && break; sleep 3; done
  echo "  runner: $(rstate)"
  start_airflow
  state="$(wait_run $BENCH "$RUN" 300)"
  log="$(tlog $BENCH "$RUN" run_benchmark)"
  check "ended while down: the exit code was read, the run succeeded" test "$state" = success
  check "ended while down: one round only" test "$(rounds)" = 1
  check "ended while down: the log says it read the result of a round already run" has "already ran a round" "$log"
}
bench_failed() {
  begin $BENCH marked-failed 150 smoke
  sleep 15
  api fail $BENCH "$RUN" run_benchmark >/dev/null
  sleep 30
  echo "  runner 30 s later: $(rstate)"
  check "marked failed: the runner was stopped" bash -c '! [[ "$1" == running* ]]' _ "$(rstate)"
  check "marked failed: the round marker is gone" var_gone fd_bench_round
}
bench_cleared() {
  local state log starts
  begin $BENCH cleared 60 smoke
  sleep 15
  api clear $BENCH "$RUN" run_benchmark >/dev/null
  sleep 25
  state="$(wait_run $BENCH "$RUN" 400)"
  log="$(tlog $BENCH "$RUN" run_benchmark)"
  starts="$(grep -c ': preflight ' <<<"$log")"
  echo "  run: $state; rounds: $(rounds); round start lines in the log of the last try: $starts"
  check "cleared: the runner was stopped and a NEW round started (2 rounds)" test "$(rounds)" = 2
  check "cleared: the new round succeeded" test "$state" = success
  check "cleared: the log holds the second round only (one start line)" test "$starts" = 1
}
bench_limit() {
  local state
  begin $LIMIT time-limit 100 smoke
  state="$(wait_run $LIMIT "$RUN" 200)"
  echo "  run: $state; runner: $(rstate)"
  check "time limit: the task failed" test "$state" = failed
  check "time limit: the runner was stopped" bash -c '! [[ "$1" == running* ]]' _ "$(rstate)"
  check "time limit: the round marker is gone" var_gone fd_bench_round
}
bench_refused() { # a round with servers on a stack that is not in a scenario: the runner refuses it (exit code 2)
  local state log
  # smoke-servers is a smoke round, so `just bench-create` accepts it on the default stack (RustFS at its default
  # limit); the runner then refuses it at its preflight because Spark and Trino are not at the scenario's budget.
  begin $BENCH refused 0 smoke-servers
  state="$(wait_run $BENCH "$RUN" 180)"
  log="$(tlog $BENCH "$RUN" run_benchmark)"
  check "refused round: the task failed" test "$state" = failed
  check "refused round: the log says the exit code" has "exited with code 2" "$log"
  check "refused round: the log names the reason and the recipe" has "round refused" "$log"
  check "refused round: nothing was loaded (the loader was skipped)" test "$(api ti $BENCH "$RUN" load_results | cut -d' ' -f1)" != success
}
bench_removed() {
  local state
  begin $BENCH container-removed 100 smoke
  sleep 15
  docker rm -f "$RUNNER" >/dev/null 2>&1
  state="$(wait_run $BENCH "$RUN" 120)"
  check "container removed: the task failed" test "$state" = failed
  check "container removed: the log says the round was lost" has "the round was lost" "$(tlog $BENCH "$RUN" run_benchmark)"
  check "container removed: the round marker is gone" var_gone fd_bench_round
}
bench_proxy_down() {
  local state log
  begin $BENCH proxy-down 120 smoke
  sleep 10
  docker compose --profile orchestration stop docker-socket-proxy >/dev/null 2>&1
  sleep 60
  docker compose --profile orchestration start docker-socket-proxy >/dev/null 2>&1
  state="$(wait_run $BENCH "$RUN" 300)"
  log="$(tlog $BENCH "$RUN" run_benchmark)"
  check "proxy stopped for a minute: the task went on and succeeded" test "$state" = success
  check "proxy stopped for a minute: one round only" test "$(rounds)" = 1
  check "proxy stopped for a minute: the log shows the failed inspects" has "inspect failed" "$log"
}

if [ "$WHAT" = all ] || [ "$WHAT" = pipeline ]; then
  # one uncut run first: the tables must exist and be right before a case can be judged
  step "pipeline: an uncut run"
  new_run $PIPE uncut
  check "an uncut run succeeds" test "$(wait_run $PIPE "$RUN" 600)" = success
  pipe_case kill 2
  pipe_case kill 5
  pipe_case stop 1
  for after in 1 2 3 5 7; do pipe_case failnew "$after"; done
  pipe_case failwait 2
fi
if [ "$WHAT" = all ] || [ "$WHAT" = benchmark ]; then
  bench_attach stop
  bench_attach kill
  bench_ended_while_down
  bench_failed
  bench_cleared
  bench_limit
  bench_refused
  bench_removed
  bench_proxy_down
fi

step "result"
if [ "$failures" -eq 0 ]; then echo "airflow-cutoff: all checks passed; cases that cut nothing: $uncut"; else echo "airflow-cutoff: $failures check(s) FAILED" >&2; fi
exit $((failures > 0))
