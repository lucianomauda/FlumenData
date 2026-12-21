#!/usr/bin/env bash
# Function tests of scripts/bootstrap-host.sh. Runs INSIDE a clean distribution
# container (Ubuntu 24.04/26.04, Debian 12/13) with the repository mounted read-only
# at /repo; scripts/ci/test-bootstrap-host.sh starts it once per distribution and
# per user (root, nobody, and a uid with no passwd entry). Nothing is installed: the script is exercised through
# --dry-run, --help and the versions-file validation, and the tests assert that the
# dry run changed nothing.
#
# A container has no systemd as PID 1, so a dry run legitimately ends with that one
# blocker (exit 1); any other blocker fails the test.
set -uo pipefail

repo="${REPO:-/repo}"
script="$repo/scripts/bootstrap-host.sh"
versions="$repo/versions.env"
failures=0
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

pass() { printf '  ok    %s\n' "$1"; }
fail() { printf '  FAIL  %s\n' "$1"; failures=$((failures + 1)); }

# check <description> <expected exit code> <grep -E pattern or ""> <command...>
check() {
  local desc="$1" want="$2" pattern="$3"; shift 3
  local out rc
  out="$("$@" 2>&1)"; rc=$?
  if [ "$rc" -ne "$want" ]; then
    fail "$desc (exit $rc, expected $want)"; printf '%s\n' "$out" | tail -n 8 | sed 's/^/        /'; return
  fi
  if [ -n "$pattern" ] && ! grep -Eq -- "$pattern" <<<"$out"; then
    fail "$desc (output lacks /$pattern/)"; printf '%s\n' "$out" | tail -n 8 | sed 's/^/        /'; return
  fi
  pass "$desc"
}

val() { sed -n "s/^$1=//p" "$versions" | head -n 1; }

# shellcheck source=/dev/null
. /etc/os-release
echo "== $PRETTY_NAME ($(uname -m)), uid $(id -u)"

check "--help exits 0 and lists the supported systems" 0 'Supported: Ubuntu 24\.04 \(noble\).*Debian 12 \(bookworm\)' "$script" --help
check "unknown option exits 2" 2 'unknown option' "$script" --bogus
check "--versions-file without a value exits 2" 2 'needs a path' "$script" --versions-file
check "missing versions file stops the script" 1 'versions file not found' "$script" --dry-run --versions-file "$tmp/none.env"

# --- the dry run -------------------------------------------------------------
out="$("$script" --dry-run 2>&1)"; rc=$?
if [ "$rc" -eq 0 ] || [ "$rc" -eq 1 ]; then pass "dry run exits 0 or 1 (exit $rc)"; else fail "dry run exit $rc"; fi
blockers="$(sed -n '/^    Blockers/,$p' <<<"$out" | grep -E '^      - ' || true)"
if [ -n "$blockers" ] && grep -Evq 'systemd|cgroup' <<<"$blockers"; then
  fail "dry run reports blockers other than container ones"; printf '%s\n' "$blockers" | sed 's/^/        /'
else
  pass "no blocker besides the container ones (systemd / cgroup)"
fi
for pattern in \
  "docker-ce: .*pinned $(val DOCKER_CE_VERSION)" \
  "containerd.io: .*pinned $(val CONTAINERD_IO_VERSION)" \
  "docker-buildx-plugin: .*pinned $(val DOCKER_BUILDX_PLUGIN_VERSION)" \
  "docker-compose-plugin: .*pinned $(val DOCKER_COMPOSE_PLUGIN_VERSION)" \
  "just $(val JUST_VERSION)" \
  "Suites: ${VERSION_CODENAME}" \
  "Dry run finished: nothing was changed"; do
  if grep -Eq -- "$pattern" <<<"$out"; then pass "dry run output has /$pattern/"; else fail "dry run output lacks /$pattern/"; fi
