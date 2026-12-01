# SPDX-License-Identifier: MIT
"""SPEC-005 Scenario conformance (SCN-001..014)."""

from __future__ import annotations

import textwrap
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import List

import pytest

from agentplaykit.core import read_log
from agentplaykit.registry import Registry
from agentplaykit.scenario import (
    ScenarioError,
    check_scenario,
    load_scenario,
    prepare,
    run_scenario,
)

OK = """\
agentplay: 1
name: tic-tac-toe-test
seed: 7
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
"""


def write(dir_: Path, text: str, name: str = "s.yaml") -> Path:
    path = dir_ / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def problems(path: Path, reg: Registry | None = None) -> List[str]:
    return [str(p) for p in check_scenario(path, registry=reg)]


@pytest.fixture
def reg() -> Registry:
    return Registry(entry_points=lambda group: [])


def test_SCN_001_version_and_schema(tmp_path: Path, reg: Registry) -> None:
    s = load_scenario(write(tmp_path, OK), registry=reg)
    assert (s.name, s.seed, s.world.use) == ("tic-tac-toe-test", 7, "tic-tac-toe")
    bad = write(tmp_path, OK.replace("agentplay: 1", "agentplay: 2"))
    assert problems(bad, reg) == [
        f'error: unsupported scenario version 2 ({bad}:agentplay) -> set "agentplay: 1" [config.invalid]'
    ]


def test_SCN_002_required_fields_and_defaults(tmp_path: Path, reg: Registry) -> None:
    s = load_scenario(write(tmp_path, OK.replace("seed: 7\n", "")), registry=reg)
    assert s.seed == 0 and s.limits == {} and s.log_path is None
    bad = write(tmp_path, "agentplay: 1\nname: x\nagents: [{id: a, use: scripted/random}]\n")
    assert problems(bad, reg) == [
        f'error: missing field "world" ({bad}) -> add "world: {{use: <world name>}}" [config.invalid]'
    ]


def test_SCN_003_004_config_passed_and_ids_unique(tmp_path: Path, reg: Registry) -> None:
    """Covers SCN-003, SCN-004."""
    text = OK.replace("world: {use: tic-tac-toe}", "world: {use: blank, config: {turns: 2}}")
    text = text.replace(
        "{id: o, use: scripted/random}", "{id: o, use: scripted/random, config: {k: 1}}"
    )
    s = load_scenario(write(tmp_path, text), registry=reg)
    assert s.world.config == {"turns": 2} and s.agents[1].config == {"k": 1}
    dup = write(tmp_path, OK.replace("id: o", "id: x"))
    assert problems(dup, reg) == [
        f'error: duplicate agent id "x" ({dup}:agents[1].id) -> give each agent a unique id [config.invalid]'
    ]


def test_SCN_005_limits(tmp_path: Path, reg: Registry) -> None:
    s = load_scenario(
        write(tmp_path, OK + "limits: {max_steps: 4, max_cost_usd: null}\n"), registry=reg
    )
    p = prepare(s, registry=reg)
    assert (p.limits.max_steps, p.limits.max_cost_usd, p.limits.max_seconds) == (4, None, 600.0)


def test_SCN_006_default_log_path(tmp_path: Path, reg: Registry) -> None:
    s = load_scenario(write(tmp_path, OK), registry=reg)
    assert prepare(s, registry=reg).log_path == Path("runs/tic-tac-toe-test-7.jsonl")
    s = load_scenario(write(tmp_path, OK + "log: {path: out/a.jsonl}\n"), registry=reg)
    assert prepare(s, registry=reg).log_path == Path("out/a.jsonl")


def test_SCN_007_unknown_field_with_suggestion(tmp_path: Path, reg: Registry) -> None:
    bad = write(tmp_path, OK + "limts: {max_steps: 3}\n")
    assert problems(bad, reg) == [
        f'error: unknown field "limts" ({bad}:limts) -> did you mean "limits"? [config.invalid]'
    ]


def test_SCN_008_secrets_rejected(tmp_path: Path, reg: Registry) -> None:
    bad = write(
        tmp_path,
        OK.replace(
            "{id: x, use: scripted/minimax}",
            "{id: x, use: scripted/minimax, config: {api_key: sk-123}}",
        ),
    )
    out = problems(bad, reg)
    assert out == [
        f"error: secret in scenario ({bad}:agents[0].config.api_key) -> remove it and set "
        "api_key_env to the name of an environment variable that holds it [config.invalid]"
    ]
    assert "sk-123" not in out[0]


def test_SCN_009_split_layout(tmp_path: Path, reg: Registry) -> None:
    write(tmp_path, "use: tic-tac-toe\n", "parts/world.yaml")
    write(tmp_path, "id: x\nuse: scripted/minimax\n", "parts/x.yaml")
    main = write(
        tmp_path,
        "agentplay: 1\nname: split\nworld: {file: parts/world.yaml}\n"
        "agents:\n  - {file: parts/x.yaml}\n  - {id: o, use: scripted/random}\n",
    )
    s = load_scenario(main, registry=reg)
    assert s.world.use == "tic-tac-toe" and [a.id for a in s.agents] == ["x", "o"]
    missing = write(
        tmp_path,
        "agentplay: 1\nname: m\nworld: {file: nope.yaml}\nagents: [{id: a, use: scripted/random}]\n",
        "m.yaml",
    )
    assert problems(missing, reg) == [
        f'error: file not found "nope.yaml" ({missing}:world.file) -> paths are relative to the scenario file [config.invalid]'
    ]


