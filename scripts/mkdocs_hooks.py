# SPDX-License-Identifier: MIT
"""MkDocs hook: publish specs/ as part of the docs site (plan section 2, step 6).

Specs stay the single source of truth in specs/; this copies them into docs/specs/ at build
time (that folder is git-ignored) and writes an index page listing each spec and its status.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def on_pre_build(config: Any) -> None:
    src, dst = ROOT / "specs", ROOT / "docs" / "specs"
    if dst.exists():
        shutil.rmtree(dst)
    (dst / "schemas").mkdir(parents=True)
    rows = []
    for spec in sorted(src.glob("SPEC-*.md")):
        text = spec.read_text(encoding="utf-8")
        shutil.copy(spec, dst / spec.name)
        title = text.splitlines()[0].lstrip("# ").strip()
        status = re.search(r"\*\*Status:\*\* (\w+)", text)
        count = len(re.findall(r"^- \*\*[A-Z]{3}-\d{3}\*\*", text, re.M))
        rows.append(f"| [{title}]({spec.name}) | {status.group(1) if status else '?'} | {count} |")
    for schema in sorted((src / "schemas").glob("*.json")):
        shutil.copy(schema, dst / "schemas" / schema.name)
    shutil.copy(src / "TEMPLATE.md", dst / "TEMPLATE.md")
    schemas = "\n".join(
        f"- [`{s.name}`](schemas/{s.name})" for s in sorted((src / "schemas").glob("*.json"))
    )
    (dst / "index.md").write_text(
        "# Specifications\n\n"
        "The specs are the source of truth; the code implements them (see SPEC-000). "
        "Every requirement has an ID and at least one test (`scripts/check_spec_links.py`).\n\n"
        "| Spec | Status | Requirements |\n| --- | --- | --- |\n"
        + "\n".join(rows)
        + f"\n\n## JSON Schemas\n\n{schemas}\n\n"
        + "New specs start from the [template](TEMPLATE.md).\n",
        encoding="utf-8",
    )
