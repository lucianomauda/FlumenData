#!/usr/bin/env python3
"""Validate the raw manifests of every *_IMAGE of versions.env (task 1.8).

Input: a directory with one file KEY.json per image, each the output of
`docker buildx imagetools inspect --raw <repo>:<tag>@sha256:<digest>`.
Checks, per image:
* the sha256 of the raw bytes equals the pinned digest (the registry really serves that content);
* it is an image index (OCI or Docker manifest list), as the docs state ("multi-arch index");
* it lists linux/amd64 and linux/arm64.

Usage: check-image-index.py DIRECTORY   (exit 1 on any finding)
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}


def main(argv: list[str]) -> int:
    directory = Path(argv[1])
    pinned = {}
    for line in (ROOT / "versions.env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*_IMAGE)=\S+@sha256:([0-9a-f]{64})$", line)
        if m:
            pinned[m.group(1)] = m.group(2)
    errors = []
    for key, digest in sorted(pinned.items()):
        path = directory / f"{key}.json"
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"{key}: no manifest was fetched")
            continue
        raw = path.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if actual != digest:
            errors.append(f"{key}: the registry serves sha256:{actual}, pinned sha256:{digest}")
        doc = json.loads(raw)
        if doc.get("mediaType") not in INDEX_TYPES:
            errors.append(f"{key}: not an image index (mediaType {doc.get('mediaType')!r})")
            continue
        platforms = {(m["platform"]["os"], m["platform"]["architecture"]) for m in doc["manifests"] if "platform" in m}
        for want in (("linux", "amd64"), ("linux", "arm64")):
            if want not in platforms:
                errors.append(f"{key}: no linux/{want[1]} entry in the index")
    for e in errors:
        print(f"check-image-index: {e}", file=sys.stderr)
    if errors:
        print(f"check-image-index: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    print(f"check-image-index: ok ({len(pinned)} images: digest served, index, linux/amd64 and linux/arm64)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
