#!/usr/bin/env python3
"""Download every artifact whose checksum versions.env declares and verify it (task 1.8).

The Dockerfiles verify a checksum only for the architecture they build (the CI runner's),
so a wrong aarch64 checksum would stay unnoticed until someone builds on arm64. This check
downloads every artifact for BOTH architectures and compares its sha256 with versions.env:

* every `ADD --checksum=sha256:${KEY} <url>` of images/**/Dockerfile (the Maven JARs and
  both python-build-standalone archives), with ${VAR} resolved from versions.env and the
  ARG defaults of the Dockerfile;
* the `just` release tarballs for x86_64 and aarch64 (the URL scripts/bootstrap-host.sh
  builds).

It downloads a few hundred MB, so CI runs it only when versions.env or a Dockerfile
changes and in the weekly schedule. Standard library only; each file is hashed while
streaming and never stored.

A JAR comes from Maven Central or, when Central refuses (it limits the addresses that hosted
runners share), from Google's mirror of it; the log says which. An answer that is not a jar is
a refusal, not a mismatch.

Usage: check-checksums.py   (exit 1 on any mismatch or download failure)
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_env() -> dict[str, str]:
    env = {}
    for line in (ROOT / "versions.env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(\S*)$", line)
        if m:
            env[m.group(1)] = m.group(2)
    return env


def substitute(text: str, variables: dict[str, str]) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in variables:
            raise SystemExit(f"check-checksums: ${{{name}}} is neither in versions.env nor an ARG default")
        return variables[name]

    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", repl, text)


def dockerfile_artifacts(env: dict[str, str]) -> list[tuple[str, str, str]]:
    """(label, url, expected sha256) for each checksummed ADD."""
    found = []
    for dockerfile in sorted(ROOT.glob("images/**/Dockerfile")):
        text = dockerfile.read_text(encoding="utf-8").replace("\\\n", " ")
        variables = dict(env)
        for m in re.finditer(r"^ARG ([A-Z0-9_]+)=(\S+)$", text, re.M):
            variables.setdefault(m.group(1), m.group(2))
        add_re = r"^ADD\s+(?:--\S+\s+)*?--checksum=sha256:(\$\{[A-Z0-9_]+\})\s+(\S+)\s+\S+\s*$"
        for m in re.finditer(add_re, text, re.M):
            key = m.group(1)[2:-1]
            if key not in env:
                where = dockerfile.relative_to(ROOT)
                raise SystemExit(f"check-checksums: {key} used by {where} is not in versions.env")
            found.append((key, substitute(m.group(2), variables), env[key]))
    return found


# Checksums with no Dockerfile consumer yet (the Unity Catalog proof of concept, phase 5):
# explicit Maven Central URL templates from the artifact coordinates documented in
# versions.env (io.unitycatalog:<artifact>:${UNITYCATALOG_VERSION}). When a Dockerfile starts
# consuming a key, the Dockerfile URL is used and the template is ignored.
MAVEN = "https://repo1.maven.org/maven2"
# Google's mirror: the checksum decides, whoever sends the file. The builds use the same URL
# (MAVEN_MIRROR in scripts/ci/lib.sh, for build_retry); main() fails when the two differ.
MAVEN_MIRROR = "https://maven-central.storage-download.googleapis.com/maven2"


def check_mirror_is_the_builds() -> None:
    """The mirror this check falls back to must be the one the builds use."""
    text = (ROOT / "scripts/ci/lib.sh").read_text(encoding="utf-8")
    m = re.search(r"^MAVEN_MIRROR=(\S+)$", text, re.M)
    if not m or m.group(1) != MAVEN_MIRROR:
        found = m.group(1) if m else "no MAVEN_MIRROR= line"
        raise SystemExit(f"check-checksums: MAVEN_MIRROR differs from lib.sh ({found} against {MAVEN_MIRROR})")


TEMPLATES = {
    "UNITYCATALOG_SPARK_SHA256": "{m}/io/unitycatalog/${{UNITYCATALOG_SPARK_ARTIFACT}}/${{UNITYCATALOG_VERSION}}/"
    "${{UNITYCATALOG_SPARK_ARTIFACT}}-${{UNITYCATALOG_VERSION}}.jar",
    "UNITYCATALOG_CLIENT_SHA256": "{m}/io/unitycatalog/unitycatalog-client/${{UNITYCATALOG_VERSION}}/"
    "unitycatalog-client-${{UNITYCATALOG_VERSION}}.jar",
    "UNITYCATALOG_HADOOP_SHA256": "{m}/io/unitycatalog/unitycatalog-hadoop/${{UNITYCATALOG_VERSION}}/"
    "unitycatalog-hadoop-${{UNITYCATALOG_VERSION}}.jar",
}


def templated_artifacts(env: dict[str, str], consumed: set[str]) -> list[tuple[str, str, str]]:
    return [
        (key, substitute(tpl.format(m=MAVEN), env), env[key]) for key, tpl in TEMPLATES.items() if key not in consumed
    ]


def just_artifacts(env: dict[str, str]) -> list[tuple[str, str, str]]:
    version = env["JUST_VERSION"]
    out = []
    for arch, key in (("x86_64", "JUST_SHA256_X86_64"), ("aarch64", "JUST_SHA256_AARCH64")):
        asset = f"just-{version}-{arch}-unknown-linux-musl.tar.gz"
        out.append((key, f"https://github.com/casey/just/releases/download/{version}/{asset}", env[key]))
    return out


def pause_before_retry(exc: Exception, attempt: int) -> float:
    """Seconds to wait. A server that refuses for now (Maven Central limits the addresses that
    hosted runners share) needs much longer than a dropped connection."""
    if isinstance(exc, urllib.error.HTTPError) and (exc.code == 429 or exc.code >= 500):
        asked = exc.headers.get("Retry-After", "") if exc.headers else ""
        return min(300, max(30 * 2**attempt, int(asked) if asked.isdigit() else 0))
    return 2 * (attempt + 1)


class NotAJar(OSError):
    """The server answered 200 with something that is not a jar (an error page)."""


def sources_of(url: str) -> list[str]:
    """Maven Central first, then its mirror: Central refuses hosted runners for long periods."""
    return [url, MAVEN_MIRROR + url.removeprefix(MAVEN)] if url.startswith(f"{MAVEN}/") else [url]


def sha256_of(url: str) -> tuple[str, int, str]:
    """The sha256, the size and the URL that answered."""
    last: dict[str, Exception] = {}  # by source
    sources = sources_of(url)
    attempts = 2 * len(sources) if len(sources) > 1 else 4
    for attempt in range(attempts):
        source = sources[attempt % len(sources)]
        # No pause before a source is asked for the first time.
        if source in last:
            time.sleep(pause_before_retry(last[source], attempt // len(sources) - 1))
        try:
            digest, size, head = hashlib.sha256(), 0, b""
            req = urllib.request.Request(source, headers={"User-Agent": "ci-checksum-check"})
            with urllib.request.urlopen(req, timeout=120) as response:  # noqa: S310 (https URLs from versions.env)
                while chunk := response.read(1 << 20):
                    head = head or chunk[:200]
                    digest.update(chunk)
                    size += len(chunk)
                kind = response.headers.get("Content-Type", "")
                if response.length:
                    raise OSError(f"the connection closed {response.length} bytes early")
            if source.endswith(".jar") and not head.startswith(b"PK"):
                raise NotAJar(f"not a jar: {size} bytes, Content-Type {kind!r}, starts with {head!r}")
            return digest.hexdigest(), size, source
        except (OSError, http.client.HTTPException) as exc:
            last[source] = exc
            print(f"  {source}: {exc}", file=sys.stderr, flush=True)
            # The URL of the Dockerfile must exist: a plain `just build` knows no other.
            if source == url and isinstance(exc, urllib.error.HTTPError) and exc.code in (404, 410):
                break
    raise SystemExit(f"check-checksums: cannot download {url}: {last[url]}")


def main() -> int:
    check_mirror_is_the_builds()
    env = load_env()
    artifacts: dict[str, tuple[str, str]] = {}
    from_docker = dockerfile_artifacts(env)
    consumed = {key for key, _, _ in from_docker} | {key for key, _, _ in just_artifacts(env)}
    all_items = [*from_docker, *just_artifacts(env), *templated_artifacts(env, consumed)]
    # Every checksum key must be verified: fail on one that is neither consumed nor templated.
    unverified = sorted(k for k in env if "_SHA256" in k and k not in {key for key, _, _ in all_items})
    if unverified:
        print(f"check-checksums: no URL for {', '.join(unverified)}: add a template to TEMPLATES", file=sys.stderr)
        return 1
    for key, url, expected in all_items:
        if not url.startswith("https://"):
            print(f"check-checksums: {key}: {url} is not https", file=sys.stderr)
            return 1
        artifacts.setdefault(url, (key, expected))
    started, total, bad, mirrored = time.monotonic(), 0, 0, 0
    for url, (key, expected) in sorted(artifacts.items(), key=lambda kv: kv[1][0]):
        actual, size, source = sha256_of(url)
        total += size
        if actual == expected:
            via = "" if source == url else "  (from the mirror)"
            mirrored += source != url
            print(f"  ok    {key}  {size:>11,} bytes  {url.rsplit('/', 1)[-1]}{via}")
        else:
            bad += 1
            print(f"  FAIL  {key}: expected {expected}, got {actual}\n        {source}", file=sys.stderr)
    seconds = time.monotonic() - started
    print(f"check-checksums: {len(artifacts)} artifacts, {total / 1e6:.1f} MB downloaded in {seconds:.0f} s")
    if mirrored:
        note = f"{mirrored} of {len(artifacts)} artifacts: Maven Central refused them, its mirror has the pinned bytes"
        actions = os.environ.get("GITHUB_ACTIONS") == "true"
        print(f"::warning title=checked against the mirror only::{note}" if actions else f"check-checksums: {note}")
    if bad:
        print(f"check-checksums: {bad} mismatch(es)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
