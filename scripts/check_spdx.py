# SPDX-License-Identifier: MIT
"""Fail if any Python source file lacks the SPDX license header."""

from __future__ import annotations

import sys
from pathlib import Path

HEADER = "# SPDX-License-Identifier: MIT"
ROOTS = ("src", "tests", "scripts", "examples")


def main() -> int:
    missing = [
        p
        for root in ROOTS
        for p in Path(root).rglob("*.py")
        if HEADER not in p.read_text(encoding="utf-8").splitlines()[:3]
    ]
    for p in missing:
        print(f"missing SPDX header: {p}  (add '{HEADER}' as the first line)")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
