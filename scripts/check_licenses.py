# SPDX-License-Identifier: MIT
"""License scan (plan section 6): every runtime dependency must be MIT-compatible.

Walks the installed dependency tree of agentplaykit (core dependencies, plus any extras
named on the command line) and checks each package's license metadata.
"""

from __future__ import annotations

import re
import sys
from importlib import metadata
from typing import Dict, List, Set

ALLOWED = re.compile(
    r"\b(MIT|BSD|Apache|ISC|PSF|Python Software Foundation|Unlicense|0BSD|Zlib"
    r"|MPL-2\.0|Mozilla Public License 2\.0)\b",
    re.I,
)
NAME = re.compile(r"^[A-Za-z0-9._-]+")


def license_of(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression
    classifiers = [
        c.split("::")[-1].strip()
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::")
    ]
    if classifiers:
        return "; ".join(classifiers)
    return (meta.get("License") or "").strip().splitlines()[0] if meta.get("License") else "UNKNOWN"


def requirements(dist: metadata.Distribution, extras: Set[str]) -> List[str]:
    names = []
    for req in dist.requires or []:
        spec, _, marker = req.partition(";")
        marker = marker.strip()
        if "extra ==" in marker and not any(
            f'"{e}"' in marker or f"'{e}'" in marker for e in extras
        ):
            continue
        match = NAME.match(spec.strip())
        if match:
            names.append(match.group(0))
    return names


def main(argv: List[str]) -> int:
    extras = set(argv)
    seen: Dict[str, str] = {}
    queue = requirements(metadata.distribution("agentplaykit"), extras)
    while queue:
        name = queue.pop()
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue  # not installed on this Python (for example a marker excluded it)
        seen[key] = license_of(dist)
        queue += requirements(dist, set())
    bad = {k: v for k, v in seen.items() if not ALLOWED.search(v)}
    for name, lic in sorted(seen.items()):
        print(f"{'ok  ' if name not in bad else 'FAIL'} {name}: {lic}")
    if bad:
        print("incompatible or unknown licenses; review before release")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
