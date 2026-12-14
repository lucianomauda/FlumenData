#!/usr/bin/env bash
# bootstrap-host.sh - prepare a Linux host (WSL2, bare metal or headless server)
# to run FlumenData.
#
# Installs the pinned Docker Engine, containerd, Buildx and Compose plugin
# packages from Docker's official apt repository and holds them, installs the
# pinned `just` release, adds the invoking user to the docker group (after
# confirmation) and checks the host (systemd, cgroup v2, memory, WSL2).
# Versions come from versions.env. Run it with sudo; preview with --dry-run.
# Documentation: docs/getting-started/host-setup.md

set -Eeuo pipefail
unset TMPDIR

SCRIPT_NAME=${0##*/}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
REPO_ROOT=$(dirname -- "$SCRIPT_DIR")
readonly SCRIPT_NAME SCRIPT_DIR REPO_ROOT
readonly DOCS_PAGE=docs/getting-started/host-setup.md

# Trust anchor: fingerprint of the only primary key allowed to sign Docker's apt
# repository ("Docker Release (CE deb) <docker@docker.com>", RSA 4096, created
# 2017-02-22). First-party record: Docker's Engine install docs for Ubuntu and
# Debian printed it in the "Verify that you now have the key with the
# fingerprint ..." step until docker/docs PR #11990 removed that step (merge
# commit 760bb64ea3cc619e653b6eb0f8d186d6c0a9faa7, 2021-03-02):
#   https://github.com/docker/docs/pull/11990
# Re-verified on 2026-12-11 against https://download.docker.com/linux/ubuntu/gpg
# and https://download.docker.com/linux/debian/gpg (identical files: one primary
# key with this fingerprint, signing subkey D3306A018370199E527AE7997EA0A9C3F273FCD8).
# It is kept here and not in versions.env so that a version-bump change cannot
# change which key apt trusts.
readonly DOCKER_GPG_FINGERPRINT=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
readonly DOCKER_KEYRING=/etc/apt/keyrings/docker.gpg
readonly DOCKER_SOURCES=/etc/apt/sources.list.d/docker.sources
readonly -a DOCKER_PACKAGES=(docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin)
# Distribution packages that conflict with Docker's official packages.
readonly -a CONFLICTING_PACKAGES=(docker.io docker-doc docker-compose docker-compose-v2 docker-buildx podman-docker containerd runc)
# Packages from Docker's repository that FlumenData does not use; left installed,
# they would keep following the repository while the engine stays held.
readonly -a UNUSED_DOCKER_EXTRAS=(docker-ce-rootless-extras docker-model-plugin)
readonly JUST_INSTALL_PATH=/usr/local/bin/just
readonly -a REQUIRED_KEYS=(
  DOCKER_CE_VERSION CONTAINERD_IO_VERSION DOCKER_BUILDX_PLUGIN_VERSION DOCKER_COMPOSE_PLUGIN_VERSION
  JUST_VERSION JUST_SHA256_X86_64 JUST_SHA256_AARCH64
)
# Docker package pins: <upstream>-<Debian revision>, e.g. 29.10.2-1 (no epoch, no distro suffix).
readonly PIN_RE='^[0-9]+(\.[0-9]+)+-[0-9]+$'

# Memory classes of the memory table in the docs. The kernel keeps part of the
# RAM for itself, so a "16 GB" host reports ~15.5 GiB in /proc/meminfo; the
# thresholds sit 1 GiB below the nominal sizes.
readonly MEM_16G_MIB=$((15 * 1024))
readonly MEM_24G_MIB=$((23 * 1024))

DRY_RUN=0
ASSUME_YES=0
DOCKER_GROUP=1
VERSIONS_FILE="$REPO_ROOT/versions.env"
IS_WSL=0
GROUP_CHANGED=0
APT_STALE=1
TMP_DIR=""
OS_ID="" OS_VERSION_ID="" OS_CODENAME="" OS_PRETTY=""
MACHINE="" DEB_ARCH="" JUST_TARGET="" JUST_SHA_KEY=""
declare -A PIN=()
declare -a ORIGINAL_ARGS=() WARNINGS=() BLOCKERS=()

# ---------------------------------------------------------------------------
# Output and execution helpers
# ---------------------------------------------------------------------------
if [[ -t 1 ]]; then
  C_BOLD=$'\e[1m' C_RED=$'\e[31m' C_GREEN=$'\e[32m' C_YELLOW=$'\e[33m' C_RESET=$'\e[0m'
else
  C_BOLD="" C_RED="" C_GREEN="" C_YELLOW="" C_RESET=""
fi

step() { printf '\n%s==> %s%s\n' "$C_BOLD" "$*" "$C_RESET"; }
info() { printf '    %s\n' "$*"; }
ok() { printf '    %sok%s  %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() {
  printf '    %sWARNING:%s %s\n' "$C_YELLOW" "$C_RESET" "$*"
  WARNINGS+=("$*")
}
die() {
  printf '%sERROR:%s %s\n' "$C_RED" "$C_RESET" "$*" >&2
  exit 1
}
# A failed precondition: fatal in a real run; in a dry run it is recorded,
# reported at the end (exit status 1) and the preview continues.
blocker() {
  if ((DRY_RUN)); then
    printf '    %sBLOCKER:%s %s\n' "$C_RED" "$C_RESET" "$*"
    BLOCKERS+=("$*")
  else
    die "$*"
  fi
}

cleanup() {
  if [[ -n $TMP_DIR && -d $TMP_DIR ]]; then
    rm -rf -- "$TMP_DIR"
  fi
}
on_error() {
  printf '%sERROR:%s command failed (exit %s) at line %s: %s\n' \
    "$C_RED" "$C_RESET" "$1" "$2" "$3" >&2
}
trap cleanup EXIT
trap 'on_error $? $LINENO "$BASH_COMMAND"' ERR

quote_cmd() {
  local quoted
  printf -v quoted '%q ' "$@"
  printf '%s' "${quoted% }"
}

# Run a command that changes the system, or only print it in a dry run. The
# printed line is built from the same arguments that are executed.
run() {
  if ((DRY_RUN)); then
    printf '    [dry-run] %s\n' "$(quote_cmd "$@")"
  else
    printf '    + %s\n' "$(quote_cmd "$@")"
    "$@"
  fi
}

# Ask before a change. --yes answers yes; a dry run shows the question and
# continues as if the answer were yes. Without a terminal and without --yes the
# script stops.
confirm() {
  local answer=""
  if ((ASSUME_YES)); then
    info "$1 [y/N] yes (--yes)"
    return 0
  fi
  if ((DRY_RUN)); then
    info "[dry-run] would ask: $1 [y/N]"
    return 0
  fi
  if [[ ! -t 0 ]]; then
    die "confirmation needed (\"$1\") but stdin is not a terminal; re-run with --yes to accept"
  fi
  read -r -p "    $1 [y/N] " answer || answer=""
  [[ $answer =~ ^[Yy]([Ee][Ss])?$ ]]
}

# Temporary files live in a private directory under /tmp (root-owned and sticky,
# checked by check_tmp when running as root); TMPDIR is ignored.
ensure_tmp_dir() {
  if [[ -z $TMP_DIR ]]; then
    TMP_DIR=$(mktemp -d -p /tmp flumendata-bootstrap.XXXXXXXX)
  fi
}

check_tmp() {
  if ((EUID != 0)); then
    return 0
  fi
  if [[ ! -d /tmp || -L /tmp || ! -k /tmp || $(stat -c %u /tmp) != 0 ]]; then
    die "/tmp must be a root-owned directory with the sticky bit set (mode 1777); temporary files are created there"
  fi
}

# Write CONTENT to PATH with MODE (root-owned), or show it in a dry run.
write_file() {
  local path=$1 mode=$2 content=$3
  if ((DRY_RUN)); then
    info "[dry-run] would write $path (mode $mode):"
    printf '%s\n' "$content" | sed 's/^/        | /'
    return 0
  fi
  ensure_tmp_dir
  printf '%s\n' "$content" >"$TMP_DIR/write.tmp"
  run install -m "$mode" -o root -g root "$TMP_DIR/write.tmp" "$path"
}

# HTTPS-only download (redirects included) with retries.
download() {
  run curl --fail --silent --show-error --location --retry 3 --connect-timeout 20 \
    --proto '=https' --proto-redir '=https' --tlsv1.2 --output "$2" "$1"
}

usage() {
  cat <<EOF
Usage: sudo scripts/${SCRIPT_NAME} [--dry-run] [--yes] [--no-docker-group] [--versions-file PATH]

Prepare this Linux host to run FlumenData. The script:
  - checks the host: supported distribution and architecture, systemd as PID 1,
    cgroup v2, memory class, WSL2 specifics;
  - removes conflicting distribution packages (docker.io, podman-docker, ...)
    and unused Docker extras, after confirmation;
  - adds Docker's official apt repository; the signing key must match the
    fingerprint built into this script;
  - installs the pinned docker-ce, docker-ce-cli, containerd.io,
    docker-buildx-plugin and docker-compose-plugin and holds them (apt-mark hold);
  - enables and starts docker.service;
  - after confirmation, adds the user who ran sudo to the docker group
    (root-equivalent);
  - installs the pinned 'just' release to ${JUST_INSTALL_PATH} (sha256 verified);
  - prints the docker, compose, buildx and just versions and the cgroup setup.

Versions come from the versions file; nothing unpinned comes from Docker's
repository. Steps already in the desired state are skipped, so it is safe to
re-run. Installed versions that differ from the pins are changed only after
confirmation.

Options:
  --dry-run              print every action without changing anything
                         (no root needed, no network access)
  -y, --yes              answer yes to every confirmation
  --no-docker-group      do not add the sudo user to the docker group
  --versions-file PATH   versions file to read
                         (default: versions.env at the repository root)
  -h, --help             show this help and exit

Supported: Ubuntu 24.04 (noble), Ubuntu 26.04 (resolute), Debian 12 (bookworm),
Debian 13 (trixie); x86_64 and aarch64. Documentation: ${DOCS_PAGE}
EOF
}

usage_error() {
  printf 'ERROR: %s (see --help)\n' "$1" >&2
  exit 2
}

parse_args() {
  while (($# > 0)); do
    case $1 in
      --dry-run) DRY_RUN=1 ;;
      -y | --yes) ASSUME_YES=1 ;;
      --no-docker-group) DOCKER_GROUP=0 ;;
      --versions-file)
        if (($# < 2)) || [[ -z $2 ]]; then
          usage_error "--versions-file needs a path"
        fi
        VERSIONS_FILE=$2
        shift
        ;;
      --versions-file=*)
        VERSIONS_FILE=${1#*=}
        if [[ -z $VERSIONS_FILE ]]; then
          usage_error "--versions-file needs a path"
        fi
        ;;
      -h | --help)
        usage
        exit 0
        ;;
      *) usage_error "unknown option: $1" ;;
    esac
    shift
  done
}