def test_SCN_010_resolution_order(tmp_path: Path) -> None:
    ep = EntryPoint(
        name="tic-tac-toe", value="tests.conformance.plugin_pkg:World", group="agentplaykit.envs"
    )
    reg = Registry(entry_points=lambda g: [ep] if g == "agentplaykit.envs" else [])
    s = load_scenario(write(tmp_path, OK), registry=reg)
    assert s.world.entry.level == "global"  # type: ignore[union-attr]
    (tmp_path / "agentplaykit.yaml").write_text('envs:\n  tic-tac-toe: "my_tic_tac_toe.py:Mine"\n')
    (tmp_path / ".git").mkdir()
    s = load_scenario(write(tmp_path, OK), registry=reg)
    assert s.world.entry.level == "local"  # type: ignore[union-attr]
    (tmp_path / "tic-tac-toe").write_text("")  # a file named exactly like the reference wins
    s = load_scenario(write(tmp_path, OK), registry=reg)
    assert s.world.entry.level == "file"  # type: ignore[union-attr]


def test_SCN_011_unknown_reference(tmp_path: Path, reg: Registry) -> None:
    bad = write(tmp_path, OK.replace("use: tic-tac-toe", "use: tic-tac-tow"))
    assert problems(bad, reg) == [
        f'error: unknown world "tic-tac-tow": not a file, or a local, installed or built-in name '
        f'({bad}:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list` [config.invalid]'
    ]
    bad = write(tmp_path, OK.replace("scripted/random", "scripted/randum"))
    assert problems(bad, reg) == [
        f'error: unknown agent "scripted/randum": not a file, or a local, installed or built-in '
        f'name ({bad}:agents[1].use) -> did you mean "scripted/random"? [config.invalid]'
    ]
    bad = write(tmp_path, OK.replace("use: tic-tac-toe", "use: worlds/maze.py"))
    assert problems(bad, reg) == [
        f'error: file not found "worlds/maze.py" ({bad}:world.use) -> paths are relative to the scenario file [config.invalid]'
    ]


def test_SCN_012_swap_agent_by_one_line(tmp_path: Path, reg: Registry) -> None:
    a = run_scenario(
        load_scenario(
            write(tmp_path, OK + "log: {path: " + str(tmp_path / "a.jsonl") + "}\n"), registry=reg
        ),
        registry=reg,
    )
    swapped = OK.replace("{id: x, use: scripted/minimax}", "{id: x, use: scripted/random}")
    b = run_scenario(
        load_scenario(
            write(tmp_path, swapped + "log: {path: " + str(tmp_path / "b.jsonl") + "}\n"),
            registry=reg,
        ),
        registry=reg,
    )
    assert a.reason == b.reason == "finished"
    kinds = [e["agents"] for e in (read_log(a.log_path).events[0], read_log(b.log_path).events[0])]
    for agents in kinds:  # LOG-023: `use` records which agent was chosen
        for agent in agents:
            agent.pop("use")
    assert kinds[0] == kinds[1]  # same kinds; only behavior differs


def test_SCN_013_check_never_imports_plugin_code(tmp_path: Path, reg: Registry) -> None:
    flag = tmp_path / "imported"
    (tmp_path / "evil.py").write_text(f"open({str(flag)!r}, 'w').write('x')\n")
    path = write(tmp_path, OK.replace("use: tic-tac-toe", "use: evil.py"))
    assert problems(path, reg) == []
    assert not flag.exists()


def test_SCN_014_sha256_recorded(tmp_path: Path, reg: Registry) -> None:
    path = write(tmp_path, OK + f"log: {{path: {tmp_path / 'r.jsonl'}}}\n")
    s1 = load_scenario(path, registry=reg)
    assert len(s1.sha256) == 64 and load_scenario(path, registry=reg).sha256 == s1.sha256
    r = run_scenario(s1, registry=reg)
    assert read_log(r.log_path).events[0]["scenario_sha256"] == s1.sha256
    s2 = load_scenario(write(tmp_path, OK.replace("seed: 7", "seed: 8")), registry=reg)
    assert s2.sha256 != s1.sha256


def test_SCN_all_problems_reported_at_once(tmp_path: Path, reg: Registry) -> None:
    bad = write(
        tmp_path,
        OK.replace("use: tic-tac-toe", "use: tic-tac-tow").replace("id: o", "id: x") + "colr: 1\n",
    )
    assert len(problems(bad, reg)) == 3
    with pytest.raises(ScenarioError) as exc:
        load_scenario(bad, registry=reg)
    assert len(exc.value.problems) == 3
