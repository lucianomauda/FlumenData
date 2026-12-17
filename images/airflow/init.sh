#!/bin/sh
# airflow-init (compose/orchestration.yaml): the one-shot that prepares Airflow on every `just up orchestration`.
# Idempotent: every step is safe to run again. Any failing step stops it (set -e), so `airflow` (which
# waits for this container to exit 0) never starts on a half-prepared metadata database.
set -eu

echo "airflow-init: metadata database migration (the tables of Airflow and of the FAB auth manager)"
# `airflow db migrate` also creates and upgrades the FAB tables: the auth manager names its database manager
# (checked on an empty database in task 3.1), so no separate `airflow fab-db migrate` is needed.
airflow db migrate || {
  echo "airflow-init: 'airflow db migrate' failed. If the message above says \"Can't locate revision\", the database" >&2
  echo "airflow-init: is newer than this image: use the newer image, or restore a dump of the airflow database taken" >&2
  echo "airflow-init: before the upgrade (a migration is one-way)." >&2
  exit 1
}
# The admin user (only if absent; an existing user's password is never touched).
python /opt/flumendata/provision.py
# The pool of the writers: ONE slot, set again on every start (if someone changed the number of slots, the next
# `up` puts it back). Every DAG task that writes a table, VACUUM and the benchmark trigger run in it (dags/fd_lib),
# so at most one of them runs at a time. It protects only against other Airflow tasks, not against a notebook.
echo "airflow-init: pool fd_writer, one slot"
exec airflow pools set fd_writer 1 "One writer at a time: tasks that write Delta tables, VACUUM, the benchmark trigger"
