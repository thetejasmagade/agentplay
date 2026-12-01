# SPDX-License-Identifier: MIT
"""Spec-link check (SPEC-000 PRO-011): every requirement ID in specs/ has a test.

A requirement counts as tested when a test file mentions it as `test_<ID>` (dashes written
as underscores) or as the ID itself (for example in a docstring). Requirements that cannot be
tested automatically are listed with a reason in specs/untested.yaml.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REQ = re.compile(r"^- \*\*([A-Z]{3}-\d{3})\*\*", re.M)
STATUS = re.compile(r"^- \*\*Status:\*\* (\w+)", re.M)
NEEDS_TESTS = {"Accepted", "Implemented"}  # a Draft is reviewed before its tests exist


def needs_tests(text: str) -> bool:
    match = STATUS.search(text)
    return bool(match) and match.group(1) in NEEDS_TESTS


def main() -> int:
    ids = sorted(
        {
            m
            for p in Path("specs").glob("SPEC-*.md")
            if needs_tests(p.read_text(encoding="utf-8"))
            for m in REQ.findall(p.read_text(encoding="utf-8"))
        }
    )
    tests = "\n".join(p.read_text(encoding="utf-8") for p in Path("tests").rglob("*.py"))
    exempt_file = Path("specs/untested.yaml")
    exempt = (
        yaml.safe_load(exempt_file.read_text(encoding="utf-8")) or {}
        if exempt_file.exists()
        else {}
    )
    unknown = sorted(set(exempt) - set(ids))
    missing = [
        i for i in ids if i not in exempt and i not in tests and i.replace("-", "_") not in tests
    ]
    for i in missing:
        print(
            f"no test mentions {i} (add test_{i.replace('-', '_')}_..., "
            "or list it in specs/untested.yaml)"
        )
    for i in unknown:
        print(f"specs/untested.yaml lists {i}, which is not a requirement")
    covered = len(ids) - len(missing) - len(exempt)
    print(
        f"{len(ids)} requirements: {covered} tested, {len(exempt)} exempt, {len(missing)} missing"
    )
    return 1 if missing or unknown else 0


if __name__ == "__main__":
    sys.exit(main())
