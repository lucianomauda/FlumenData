#!/usr/bin/env bash
# cosign verification of the pinned images that publish signatures (task 1.8), with
# COSIGN_IMAGE. Tools without signatures (hadolint, ShellCheck) cannot be verified;
# docs/reference/compatibility.md ("Verifying the pinned third-party images")
# records which images publish one.
#
#   trivy         TRIVY_IMAGE: keyless, signed by Aqua's release workflow (GitHub
#                 Actions OIDC). The identity embeds the tag of TRIVY_IMAGE, so no
#                 version literal lives here.
#   socket-proxy  DOCKER_SOCKET_PROXY_IMAGE: signed with the project's key pair; the
#                 public key is a trust anchor, committed in .github/cosign/ and
#                 checked against the fingerprint below, so a version-bump change
#                 cannot replace it silently.
#
# Usage: scripts/ci/verify-signatures.sh [trivy] [socket-proxy]   (default: both)
set -euo pipefail
# shellcheck source=scripts/ci/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
require_cmd docker

# Trust anchor: SHA-256 of the PEM file of the wollomatic/socket-proxy cosign public key.
# First-party sources (identical): https://raw.githubusercontent.com/wollomatic/socket-proxy/1.14.0/cosign.pub
# and https://github.com/wollomatic/socket-proxy/blob/main/SECURITY.md
readonly SOCKET_PROXY_KEY_SHA256=d42f66d2cf647897edc9a6425449d949e6a75e5cf20c5cd18ea7bd369701e5b1
readonly SOCKET_PROXY_KEY="$REPO_ROOT/.github/cosign/socket-proxy.pub"
# Trust anchor: the keyless identity of Aqua's release workflow.
readonly TRIVY_OIDC_ISSUER=https://token.actions.githubusercontent.com

cosign() { docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp "$@"; }

verify_trivy() {
  local image tag
  image="$(ver TRIVY_IMAGE)"
  tag="${image#*:}"; tag="${tag%%@*}"
  echo "cosign: verifying $image (keyless)"
  cosign "$(ver COSIGN_IMAGE)" verify \
    --certificate-identity "https://github.com/aquasecurity/trivy/.github/workflows/reusable-release.yaml@refs/tags/v${tag}" \
    --certificate-oidc-issuer "$TRIVY_OIDC_ISSUER" \
    "$image" >/dev/null
  echo "cosign: TRIVY_IMAGE ok"
}

verify_socket_proxy() {
  local image got
  image="$(ver DOCKER_SOCKET_PROXY_IMAGE)"
  got="$(sha256sum "$SOCKET_PROXY_KEY" | cut -d' ' -f1)"
  if [ "$got" != "$SOCKET_PROXY_KEY_SHA256" ]; then
    echo "cosign: $SOCKET_PROXY_KEY has sha256 $got, expected $SOCKET_PROXY_KEY_SHA256" >&2
    return 1
  fi
  echo "cosign: verifying $image (key $SOCKET_PROXY_KEY_SHA256)"
  cosign -v "$SOCKET_PROXY_KEY:/cosign.pub:ro" "$(ver COSIGN_IMAGE)" verify --key /cosign.pub "$image" >/dev/null
  echo "cosign: DOCKER_SOCKET_PROXY_IMAGE ok"
}

targets=("$@")
[ "${#targets[@]}" -gt 0 ] || targets=(trivy socket-proxy)
for t in "${targets[@]}"; do
  case "$t" in
    trivy) verify_trivy ;;
    socket-proxy) verify_socket_proxy ;;
    *) echo "unknown target: $t" >&2; exit 2 ;;
  esac
done
