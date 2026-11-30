# SPDX-License-Identifier: MIT
"""Command-line entry point. Commands arrive in M2 (SPEC-007)."""

from __future__ import annotations

import sys

from agentplaykit import __version__


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("--version", "-V"):
        print(f"agentplaykit {__version__}")
        return 0
    print("agentplaykit: no commands yet (see specs/ for the plan).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
