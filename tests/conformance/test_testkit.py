# SPDX-License-Identifier: MIT
"""SPEC-007 CLI-009: the conformance kit for plugin authors (`agentplaykit test`)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

import pytest

from agentplaykit.cli.main import main
from agentplaykit.envs.blank import Blank
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.envs.rps import RPS
from agentplaykit.testkit import check_agent, check_file, check_world

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"

BROKEN_WORLD = """
from agentplaykit.envs.blank import Blank

class Leaky(Blank):
    name = "leaky"

    def check(self, agent, action):
        self.moves += 1  # changes state even for illegal actions
        return None if action == "pass" else "nope"
"""

FLAKY_AGENT = """
import random
from agentplaykit.core import Agent

class Flaky(Agent):
    def act(self, request):
        return {"action": random.choice(request["actions"])}  # ignores the seed
"""


def failed(checks: List[object]) -> List[str]:
    return [c.id for c in checks if not c.ok]  # type: ignore[attr-defined]


@pytest.mark.parametrize("world", [TicTacToe, Blank, RPS])
def test_CLI_009_builtin_worlds_pass(world: type) -> None:
    checks = check_world(world, seeds=3)
    assert failed(checks) == [], [str(c) for c in checks]
    ids = {c.id for c in checks}
    assert {"ENV-001", "ENV-002", "ENV-012", "ENV-014", "LOG-004"} <= ids


def test_CLI_009_example_files_pass() -> None:
    assert failed(check_file(EXAMPLES / "guess" / "guess_world.py", seeds=3)) == []
    checks = check_file(
        EXAMPLES / "guess" / "bisect_agent.py", world=str(EXAMPLES / "guess" / "guess_world.py")
    )
    assert failed(checks) == [] and {"AGT-001", "AGT-006", "AGT-007"} <= {c.id for c in checks}


def test_CLI_009_broken_world_and_flaky_agent_fail(tmp_path: Path) -> None:
    w = tmp_path / "leaky.py"
    w.write_text(BROKEN_WORLD, encoding="utf-8")
    assert "ENV-012" in failed(check_file(w, seeds=2))
    a = tmp_path / "flaky.py"
    a.write_text(FLAKY_AGENT, encoding="utf-8")
    assert "AGT-007" in failed(check_file(a, world="tic-tac-toe", seeds=3))


def test_CLI_009_agent_needing_config_is_reported(tmp_path: Path) -> None:
    from agentplaykit.agents.openai_compat import OpenAICompatAgent

    checks = check_agent(OpenAICompatAgent, TicTacToe)
    assert failed(checks) == ["AGT-001"] and "config" in checks[0].detail


def run_cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str]:
    code = main(list(args))
    return code, capsys.readouterr().out


def test_CLI_009_command_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run_cli(capsys, "test", str(EXAMPLES / "guess" / "guess_world.py"), "--seeds", "2")
    assert code == 0 and out.splitlines()[0] == "Guess (world) from guess_world.py"
    assert all(line.split()[0] in ("ok", "FAIL") for line in out.splitlines()[1:-1] if line.strip())
    assert out.splitlines()[-1].startswith("all ") and "checks passed" in out.splitlines()[-1]
    w = tmp_path / "leaky.py"
    w.write_text(BROKEN_WORLD, encoding="utf-8")
    code, out = run_cli(capsys, "test", str(w), "--seeds", "2")
    assert code == 1 and any(line.startswith("FAIL ENV-012") for line in out.splitlines())
    empty = tmp_path / "empty.py"
    empty.write_text("x = 1\n", encoding="utf-8")
    assert run_cli(capsys, "test", str(empty))[0] == 2