require_root() {
  if ((EUID == 0)); then
    return 0
  fi
  if ((DRY_RUN)); then
    # A uid with no passwd entry (an arbitrary uid in a container) has no name: `id -un` fails.
    # GNU id still prints the number on failure, so keep its output only when it succeeds.
    local who
    who=$(id -un 2>/dev/null) || who="uid $(id -u)"
    info "Running as $who in dry-run mode: nothing will be changed."
    return 0
  fi
  local args=""
  if ((${#ORIGINAL_ARGS[@]} > 0)); then
    args=" $(quote_cmd "${ORIGINAL_ARGS[@]}")"
  fi
  die "this script changes system packages and must run as root: sudo $0$args
       Preview first without root: $0 --dry-run"
}

# ---------------------------------------------------------------------------
# Platform and versions
# ---------------------------------------------------------------------------

# Print the value of KEY in /etc/os-release (the file is not sourced).
os_release_value() {
  local line value
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == "$1="* ]]; then
      value=${line#*=}
      value=${value#\"}
      value=${value%\"}
      printf '%s\n' "$value"
      return 0
    fi
  done </etc/os-release
  printf '\n'
}

detect_platform() {
  [[ -r /etc/os-release ]] || die "cannot read /etc/os-release: unsupported system"
  OS_ID=$(os_release_value ID)
  OS_VERSION_ID=$(os_release_value VERSION_ID)
  OS_CODENAME=$(os_release_value VERSION_CODENAME)
  OS_PRETTY=$(os_release_value PRETTY_NAME)
  case "$OS_ID:$OS_VERSION_ID:$OS_CODENAME" in
    ubuntu:24.04:noble | ubuntu:26.04:resolute | debian:12:bookworm | debian:13:trixie) ;;
    *)
      die "unsupported operating system: ${OS_PRETTY:-unknown} (ID=$OS_ID VERSION_ID=$OS_VERSION_ID VERSION_CODENAME=$OS_CODENAME).
       Supported: Ubuntu 24.04 (noble), Ubuntu 26.04 (resolute), Debian 12 (bookworm), Debian 13 (trixie)."
      ;;
  esac

  MACHINE=$(uname -m)
  case $MACHINE in
    x86_64)
      DEB_ARCH=amd64 JUST_TARGET=x86_64-unknown-linux-musl JUST_SHA_KEY=JUST_SHA256_X86_64
      ;;
    aarch64 | arm64)
      DEB_ARCH=arm64 JUST_TARGET=aarch64-unknown-linux-musl JUST_SHA_KEY=JUST_SHA256_AARCH64
      ;;
    *) die "unsupported architecture: $MACHINE (supported: x86_64, aarch64)" ;;
  esac
  local dpkg_arch
  dpkg_arch=$(dpkg --print-architecture)
  if [[ $dpkg_arch != "$DEB_ARCH" ]]; then
    die "the kernel is $MACHINE but the dpkg architecture is $dpkg_arch; a $DEB_ARCH userland is required"
  fi

  if grep -qiE 'microsoft|wsl' /proc/version 2>/dev/null; then
    IS_WSL=1
  fi
}

