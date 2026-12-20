#!/bin/sh
# Entrypoint of the FlumenData Spark image (installed as spark-entrypoint; it
# replaces the base image's ENTRYPOINT and ends by running it).
#
# Spark's standalone mode takes the RPC shared secret only as the
# `spark.authenticate.secret` property (the `.file` variant is ignored, and a
# command-line --conf would show in `ps`). So this script builds a private conf
# directory in memory (a tmpfs under /tmp):
#   - a copy of the whole configuration directory (/opt/spark/conf, the read-only
#     mount of conf/spark/ in compose), mode 0700/0600,
#   - plus, when SPARK_AUTH_SECRET is set, `spark.authenticate.secret <value>`
#     appended to spark-defaults.conf,
# points SPARK_CONF_DIR at it, and unsets SPARK_AUTH_SECRET so no Spark process
# sees the variable. The image sets SPARK_CONF_DIR=/tmp/spark-conf, so a
# `docker compose exec` shell (a new process with the image's environment) picks up
# the same directory and can run authenticated Spark jobs.
#
# Without SPARK_AUTH_SECRET the copy has no secret: a role that does no RPC (the
# History Server) runs with `-Dspark.authenticate=false`, and with
# spark.authenticate=true Spark refuses to start a driver or daemon, which is the
# safe failure.
set -eu

src=/opt/spark/conf
dst="${SPARK_CONF_DIR:-/tmp/spark-conf}"

umask 077
# The image bakes a root-owned /tmp/spark-conf for runs without a tmpfs; if it is
# not writable (no tmpfs mounted) use a private temporary directory instead.
if ! { mkdir -p "$dst" && [ -w "$dst" ]; } 2>/dev/null; then
  dst="$(mktemp -d /tmp/spark-conf.XXXXXX)"
fi
cp -R "$src/." "$dst/"
if [ -n "${SPARK_AUTH_SECRET:-}" ]; then
  printf '\nspark.authenticate.secret %s\n' "$SPARK_AUTH_SECRET" >> "$dst/spark-defaults.conf"
  unset SPARK_AUTH_SECRET
fi
# Gateway mode (compose/gateway-mode.yaml): the UIs of the master, the workers and the Spark Connect driver are served
# through a reverse proxy under a path. Spark needs the SAME `spark.ui.reverseProxyUrl` on every one of them, so each
# role gets it here (a path such as /spark: the links then work for any host name a client used).
if [ -n "${SPARK_UI_REVERSE_PROXY_URL:-}" ]; then
  printf '\nspark.ui.reverseProxyUrl %s\n' "$SPARK_UI_REVERSE_PROXY_URL" >> "$dst/spark-defaults.conf"
  unset SPARK_UI_REVERSE_PROXY_URL
fi
export SPARK_CONF_DIR="$dst"

# java.io.tmpdir of the Spark Connect driver (spark.driver.extraJavaOptions): a
# directory on the work-dir volume, so uploaded artifacts are staged on disk, not on
# the size-capped /tmp tmpfs. Volumes created before this setting lack it, so it is
# created here. Every compose service has its OWN work-dir volume (no sharing between
# containers), so whatever is left in it at start is a leftover of this container's
# previous run and is removed.
tmpdir=/opt/spark/work-dir/tmp
if mkdir -p "$tmpdir" 2>/dev/null; then
  find "$tmpdir" -mindepth 1 -delete 2>/dev/null || true
fi

exec /opt/entrypoint.sh "$@"