done
case "$(uname -m)" in
  x86_64) sha="$(val JUST_SHA256_X86_64)" ;;
  aarch64) sha="$(val JUST_SHA256_AARCH64)" ;;
  *) sha="" ;;
esac
if grep -q -- "$sha" <<<"$out" && [ -n "$sha" ]; then pass "dry run verifies the just checksum of this architecture"; else fail "just checksum missing from the dry run"; fi

# A uid with no passwd entry (docker run --user 4242:4242) has no name, so `id -un` fails: the
# dry run must still get past the notice, and the docker-group step must take the "no sudo
# user" path instead of adding a user it cannot name.
if [ "$(id -u)" -ne 0 ] && ! id -un >/dev/null 2>&1; then
  if grep -Eq "Running as uid $(id -u) in dry-run mode" <<<"$out"; then pass "dry run names a passwd-less uid by number"; else fail "dry run lacks the 'Running as uid N' notice for a passwd-less uid"; fi
  if grep -q 'No sudo user detected' <<<"$out"; then pass "dry run takes the 'No sudo user detected' path for a passwd-less uid"; else fail "dry run lacks the 'No sudo user detected' path for a passwd-less uid"; fi
fi

# A dry run changes nothing on the system.
for path in /etc/apt/sources.list.d/docker.sources /etc/apt/keyrings/docker.gpg /usr/local/bin/just; do
  if [ -e "$path" ]; then fail "dry run created $path"; else pass "dry run did not create $path"; fi
done

# --- versions-file validation (the file is parsed, never sourced) --------------
mutate() { # mutate <name> <sed expression or "append:TEXT">
  local f="$tmp/$1.env"
  cp "$versions" "$f"
  case "$2" in
    append:*) printf '%s\n' "${2#append:}" >>"$f" ;;
    crlf) sed -i 's/$/\r/' "$f" ;;
    *) sed -i "$2" "$f" ;;
  esac
  printf '%s' "$f"
}
check "duplicate key is rejected" 1 'already defined' "$script" --dry-run --versions-file "$(mutate dup 'append:JUST_VERSION=9.9.9')"
check "CRLF line endings are rejected" 1 'CRLF' "$script" --dry-run --versions-file "$(mutate crlf crlf)"
check "quoted value is rejected" 1 'plain words' "$script" --dry-run --versions-file "$(mutate quote 's/^JUST_VERSION=.*/JUST_VERSION="1.2.3"/')"
check "'export' prefix is rejected" 1 'not a plain KEY=VALUE' "$script" --dry-run --versions-file "$(mutate export 's/^JUST_VERSION=/export JUST_VERSION=/')"
check "missing required key is reported" 1 'missing or empty.*JUST_VERSION' "$script" --dry-run --versions-file "$(mutate missing '/^JUST_VERSION=/d')"
check "malformed Docker pin is rejected" 1 'expected <upstream>-<Debian revision>' "$script" --dry-run --versions-file "$(mutate pin 's/^DOCKER_CE_VERSION=.*/DOCKER_CE_VERSION=5:29.10.2-1~ubuntu/')"
check "malformed just checksum is rejected" 1 'not a sha256 checksum' "$script" --dry-run --versions-file "$(mutate sha 's/^JUST_SHA256_X86_64=.*/JUST_SHA256_X86_64=abc/')"
# The single quotes are intended: the sed expression carries a literal "$(".
# shellcheck disable=SC2016
check "shell injection in a value is not executed" 1 "contains spaces, quotes" "$script" --dry-run --versions-file "$(mutate inject 's/^JUST_VERSION=.*/JUST_VERSION=1.0.0$(touch\/tmp\/pwned)/')"
if [ -e /tmp/pwned ]; then fail "a versions value was executed"; else pass "no versions value was executed"; fi

if [ "$failures" -gt 0 ]; then
  echo "== $PRETTY_NAME: $failures check(s) FAILED"
  exit 1
fi
echo "== $PRETTY_NAME: all checks passed"
