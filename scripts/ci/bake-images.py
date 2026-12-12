#!/usr/bin/env python3
"""Print the image names of the default bake group (reads `docker buildx bake --print` JSON on stdin).

The images that CI builds, records, compares and scans come from docker-bake.hcl itself,
so a new image added to the default group is picked up without touching the scripts.
"""

from __future__ import annotations

import json
import sys


def main() -> int:
    plan = json.load(sys.stdin)
    targets = plan.get("group", {}).get("default", {}).get("targets") or list(plan.get("target", {}))
    names = []
    for target in targets:
        tags = plan["target"][target].get("tags") or []
        if not tags:
            print(f"bake-images: target {target} has no tag", file=sys.stderr)
            return 1
        names.append(tags[0])
    print("\n".join(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
