#!/usr/bin/env python3
"""Read a `docker buildx bake --metadata-file` JSON and print one line per image.

Output (tab separated): <image name> <containerimage.digest> <containerimage.config.digest>.
The digests are computed by BuildKit from the image content, so they do not depend on the
engine's image store (classic overlay2 or containerd), unlike `docker image inspect .Id`.
Depending on the exporter one of them may be absent; it is then printed as "-".

Usage: image-record.py METADATA.json
"""

from __future__ import annotations

import json
import sys


def main(argv: list[str]) -> int:
    with open(argv[1], encoding="utf-8") as f:
        meta = json.load(f)
    rows = []
    for target, info in sorted(meta.items()):
        name = info.get("image.name")
        digest = info.get("containerimage.digest")
        config = info.get("containerimage.config.digest")
        if not name or not (digest or config):
            print(f"image-record: target {target} has no image name or digest in the metadata", file=sys.stderr)
            return 1
        rows.append((name.split(",")[0], digest or "-", config or "-"))
    print("\n".join("\t".join(r) for r in rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
