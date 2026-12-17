"""Helpers shared by the example DAGs of FlumenData (dags/example_*.py). Not a DAG: dags/.airflowignore skips it.

  fd_lib.spark       the writers' pool, the Spark Connect session of a task try, the retry on Delta conflicts
  fd_lib.docker_api  the few HTTP calls to docker-socket-proxy that the benchmark DAG makes
  fd_lib.benchmark   the operator that starts the benchmark runner and watches it

To copy a DAG to your own project, copy this folder with it (or take only what the DAG imports).
"""
