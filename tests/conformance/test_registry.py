# SPDX-License-Identifier: MIT
"""SPEC-006 Registry conformance (REG-001..011)."""

from __future__ import annotations

import sys
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.core import Agent, Environment
from agentplaykit.registry import Registry, RegistryError

PLUGIN_MOD = "tests.conformance.plugin_pkg"


def eps(group_map: Dict[str, List[EntryPoint]]) -> Any:
    return lambda group: group_map.get(group, [])


def fake(name: str, value: str, group: str = "agentplaykit.envs") -> EntryPoint:
    return EntryPoint(name=name, value=value, group=group)


def test_REG_001_register_decorator_and_name_rules() -> None:
    reg = Registry(entry_points=eps({}))

    @reg.register("env", "my-world")
    class MyWorld:
        """A test world."""

    entry = reg.find("env", "my-world")
    assert entry is not None and entry.level == "local" and entry.description == "A test world."
    assert reg.load(entry) is MyWorld
    with pytest.raises(RegistryError, match="invalid name"):
        reg.register("env", "Bad Name")(MyWorld)
    with pytest.raises(RegistryError, match="unknown kind"):
        reg.register("planet", "x")(MyWorld)


def test_REG_002_entry_points_discovered() -> None:
    reg = Registry(
        entry_points=eps(
            {"agentplaykit.agents": [fake("plug/bot", f"{PLUGIN_MOD}:Bot", "agentplaykit.agents")]}
        )
    )
    entry = reg.find("agent", "plug/bot")
    assert entry is not None and entry.level == "global"


def test_REG_003_lookup_order_local_global_builtin() -> None:
    reg = Registry(
        entry_points=eps({"agentplaykit.envs": [fake("tic-tac-toe", f"{PLUGIN_MOD}:World")]})
    )
    assert reg.find("env", "tic-tac-toe").level == "global"  # type: ignore[union-attr]
    reg.register("env", "tic-tac-toe")(type("LocalOX", (), {}))
    entry = reg.find("env", "tic-tac-toe")
    assert entry is not None and entry.level == "local"
    assert [s.level for s in entry.shadows] == ["global", "builtin"]


def test_REG_004_duplicate_at_same_level_is_an_error() -> None:
    reg = Registry(entry_points=eps({}))
    reg.register("env", "dup")(type("A", (), {"__module__": "pkg_a"}))
    with pytest.raises(RegistryError, match=r"dup.*pkg_a.*pkg_b"):
        reg.register("env", "dup")(type("B", (), {"__module__": "pkg_b"}))
    two = eps({"agentplaykit.envs": [fake("same", "m1:A"), fake("same", "m2:B")]})
    with pytest.raises(RegistryError, match=r"same.*m1:A.*m2:B"):
        Registry(entry_points=two).find("env", "same")


def test_REG_005_listing_is_lazy() -> None:
    sys.modules.pop(PLUGIN_MOD, None)
    reg = Registry(entry_points=eps({"agentplaykit.envs": [fake("plug", f"{PLUGIN_MOD}:World")]}))
    names = [e.name for e in reg.list("env")]
    assert "plug" in names and PLUGIN_MOD not in sys.modules
    cls = reg.load(reg.find("env", "plug"))  # type: ignore[arg-type]
    assert PLUGIN_MOD in sys.modules and issubclass(cls, Environment)


def test_REG_006_trust_notice_once_for_third_party(capsys: pytest.CaptureFixture[str]) -> None:
    reg = Registry(entry_points=eps({"agentplaykit.envs": [fake("plug", f"{PLUGIN_MOD}:World")]}))
    reg.load(reg.find("env", "plug"))  # type: ignore[arg-type]
    reg.load(reg.find("env", "plug"))  # type: ignore[arg-type]
    err = capsys.readouterr().err
    assert err.count("third-party plugin") == 1 and '"plug"' in err
    reg.load(reg.find("env", "tic-tac-toe"))  # type: ignore[arg-type]
    assert "third-party" not in capsys.readouterr().err


def test_REG_007_list_sorted_with_source_and_description() -> None:
    reg = Registry(entry_points=eps({}))
    entries = reg.list("env")
    assert [e.name for e in entries] == sorted(e.name for e in entries)
    assert all(e.level == "builtin" and e.description for e in entries)


def test_REG_008_builtins() -> None:
    reg = Registry(entry_points=eps({}))
    assert {"tic-tac-toe", "blank"} <= {e.name for e in reg.list("env")}
    assert {"scripted/random", "scripted/minimax"} <= {e.name for e in reg.list("agent")}
    for kind, name, base in [
        ("env", "tic-tac-toe", Environment),
        ("env", "blank", Environment),
        ("agent", "scripted/random", Agent),
        ("agent", "scripted/minimax", Agent),
    ]:
        assert issubclass(reg.load(reg.find(kind, name)), base)  # type: ignore[arg-type]


def test_REG_010_project_file(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "worlds").mkdir()
    (tmp_path / "worlds" / "maze.py").write_text(
        "from agentplaykit.envs.blank import Blank\nclass Maze(Blank):\n    name = 'maze'\n"
    )
    (tmp_path / "agentplaykit.yaml").write_text('envs:\n  maze: "worlds/maze.py:Maze"\n')
    sub = tmp_path / "scenarios"
    sub.mkdir()
    reg = Registry(entry_points=eps({}))
    project = reg.project_entries(sub)
    entry = reg.find("env", "maze", project=project)
    assert entry is not None and entry.level == "local"
    assert reg.load(entry).name == "maze"


def test_REG_011_bare_py_reference(tmp_path: Path) -> None:
    one = tmp_path / "one.py"
    one.write_text(
        "from agentplaykit.core import Agent\n"
        "class Helper:\n    pass\n"
        "class Mine(Agent):\n    def act(self, request):\n        return {'action': 0}\n"
    )
    reg = Registry(entry_points=eps({}))
    assert reg.load(reg.file_entry("agent", str(one))).__name__ == "Mine"
    two = tmp_path / "two.py"
    two.write_text(one.read_text() + "class Other(Mine):\n    pass\n")
    with pytest.raises(RegistryError, match=r"2 Agent classes.*Mine.*Other.*two\.py:Mine"):
        reg.load(reg.file_entry("agent", str(two)))
