# SPDX-License-Identifier: MIT
"""PRO-001..003: spec files follow the template."""

import re
from pathlib import Path

SPECS = sorted(Path("specs").glob("SPEC-[0-9][0-9][0-9]-*.md"))
STATUS = re.compile(r"^- \*\*Status:\*\* (Draft|Accepted|Implemented|Deprecated)", re.M)
REQ_ID = re.compile(r"\*\*([A-Z]{3}-\d{3})\*\*")


def test_PRO_001_specs_exist() -> None:
    numbers = sorted(p.name[:8] for p in SPECS)
    assert numbers[:12] == [f"SPEC-{i:03d}" for i in range(12)]
    assert numbers == [f"SPEC-{i:03d}" for i in range(len(numbers))], "spec numbers must not skip"


def test_PRO_002_status_present() -> None:
    for p in SPECS:
        assert STATUS.search(p.read_text(encoding="utf-8")), f"{p}: missing valid Status line"


def test_PRO_003_requirement_ids_unique_and_use_keywords() -> None:
    seen: set[str] = set()
    for p in SPECS:
        for line in p.read_text(encoding="utf-8").splitlines():
            m = REQ_ID.match(line[2:]) if line.startswith("- **") else None
            if m:
                assert m.group(1) not in seen, f"duplicate requirement ID {m.group(1)}"
                seen.add(m.group(1))
                assert re.search(r"MUST|SHOULD|MAY", line), f"{m.group(1)}: no RFC 2119 keyword"
