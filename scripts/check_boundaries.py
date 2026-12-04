# SPDX-License-Identifier: MIT
"""Enforce package boundaries (plan section 3).

* core must not import agents, envs or evals.
* Provider SDKs may only be imported inside their own adapter module.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

SRC = Path("src/agentplaykit")
CORE_FORBIDDEN = {"agents", "envs", "evals"}
SDK_OWNERS = {
    "anthropic": "agents/anthropic_agent.py",
    "mcp": "agents/mcp_agent.py",
    "pyspiel": "envs/openspiel.py",
}  # vendor SDK -> the only module allowed to import it


def imported_modules(tree: ast.AST) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append(node.module)
    return out


def main() -> int:
    errors: list[str] = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC)
        for mod in imported_modules(ast.parse(path.read_text(encoding="utf-8"))):
            parts = mod.split(".")
            is_core_import = (
                rel.parts[0] == "core" and parts[0] == "agentplaykit" and len(parts) > 1
            )
            if is_core_import and parts[1] in CORE_FORBIDDEN:
                errors.append(f"{path}: core must not import agentplaykit.{parts[1]}")
            owner = SDK_OWNERS.get(parts[0])
            if owner and rel.as_posix() != owner:
                errors.append(f"{path}: SDK '{parts[0]}' may only be imported in {owner}")
    print("\n".join(errors))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
