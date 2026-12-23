# SPDX-License-Identifier: MIT
"""`agentplaykit example`: copy a shipped example into the current folder (SPEC-007 CLI-023).

The repository's `examples/` folder ships in the package as `agentplaykit/examples`, so the
docs' commands, such as `agentplaykit play examples/treasure/scenario.yaml`, work after
`pip install` once the example is copied here.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import List, Optional, Tuple

import agentplaykit

SKIP = ("__pycache__", ".pyc", ".DS_Store")
_SIBLING = re.compile(r"\.\./([A-Za-z0-9_.-]+)/")


def source() -> Optional[Path]:
    """Where the examples are: inside the installed package, or the repository's own folder."""
    package = Path(agentplaykit.__file__).resolve().parent
    for folder in (package / "examples", package.parent.parent / "examples"):
        if folder.is_dir():
            return folder
    return None


def _skip(path: Path) -> bool:
    return any(part in SKIP or part.endswith(".pyc") for part in path.parts)


def _description(path: Path) -> str:
    """The first plain comment line of the example's main file, or its README heading."""
    if path.is_file():
        files = [path]
    else:
        files = [path / "README.md", path / "scenario.yaml", *sorted(path.glob("*.yaml"))]
    for f in files:
        if not f.is_file():
            continue
        if f.suffix == ".py":  # a module docstring's first line
            match = re.search(r'"""\s*(.+)', f.read_text(encoding="utf-8"))
            if match:
                return match.group(1).strip().rstrip(".")
        for line in f.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if f.suffix == ".md" and text.startswith("# "):
                return text[2:].strip()
            if f.suffix in (".yaml", ".py") and text.startswith("#"):
                text = text.lstrip("#").strip()
                if (
                    text
                    and "SPDX" not in text
                    and "agentplaykit " not in text
                    and not text.lower().startswith("run")
                ):
                    return text.rstrip(":")
    return ""


def listing() -> List[Tuple[str, str]]:
    """(name, one-line description) of every shipped example."""
    folder = source()
    if folder is None:
        return []
    out = []
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if _skip(item) or item.name.startswith("."):
            continue
        out.append((item.name, _description(item)))
    return out


def _needs(name: str, folder: Path) -> List[str]:
    """The example and every other example it refers to with ../OTHER/ (CLI-023)."""
    order: List[str] = []
    todo = [name]
    while todo:
        current = todo.pop(0)
        if current in order:
            continue
        order.append(current)
        path = folder / current
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        for f in files:
            if _skip(f) or f.suffix not in (".yaml", ".yml", ".py", ".json", ".ipynb"):
                continue
            for other in _SIBLING.findall(f.read_text(encoding="utf-8", errors="replace")):
                if (folder / other).exists() and other not in order:
                    todo.append(other)
    return order


def copy(names: List[str], dest: Path) -> Tuple[List[Path], List[Path], List[str]]:
    """Copy examples into `dest`; (files written, files skipped as already there, unknown names)."""
    folder = source()
    if folder is None:
        return [], [], list(names)
    known = {n for n, _ in listing()}
    unknown = [n for n in names if n not in known]
    wanted: List[str] = []
    for n in names:
        if n in known:
            wanted += [x for x in _needs(n, folder) if x not in wanted]
    written: List[Path] = []
    skipped: List[Path] = []
    for n in wanted:
        src = folder / n
        pairs = (
            [(src, dest / n)]
            if src.is_file()
            else [(f, dest / n / f.relative_to(src)) for f in sorted(src.rglob("*")) if f.is_file()]
        )
        for a, b in pairs:
            if _skip(a.relative_to(folder)):
                continue
            if b.exists():
                skipped.append(b)
                continue
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(a, b)
            written.append(b)
    return written, skipped, unknown


def hint(path: str) -> Optional[str]:
    """CLI-023: for a missing examples/NAME/... path, the command that gets that example."""
    parts = Path(path).as_posix().split("/")
    if "examples" not in parts:
        return None
    i = parts.index("examples")
    if i + 1 >= len(parts):
        return None
    name = parts[i + 1]
    if name in {n for n, _ in listing()}:
        return f"copy the example here first: agentplaykit example {name}"
    return None


__all__ = ["copy", "hint", "listing", "source"]