is_required_key() {
  local key
  for key in "${REQUIRED_KEYS[@]}"; do
    if [[ $1 == "$key" ]]; then
      return 0
    fi
  done
  return 1
}

# Parse the versions file in the format its header defines: plain KEY=VALUE
# lines, no "export", no quotes, no spaces around "=", comments only on their
# own lines. Any other line stops the script. The file is never sourced or
# evaluated; only the keys this script needs are kept.
load_versions() {
  local file=$1 line key value n=0
  local re_assign='^([A-Za-z_][A-Za-z0-9_]*)=(.*)$'
  local -A seen=()
  [[ -e $file ]] || die "versions file not found: $file (use --versions-file PATH)"
  [[ -f $file && -r $file ]] || die "versions file is not a readable file: $file"

  while IFS= read -r line || [[ -n $line ]]; do
    n=$((n + 1))
    if [[ $line == *$'\r'* ]]; then
      die "$file:$n: CRLF line ending; the file must use LF line endings"
    fi
    if [[ $line =~ ^[[:space:]]*$ || $line == '#'* ]]; then
      continue
    fi
    if [[ ! $line =~ $re_assign ]]; then
      die "$file:$n: not a plain KEY=VALUE line (no \"export\", no spaces around \"=\", comments only on their own lines): $line"
    fi
    key=${BASH_REMATCH[1]}
    value=${BASH_REMATCH[2]}
    if [[ $value == *[[:space:]\"\'\#\$\`\\]* ]]; then
      die "$file:$n: the value of $key contains spaces, quotes, '#', '\$', '\`' or '\\'; values must be plain words"
    fi
    if [[ -n ${seen[$key]+set} ]]; then
      die "$file:$n: $key is already defined on line ${seen[$key]}"
    fi
    seen[$key]=$n
    if is_required_key "$key"; then
      PIN[$key]=$value
    fi
  done <"$file"

  local -a missing=()
  for key in "${REQUIRED_KEYS[@]}"; do
    if [[ -z ${PIN[$key]:-} ]]; then
      missing+=("$key")
    fi
  done
  if ((${#missing[@]} > 0)); then
    die "missing or empty in $file: ${missing[*]}"
  fi

  for key in DOCKER_CE_VERSION CONTAINERD_IO_VERSION DOCKER_BUILDX_PLUGIN_VERSION DOCKER_COMPOSE_PLUGIN_VERSION; do
    if [[ ! ${PIN[$key]} =~ $PIN_RE ]]; then
      die "$key=${PIN[$key]} in $file: expected <upstream>-<Debian revision> as listed by apt-cache madison without epoch and distro suffix, e.g. 29.10.2-1 for 5:29.10.2-1~ubuntu.24.04~noble"
    fi
  done
  if [[ ! ${PIN[JUST_VERSION]} =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    die "JUST_VERSION=${PIN[JUST_VERSION]} in $file is not a release version like 1.2.3"
  fi
  for key in JUST_SHA256_X86_64 JUST_SHA256_AARCH64; do
    if [[ ! ${PIN[$key]} =~ ^[0-9a-f]{64}$ ]]; then
      die "$key in $file is not a sha256 checksum (64 lowercase hex characters)"
    fi
  done
}

pin_for_package() {
  case $1 in
    docker-ce | docker-ce-cli) printf '%s' "${PIN[DOCKER_CE_VERSION]}" ;;
    containerd.io) printf '%s' "${PIN[CONTAINERD_IO_VERSION]}" ;;
    docker-buildx-plugin) printf '%s' "${PIN[DOCKER_BUILDX_PLUGIN_VERSION]}" ;;
    docker-compose-plugin) printf '%s' "${PIN[DOCKER_COMPOSE_PLUGIN_VERSION]}" ;;
    *) return 1 ;;
  esac
}

# ---------------------------------------------------------------------------
# apt / dpkg / gpg helpers
# ---------------------------------------------------------------------------
pkg_installed() {
  local status
  # shellcheck disable=SC2016 # ${...} is a dpkg-query format, not a shell expansion
  status=$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null) || return 1
  [[ $status == installed ]]
}

installed_version() {
  if pkg_installed "$1"; then
    # shellcheck disable=SC2016 # dpkg-query format
    dpkg-query -W -f='${Version}' "$1"
  fi
}

# True if the full apt VERSION (e.g. 5:29.10.2-1~ubuntu.24.04~noble) is exactly
# the PIN (29.10.2-1) once the epoch and the distro suffix are removed.
version_matches() {
  local v=$1
  if [[ $v =~ ^[0-9]+:(.*)$ ]]; then
    v=${BASH_REMATCH[1]}
  fi
  v=${v%%~"$OS_ID".*}
  [[ $v == "$2" ]]
}

# Print every distinct version of PKG offered by Docker's repository
# (apt-cache madison) that matches PIN, one per line.
docker_repo_matches() {
  local pkg=$1 pin=$2 ver origin
  while IFS='|' read -r _ ver origin; do
    ver=${ver//[[:space:]]/}
    if [[ $origin == *download.docker.com* ]] && version_matches "$ver" "$pin"; then
      printf '%s\n' "$ver"
    fi
  done < <(apt-cache madison "$pkg" 2>/dev/null || true) | sort -u
}

apt_update_if_stale() {
  if ((APT_STALE)); then
    if ! run apt-get -q update; then
      die "apt-get update failed (see above)"
    fi
    APT_STALE=0
  fi
}

# Show what apt would do for "apt-get ARGS..." (the Inst/Remv lines of a
# simulation, downgrades and held packages marked) and stop if it would remove
# or downgrade a package not in ALLOWED (a space-separated list), or change a
# package that is on hold (apt-mark hold) and is not one of DOCKER_PACKAGES:
# an administrator's hold is never overridden.
apt_simulate() {
  local allowed=" $1 " out line pkg old new mark held changes=0
  local re_inst='^Inst ([^ :]+)(:[^ ]+)? (\[([^]]+)\] )?\(([^ ]+)'
  local re_remv='^Remv ([^ :]+)'
  local -a problems=()
  shift
  held=$'\n'$(apt-mark showhold 2>/dev/null | sed 's/:.*//' || true)$'\n'
  if ! out=$(LC_ALL=C apt-get -s "$@" 2>&1); then
    printf '%s\n' "$out" | sed 's/^/        /'
    blocker "apt cannot apply 'apt-get $*' (simulation failed, see above)"
    return 0
  fi
  info "apt simulation:"
  while IFS= read -r line; do
    if [[ $line =~ $re_remv ]]; then
      pkg=${BASH_REMATCH[1]}
      printf '        %s\n' "$line"
      changes=1
      if [[ $allowed != *" $pkg "* ]]; then
        problems+=("remove $pkg")
      fi
    elif [[ $line =~ $re_inst ]]; then
      pkg=${BASH_REMATCH[1]} old=${BASH_REMATCH[4]} new=${BASH_REMATCH[5]} mark=""
      changes=1
      if [[ -n $old ]] && dpkg --compare-versions "$new" lt "$old"; then
        mark+="   <- DOWNGRADE"
        if [[ $allowed != *" $pkg "* ]]; then
          problems+=("downgrade $pkg $old -> $new")
        fi
      fi
      if [[ $held == *$'\n'"$pkg"$'\n'* && " ${DOCKER_PACKAGES[*]} " != *" $pkg "* ]]; then
        mark+="   <- HELD"
        problems+=("change held package $pkg")
      fi
      printf '        %s%s\n' "$line" "$mark"
    fi
  done <<<"$out"
  if ((!changes)); then
    info "    (no package changes)"
  fi
  if ((${#problems[@]} > 0)); then
    blocker "apt would also change packages this script does not manage: ${problems[*]}. Resolve this by hand, then re-run."
  fi
}

# Print the fingerprint of every primary key in a key file, one per line.
# Returns non-zero if gpg cannot read the file.
key_fingerprints() {
  local home rc=0
  home=$(mktemp -d -p /tmp flumendata-gnupg.XXXXXXXX)
  GNUPGHOME=$home gpg --batch --quiet --show-keys --with-colons -- "$1" 2>/dev/null |
    awk -F: '$1 == "pub" { want = 1; next } $1 == "fpr" && want { print $10 } { want = 0 }' || rc=$?
  GNUPGHOME=$home gpgconf --kill all >/dev/null 2>&1 || true
  rm -rf -- "$home"
  return "$rc"
}

# True if FILE holds exactly one primary key and it is Docker's.
key_is_docker() {
  local fprs
  fprs=$(key_fingerprints "$1") || return 1
  [[ $fprs == "$DOCKER_GPG_FINGERPRINT" ]]
}

# Import SRC into a throwaway keyring and export only the pinned key, minimal
# (no third-party signatures), as a binary keyring DST.
export_minimal_key() {
  local home rc=0
  home=$(mktemp -d -p /tmp flumendata-gnupg.XXXXXXXX)
  {
    GNUPGHOME=$home gpg --batch --quiet --import -- "$1" &&
      GNUPGHOME=$home gpg --batch --quiet --export --export-options export-minimal \
        "$DOCKER_GPG_FINGERPRINT" >"$2"
  } 2>/dev/null || rc=$?
  GNUPGHOME=$home gpgconf --kill all >/dev/null 2>&1 || true
  rm -rf -- "$home"
  if ((rc != 0)) || [[ ! -s $2 ]]; then
    die "could not re-export Docker's key with gpg"
  fi
}

fmt_fpr() { sed -E 's/(.{4})/\1 /g; s/ $//' <<<"$1"; }

# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------
print_header() {
  local kind="" mode="apply"
  if ((IS_WSL)); then
    kind=", WSL2"
  fi
  if ((DRY_RUN)); then
    mode="dry run - nothing will be changed"
  elif ((ASSUME_YES)); then
    mode="apply (--yes)"
  fi
  step "FlumenData host bootstrap"
  info "Host:      ${OS_PRETTY:-$OS_ID $OS_VERSION_ID} ($OS_CODENAME), $MACHINE/$DEB_ARCH$kind"
  info "Mode:      $mode"
  info "Versions:  $VERSIONS_FILE"
  info "           docker-ce ${PIN[DOCKER_CE_VERSION]}, containerd.io ${PIN[CONTAINERD_IO_VERSION]}, buildx ${PIN[DOCKER_BUILDX_PLUGIN_VERSION]}, compose ${PIN[DOCKER_COMPOSE_PLUGIN_VERSION]}, just ${PIN[JUST_VERSION]}"
}

check_systemd() {
  local pid1=""
  if [[ -r /proc/1/comm ]]; then
    read -r pid1 </proc/1/comm || true
  fi
  if [[ $pid1 == systemd && -d /run/systemd/system ]]; then
    ok "systemd is PID 1"
    return 0
  fi
  if ((IS_WSL)); then
    info "Docker runs as a systemd service. Enable systemd with '[boot] systemd=true' in /etc/wsl.conf,"
    info "then run 'wsl --shutdown' from Windows and reopen the distro ($DOCS_PAGE#wsl2)."
  else
    info "Docker runs as a systemd service: use a systemd-based installation of a supported distribution."
  fi
  blocker "systemd is not running as PID 1 (PID 1 is '${pid1:-unknown}')"
}

check_cgroup() {
  if [[ -f /sys/fs/cgroup/cgroup.controllers ]]; then
    ok "cgroup v2 (unified hierarchy) is mounted at /sys/fs/cgroup"
  else
    blocker "cgroup v2 not found (/sys/fs/cgroup/cgroup.controllers is missing); see $DOCS_PAGE#cgroup-v2-not-found"
  fi
}

check_memory() {
  local kb gib class what="memory"
  kb=$(awk '$1 == "MemTotal:" { print $2 }' /proc/meminfo)
  if [[ ! $kb =~ ^[0-9]+$ ]]; then
    warn "could not read MemTotal from /proc/meminfo"
    return 0
  fi
  gib=$(awk -v k="$kb" 'BEGIN { printf "%.1f", k / 1048576 }')
  if ((IS_WSL)); then
    what="memory of the WSL2 VM"
  fi
  if ((kb / 1024 < MEM_16G_MIB)); then
    warn "$what: $gib GiB, below the 16 GB class. What fits: $DOCS_PAGE#memory-and-profiles"
    return 0
  elif ((kb / 1024 < MEM_24G_MIB)); then
    class="16 GB class"
  else
    class="24 GB class or more"
  fi
  ok "$what: $gib GiB ($class). What fits: $DOCS_PAGE#memory-and-profiles"
}

check_wsl() {
  info "WSL2 detected: memory, CPUs and systemd are set as described in $DOCS_PAGE#wsl2"
  info "(this script never changes Windows files)."
  if [[ $REPO_ROOT == /mnt/[a-zA-Z]/* ]]; then
    warn "the repository is at $REPO_ROOT, on a Windows drive. Keep the repository and all FlumenData data on the Linux filesystem (e.g. ~/FlumenData): /mnt/<drive> is much slower and does not keep Linux permissions."
  else
    ok "the repository is on the Linux filesystem ($REPO_ROOT)"
  fi
  local docker_path=""
  docker_path=$(command -v docker 2>/dev/null || true)
  if [[ -n $docker_path && $(readlink -f -- "$docker_path") == /mnt/wsl/docker-desktop* ]]; then
    warn "'docker' in PATH ($docker_path) comes from Docker Desktop's WSL integration. Disable the integration for this distro (Docker Desktop > Settings > Resources > WSL integration) so only the Docker Engine installed here is used."
  fi
}

check_host() {
  step "Checking the host"
  check_systemd
  check_cgroup
  check_memory
  if ((IS_WSL)); then
    check_wsl
  fi
}

ensure_prerequisites() {
  step "Prerequisites (from the distribution's repositories)"
  local -a missing=()
  local pkg
  for pkg in ca-certificates curl gpg; do
    if ! pkg_installed "$pkg"; then
      missing+=("$pkg")
    fi
  done
  # Docker loads its AppArmor profile with apparmor_parser when the kernel enforces AppArmor.
  if [[ $(cat /sys/module/apparmor/parameters/enabled 2>/dev/null || true) == Y ]] &&
    ! command -v apparmor_parser >/dev/null 2>&1; then
    missing+=(apparmor)
  fi
  if ((${#missing[@]} == 0)); then
    ok "ca-certificates, curl and gpg are installed"
    return 0
  fi
  info "missing: ${missing[*]}"
  apt_update_if_stale
  run env DEBIAN_FRONTEND=noninteractive apt-get -y -q install --no-install-recommends "${missing[@]}"
}

# Remove the installed packages among the given ones after a simulation and a
# confirmation. A declined confirmation stops the script when REQUIRED is 1;
# an optional removal (REQUIRED 0) without a terminal and without --yes is
# treated as declined.
remove_packages() {
  local title=$1 required=$2
  shift 2
  local -a installed=() args=()
  local pkg
  for pkg in "$@"; do
    if pkg_installed "$pkg"; then
      installed+=("$pkg")
    fi
  done
  if ((${#installed[@]} == 0)); then
    ok "none installed ($*)"
    return 0
  fi
  warn "$title: ${installed[*]}"
  args=(remove "${installed[@]}")
  apt_simulate "${installed[*]}" "${args[@]}"
  info "Images, containers and volumes in /var/lib/docker are kept (remove, not purge)."
  if ((!required && !ASSUME_YES && !DRY_RUN)) && [[ ! -t 0 ]]; then
    warn "kept ${installed[*]} (no terminal to confirm the removal; use --yes to remove them)"
    return 0
  fi
  if ! confirm "Remove ${installed[*]}?"; then
    if ((required)); then
      die "aborted: remove ${installed[*]} yourself, or re-run and accept"
    fi
    warn "kept ${installed[*]}"
    return 0
  fi
  run env DEBIAN_FRONTEND=noninteractive apt-get -y -q "${args[@]}"
}

remove_conflicting_packages() {
  step "Conflicting distribution packages"
  remove_packages "installed packages conflict with Docker's official packages" 1 "${CONFLICTING_PACKAGES[@]}"
}

remove_unused_extras() {
  step "Unused packages from Docker's repository"
  remove_packages "installed but not used by FlumenData (they would drift past the held engine)" 0 "${UNUSED_DOCKER_EXTRAS[@]}"
}

# Any other apt source for download.docker.com would make apt fail with
# "Conflicting values set for option Signed-By"; the user fixes it by hand.
check_other_docker_sources() {
  local f
  local -a files=()
  for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
    if [[ -f $f && $f != "$DOCKER_SOURCES" ]] && grep -Eq '^[^#]*download\.docker\.com' "$f"; then
      files+=("$f")
    fi
  done
  if ((${#files[@]} == 0)); then
    ok "no other apt source points to download.docker.com"
    return 0
  fi
  info "Other apt sources point to download.docker.com:"
  for f in "${files[@]}"; do
    info "  $f"
    grep -nE '^[^#]*download\.docker\.com' "$f" | sed 's/^/          line /'
  done
  info "Fix them by hand, then re-run this script:"
  for f in "${files[@]}"; do
    if [[ $f == /etc/apt/sources.list ]]; then
      printf '        %s\n' "sudo sed -i.bak '/download\\.docker\\.com/d' /etc/apt/sources.list"
    else
      printf '        %s\n' "sudo rm -- $f    # if it only lists Docker's repository; otherwise edit it and delete the lines above"
    fi
  done
  blocker "other apt sources for download.docker.com conflict with $DOCKER_SOURCES: ${files[*]}"
}

# Warn when Docker's key is trusted through the legacy apt-key keyrings, where
# it may sign any repository.
check_legacy_trust() {
  local f fprs
  for f in /etc/apt/trusted.gpg /etc/apt/trusted.gpg.d/*; do
    if [[ ! -f $f || ! -r $f ]]; then
      continue
    fi
    fprs=$(key_fingerprints "$f") || continue
    if [[ $'\n'"$fprs"$'\n' == *$'\n'"$DOCKER_GPG_FINGERPRINT"$'\n'* ]]; then
      warn "Docker's key is in $f (legacy apt-key trust: it is accepted for every repository). Remove it as described in $DOCS_PAGE#dockers-key-in-the-legacy-apt-keyrings"
    fi
  done
}

install_docker_key() {
  local url=$1 got=""
  if ((DRY_RUN)); then
    info "[dry-run] would download $url, require that its only primary key is"
    info "          $(fmt_fpr "$DOCKER_GPG_FINGERPRINT"), and install a minimal export of that key"
    info "          (gpg --export --export-options export-minimal) as $DOCKER_KEYRING (0644)"
    run install -m 0755 -d /etc/apt/keyrings
    return 0
  fi
  ensure_tmp_dir
  download "$url" "$TMP_DIR/docker.asc"
  if ! got=$(key_fingerprints "$TMP_DIR/docker.asc"); then
    got="unreadable key file"
  fi
  if [[ $got != "$DOCKER_GPG_FINGERPRINT" ]]; then
    die "Docker's apt key fingerprint mismatch: expected $DOCKER_GPG_FINGERPRINT, got '${got//$'\n'/ }'. Nothing was changed in the apt configuration."
  fi
  ok "downloaded key verified: $(fmt_fpr "$got")"
  info "re-exporting only that key (minimal) as a binary keyring"
  export_minimal_key "$TMP_DIR/docker.asc" "$TMP_DIR/docker.gpg"
  key_is_docker "$TMP_DIR/docker.gpg" || die "the re-exported keyring does not hold exactly Docker's key"
  run install -m 0755 -d /etc/apt/keyrings
  run install -m 0644 -o root -g root "$TMP_DIR/docker.gpg" "$DOCKER_KEYRING"
}

setup_docker_repo() {
  step "Docker apt repository"
  local repo_url="https://download.docker.com/linux/$OS_ID"
  local sources_content has_gpg=0
  sources_content=$(printf 'Types: deb\nURIs: %s\nSuites: %s\nComponents: stable\nArchitectures: %s\nSigned-By: %s' \
    "$repo_url" "$OS_CODENAME" "$DEB_ARCH" "$DOCKER_KEYRING")
  if command -v gpg >/dev/null 2>&1; then
    has_gpg=1
  fi

  check_other_docker_sources
  if ((has_gpg)); then
    check_legacy_trust
  fi

  if [[ -f $DOCKER_KEYRING ]] && ((has_gpg)) && key_is_docker "$DOCKER_KEYRING"; then
    ok "$DOCKER_KEYRING holds only Docker's key ($(fmt_fpr "$DOCKER_GPG_FINGERPRINT"))"
  else
    if [[ -f $DOCKER_KEYRING ]]; then
      warn "$DOCKER_KEYRING does not hold exactly Docker's key; it will be replaced"
    fi
    install_docker_key "$repo_url/gpg"
    APT_STALE=1
  fi

  if [[ -f $DOCKER_SOURCES && $(<"$DOCKER_SOURCES") == "$sources_content" ]]; then
    ok "$DOCKER_SOURCES is configured ($OS_ID $OS_CODENAME, $DEB_ARCH)"
  else
    if [[ -f $DOCKER_SOURCES ]]; then
      info "$DOCKER_SOURCES has other content; it is managed by this script and will be rewritten"
    fi
    write_file "$DOCKER_SOURCES" 0644 "$sources_content"
    APT_STALE=1
  fi
}

hold_docker_packages() {
  local held pkg
  local -a to_hold=()
  held=$(apt-mark showhold 2>/dev/null || true)
  for pkg in "${DOCKER_PACKAGES[@]}"; do
    if [[ $'\n'"$held"$'\n' != *$'\n'"$pkg"$'\n'* ]]; then
      to_hold+=("$pkg")
    fi
  done
  if ((${#to_hold[@]} == 0)); then
    ok "held at the pinned versions (apt-mark hold)"
  else
    run apt-mark hold "${to_hold[@]}"
  fi
}

install_docker_packages() {
  step "Docker Engine packages (pinned)"
  local pkg pin current unresolved=0
  local -a pending=() changes=() specs=() flags=() args=() matches=()
  for pkg in "${DOCKER_PACKAGES[@]}"; do
    pin=$(pin_for_package "$pkg")
    current=$(installed_version "$pkg")
    if [[ -n $current ]] && version_matches "$current" "$pin"; then
      ok "$pkg $current (pinned $pin)"
    else
      pending+=("$pkg")
      if [[ -n $current ]]; then
        changes+=("$pkg: installed $current, pinned $pin")
      else
        info "$pkg: not installed, pinned $pin"
      fi
    fi
  done
  if ((${#pending[@]} == 0)); then
    ok "all Docker packages are at the pinned versions"
    hold_docker_packages
    return 0
  fi

  apt_update_if_stale
  for pkg in "${DOCKER_PACKAGES[@]}"; do
    pin=$(pin_for_package "$pkg")
    mapfile -t matches < <(docker_repo_matches "$pkg" "$pin")
    if ((${#matches[@]} == 1)); then
      info "$pkg $pin -> ${matches[0]}"
      specs+=("$pkg=${matches[0]}")
    elif ((${#matches[@]} > 1)); then
      blocker "$pkg $pin matches more than one version in Docker's apt repository: ${matches[*]}"
      specs+=("$pkg=UNRESOLVED-$pin")
      unresolved=1
    elif ((DRY_RUN)); then
      info "[dry-run] $pkg $pin: not in the current apt lists (Docker's repository not added yet or lists not"
      info "          refreshed); a real run resolves it with 'apt-cache madison $pkg' after apt-get update"
      specs+=("$pkg=UNRESOLVED-$pin")
      unresolved=1
    else
      die "$pkg $pin is not in Docker's apt repository for $OS_ID $OS_CODENAME ($DEB_ARCH); compare $VERSIONS_FILE with 'apt-cache madison $pkg'"
    fi
  done

  if ((${#changes[@]} > 0)); then
    flags=(--allow-downgrades --allow-change-held-packages)
  fi
  # No recommends: they would pull docker-ce-rootless-extras at an unpinned version.
  args=(install --no-install-recommends "${flags[@]}" "${specs[@]}")
  if ((unresolved)); then
    info "[dry-run] the apt simulation runs once every version is resolved"
  else
    apt_simulate "${DOCKER_PACKAGES[*]}" "${args[@]}"
  fi
  if ((${#changes[@]} > 0)); then
    warn "installed Docker packages differ from the pinned versions:"
    printf '        %s\n' "${changes[@]}"
    if ! confirm "Change them to the pinned versions?"; then
      die "aborted: the installed Docker packages were left unchanged"
    fi
  fi
  run env DEBIAN_FRONTEND=noninteractive apt-get -y -q "${args[@]}"

  if ((!DRY_RUN)); then
    for pkg in "${DOCKER_PACKAGES[@]}"; do
      current=$(installed_version "$pkg")
      pin=$(pin_for_package "$pkg")
      version_matches "$current" "$pin" ||
        die "$pkg is at '${current:-not installed}' after the install; expected $pin"
    done
    ok "Docker packages installed at the pinned versions"
  fi
  hold_docker_packages
}

enable_docker_service() {
  step "docker.service"
  local enabled active
  enabled=$(systemctl is-enabled docker.service 2>/dev/null || true)
  active=$(systemctl is-active docker.service 2>/dev/null || true)
  if [[ $enabled == enabled && $active == active ]]; then
    ok "docker.service is enabled and running"
  else
    run systemctl enable --now docker.service
  fi
}

relogin_hint() {
  if ((IS_WSL)); then
    info "Start a new session: close every terminal and VS Code window connected to this distro, or run"
    info "'wsl --terminate ${WSL_DISTRO_NAME:-<distro>}' (or 'wsl --shutdown') from Windows, then reopen it."
  else
    info "Start a new session: log out and back in (or reconnect over SSH)."
  fi
}

configure_docker_group() {
  step "docker group"
  if ((!DOCKER_GROUP)); then
    info "skipped (--no-docker-group). Use 'sudo docker ...', or later: sudo usermod -aG docker <user>"
    return 0
  fi
  local user=${SUDO_USER:-} hint=""
  if [[ -z $user ]] && ((DRY_RUN && EUID != 0)); then
    # No passwd entry for this uid: no name, so no user to add (handled as "no sudo user" below).
    user=$(id -un 2>/dev/null) || user=""
  fi
  if [[ -z $user || $user == root ]]; then
    hint=$(logname 2>/dev/null || true)
    info "No sudo user detected (root login or su), so no user is added to the docker group."
    if [[ -n $hint && $hint != root ]]; then
      info "To give $hint access, run as root: usermod -aG docker $hint"
    else
      info "To give a user access, run as root: usermod -aG docker <user>"
    fi
    info "Then that user starts a new login session."
    return 0
  fi
  getent passwd "$user" >/dev/null || die "user '$user' not found"

  if [[ " $(id -nG "$user") " == *" docker "* ]]; then
    ok "$user is already in the docker group (root-equivalent on this host)"
    return 0
  fi
  warn "members of the docker group are root-equivalent on this host: they can start privileged containers and mount any host path. Without it, use 'sudo docker ...'."
  if ! confirm "Add $user to the docker group?"; then
    info "$user was not added. Use 'sudo docker ...', or later: sudo usermod -aG docker $user"
    return 0
  fi
  if ! getent group docker >/dev/null; then
    if ((DRY_RUN)); then
      info "[dry-run] the docker group is created by the docker-ce package"
    else
      run groupadd --system docker
    fi
  fi
  run usermod -aG docker "$user"
  GROUP_CHANGED=1
  relogin_hint
}

install_just() {
  local version=${PIN[JUST_VERSION]} sha=${PIN[$JUST_SHA_KEY]}
  step "just $version"
  local current=""
  if [[ -x $JUST_INSTALL_PATH ]]; then
    current=$("$JUST_INSTALL_PATH" --version 2>/dev/null | awk '{ print $2 }') || true
  fi

  if [[ $current == "$version" ]]; then
    ok "$JUST_INSTALL_PATH is just $version"
  else
    if [[ -n $current ]]; then
      warn "$JUST_INSTALL_PATH is just $current; pinned is $version"
      if ! confirm "Replace it with just $version?"; then
        die "aborted: $JUST_INSTALL_PATH was left at just $current"
      fi
    fi
    local asset="just-${version}-${JUST_TARGET}.tar.gz"
    local url="https://github.com/casey/just/releases/download/${version}/${asset}"
    if ((DRY_RUN)); then
      info "[dry-run] would download $url"
      info "          verify sha256 $sha ($JUST_SHA_KEY) before extracting,"
      info "          extract only the 'just' binary and install it as $JUST_INSTALL_PATH (0755)"
    else
      ensure_tmp_dir
      local dir="$TMP_DIR/just"
      mkdir -p -- "$dir/extract"
      download "$url" "$dir/$asset"
      if ! printf '%s  %s\n' "$sha" "$dir/$asset" | sha256sum --check --strict --quiet -; then
        die "sha256 mismatch for $asset: expected $sha ($JUST_SHA_KEY), got $(sha256sum "$dir/$asset" | awk '{ print $1 }')"
      fi
      ok "sha256 verified: $sha"
      tar -xzf "$dir/$asset" -C "$dir/extract" --no-same-owner just
      [[ -f $dir/extract/just ]] || die "the archive $asset does not contain the 'just' binary"
      run install -m 0755 -o root -g root "$dir/extract/just" "$JUST_INSTALL_PATH"
      current=$("$JUST_INSTALL_PATH" --version | awk '{ print $2 }')
      [[ $current == "$version" ]] || die "$JUST_INSTALL_PATH reports version '$current'; expected $version"
    fi
  fi

  local other
  while IFS= read -r other; do
    if [[ -n $other && $(readlink -f -- "$other") != "$JUST_INSTALL_PATH" ]]; then
      warn "another just exists at $other; make sure $(dirname -- "$JUST_INSTALL_PATH") comes first in PATH (or remove it)"
    fi
  done < <(type -ap just 2>/dev/null || true)
}

verify_installation() {
  step "Verification"
  if ((DRY_RUN)); then
    info "[dry-run] would run: docker version; docker compose version; docker buildx version;"
    info "          $JUST_INSTALL_PATH --version; docker info (cgroup driver and version)"
    return 0
  fi
  if ! run docker version; then
    die "docker version failed: check 'systemctl status docker' and 'journalctl -u docker'"
  fi
  run docker compose version
  run docker buildx version
  run "$JUST_INSTALL_PATH" --version
  local cgroup_info server compose
  cgroup_info=$(docker info --format '{{.CgroupDriver}} {{.CgroupVersion}}')
  info "docker info: cgroup driver ${cgroup_info% *}, cgroup version ${cgroup_info#* }"
  if [[ ${cgroup_info#* } != 2 ]]; then
    warn "Docker reports cgroup version ${cgroup_info#* }; FlumenData expects cgroup v2"
  fi
  server=$(docker version --format '{{.Server.Version}}')
  compose=$(docker compose version --short)
  if [[ $server != "${PIN[DOCKER_CE_VERSION]%-*}" ]]; then
    warn "the Docker server reports $server; pinned ${PIN[DOCKER_CE_VERSION]}"
  fi
  if [[ ${compose#v} != "${PIN[DOCKER_COMPOSE_PLUGIN_VERSION]%-*}" ]]; then
    warn "docker compose reports $compose; pinned ${PIN[DOCKER_COMPOSE_PLUGIN_VERSION]}"
  fi
}

print_summary() {
  step "Summary"
  if ((${#WARNINGS[@]} > 0)); then
    info "Warnings:"
    printf '      - %s\n' "${WARNINGS[@]}"
  fi
  if ((DRY_RUN)); then
    if ((${#BLOCKERS[@]} > 0)); then
      info "Blockers (a real run stops at the first one):"
      printf '      - %s\n' "${BLOCKERS[@]}"
      info "Dry run finished: nothing was changed. Fix the blockers, then run: sudo $0"
      exit 1
    fi
    info "Dry run finished: nothing was changed. To apply: sudo $0"
    return 0
  fi
  if ((GROUP_CHANGED)); then
    relogin_hint
  fi
  info "The host is ready. Next steps: $DOCS_PAGE#next-steps"
}

main() {
  ORIGINAL_ARGS=("$@")
  parse_args "$@"
  require_root
  check_tmp
  detect_platform
  load_versions "$VERSIONS_FILE"
  print_header
  check_host
  ensure_prerequisites
  remove_conflicting_packages
  remove_unused_extras
  setup_docker_repo
  install_docker_packages
  enable_docker_service
  configure_docker_group
  install_just
  verify_installation
  print_summary
}

main "$@"
