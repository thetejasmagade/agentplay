# SPDX-License-Identifier: MIT
"""`agentplaykit new world|agent|wrapper <name>`: working starters (SPEC-018 SCF-001..006).

Every starter is a folder with a code file, a scenario that runs it with no key, and a pytest
test. Templates use __NAME__ (the name as given), __IDENT__ (a Python-friendly name) and
__CLASS__ (the class name).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
KINDS = ("world", "agent", "wrapper")
SPDX = "# SPDX-License-Identifier: MIT\n"


class ScaffoldError(ValueError):
    """A problem with the request, with the fix to show."""

    def __init__(self, what: str, fix: str) -> None:
        super().__init__(f"{what} -> {fix}")
        self.what, self.fix = what, fix


WORLD = '''"""__CLASS__: a starter world made by `agentplaykit new world __NAME__`.

Each player picks a number from 1 to 5 on its turn; after 3 rounds the highest total wins.
Change it into your own world: what each agent sees (observe), which moves are legal (legal),
and what a move does (play). Guide: https://agentplay.itejas.dev/guides/world-helpers/
"""

from typing import Any, Dict, List, Optional

from agentplaykit.worlds import ChoiceMoves, TurnBased


class __CLASS__(TurnBased, ChoiceMoves):
    name = "__NAME__"
    version = "1"
    players = ["a", "b"]  # the agents' ids; a scenario lists one agent per id
    rounds = 3  # moves per player; config `rounds` overrides it
    rules = "Pick a number from 1 to 5 on each turn. After 3 rounds, the highest total wins."

    def setup(self, seed: int) -> None:
        # Per-game state. self.rng is seeded from the run's seed, so games repeat exactly.
        self.totals = {a: 0 for a in self.agents()}

    def legal(self, agent: str) -> List[Any]:
        # The moves this agent may make now. "3" and 3.0 are accepted as 3.
        return [1, 2, 3, 4, 5]

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        # What a legal move does. Return a dict to add details to the log; call
        # self.finish([winners]) to end the game early.
        self.totals[agent] += move
        return None

    def observe(self, agent: str) -> Dict[str, Any]:
        # What this agent sees on its turn: plain data (numbers, text, lists, dicts).
        return {
            "your_total": self.totals[agent],
            "totals": dict(self.totals),
            "your_moves_left": self.moves_left(agent),
        }

    def outcome(self) -> Dict[str, Any]:
        best = max(self.totals.values())
        winners = [a for a, total in self.totals.items() if total == best]
        if len(winners) == len(self.agents()):
            winners = []  # everyone tied: a draw
        return {"winners": winners, "scores": {a: t / 15 for a, t in self.totals.items()}}
'''

WORLD_SCENARIO = """# Made by `agentplaykit new world __NAME__`.
# Run it:          agentplaykit play scenario.yaml
# Many games:      agentplaykit play scenario.yaml --runs 20
agentplay: 1
name: __NAME__
seed: 1
world: {use: __IDENT___world.py:__CLASS__}
agents:
  - {id: a, use: scripted/random}
  - {id: b, use: scripted/random}
  # Try a model instead, for example:
  # - {id: b, use: ollama, config: {model: "qwen2.5:3b"}, wrap: [format_hints]}
log: {path: runs/__NAME__.jsonl}
"""

WORLD_TEST = '''"""Tests for __IDENT___world.py. Run them with: pytest"""

from pathlib import Path

from __IDENT___world import __CLASS__

from agentplaykit.testkit import check_world, run_with_sloppy_models


def test_the_world_follows_the_rules():
    failed = [str(c) for c in check_world(__CLASS__, seeds=3) if not c.ok]
    assert failed == []


def test_small_model_mistakes_do_not_break_it():
    for result in run_with_sloppy_models(__CLASS__, seeds=3):
        assert result.failed == 0, result
        assert result.forfeits == 0, result
        assert result.unhelpful == [], result  # every error says what a valid move is


def test_the_scenario_is_valid():
    from agentplaykit.scenario import check_scenario

    assert check_scenario(Path(__file__).parent / "scenario.yaml") == []
'''

AGENT = '''"""__CLASS__: a starter agent made by `agentplaykit new agent __NAME__`.

It takes the centre in tic-tac-toe when it can, and otherwise plays a random legal move. Change
`act` into your own strategy, or call a model there. Guide:
https://agentplay.itejas.dev/tutorials/write-an-agent/
"""

import random
from typing import Any, Dict

from agentplaykit.core import Agent


class __CLASS__(Agent):
    kind = "__NAME__"

    def reset(self, seed: int, agent_id: str) -> None:
        # Called before every game. Use the seed for randomness, so games repeat exactly.
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        # `request` has: observation, actions (the legal moves, or a JSON Schema), rules,
        # inbox (messages to you), notes, limits and last_error.
        actions = request["actions"]
        if not isinstance(actions, list) or not actions:
            return {"action": "pass"}
        move = 4 if 4 in actions else self.rng.choice(actions)
        return {
            "action": move,
            "reasoning": "the centre is the strongest square",
            "say": [{"to": "*", "text": "Your move."}],
        }
'''

AGENT_SCENARIO = """# Made by `agentplaykit new agent __NAME__`.
# Run it:          agentplaykit play scenario.yaml --live
agentplay: 1
name: __NAME__
seed: 1
world: {use: tic-tac-toe}
agents:
  - {id: x, use: __IDENT___agent.py:__CLASS__}
  - {id: o, use: scripted/random}
log: {path: runs/__NAME__.jsonl}
"""

AGENT_TEST = '''"""Tests for __IDENT___agent.py. Run them with: pytest"""

from pathlib import Path

from __IDENT___agent import __CLASS__

from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.testkit import check_agent


def test_the_agent_follows_the_rules():
    failed = [str(c) for c in check_agent(__CLASS__, TicTacToe, seeds=3) if not c.ok]
    assert failed == []


def test_it_finishes_a_game(tmp_path: Path):
    result = run_episode(
        TicTacToe(), {"x": __CLASS__(), "o": RandomAgent()}, seed=1, log_path=tmp_path / "r.jsonl"
    )
    assert result.reason == "finished"
'''

WRAPPER = '''"""__CLASS__: a starter wrapper made by `agentplaykit new wrapper __NAME__`.

A wrapper adds behaviour to any agent. This one adds a line of text to every turn. Change
`before` (what the agent sees) and `after` (what it sends back). Guide:
https://agentplay.itejas.dev/guides/wrappers/
"""

from typing import Any, Dict

from agentplaykit.core import Wrapper


class __CLASS__(Wrapper):
    name = "__NAME__"

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        # May change observation, rules, notes, inbox and last_error.
        text = self.config.get("text", "Think about your opponent's next move before you play.")
        request["notes"] = [*request["notes"], text]
        return request

    def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
        # May change action, say and reasoning; keep reply["usage"].
        return reply
'''

WRAPPER_SCENARIO = """# Made by `agentplaykit new wrapper __NAME__`.
# Run it:          agentplaykit play scenario.yaml --live
agentplay: 1
name: __NAME__
seed: 1
world: {use: tic-tac-toe}
agents:
  - id: x
    use: scripted/random
    wrap: [{"__IDENT___wrapper.py:__CLASS__": {text: "Take the centre if you can."}}]
  - {id: o, use: scripted/minimax}
log: {path: runs/__NAME__.jsonl}
"""

WRAPPER_TEST = '''"""Tests for __IDENT___wrapper.py. Run them with: pytest"""

import dataclasses
from pathlib import Path

from agentplaykit.core import read_log
from agentplaykit.scenario import load_scenario, run_scenario

HERE = Path(__file__).parent


def test_the_agent_sees_the_wrapper_text(tmp_path: Path):
    scenario = load_scenario(HERE / "scenario.yaml")
    scenario = dataclasses.replace(scenario, log_path=str(tmp_path / "run.jsonl"))
    result = run_scenario(scenario)
    seen = [
        e["seen"]
        for e in read_log(result.log_path).events
        if e["type"] == "observation" and e["agent"] == "x"
    ]
    assert seen and all("Take the centre if you can." in s["notes"] for s in seen)
'''

FILES: Dict[str, Dict[str, str]] = {
    "world": {
        "__IDENT___world.py": WORLD,
        "scenario.yaml": WORLD_SCENARIO,
        "test___IDENT__.py": WORLD_TEST,
    },
    "agent": {
        "__IDENT___agent.py": AGENT,
        "scenario.yaml": AGENT_SCENARIO,
        "test___IDENT__.py": AGENT_TEST,
    },
    "wrapper": {
        "__IDENT___wrapper.py": WRAPPER,
        "scenario.yaml": WRAPPER_SCENARIO,
        "test___IDENT__.py": WRAPPER_TEST,
    },
}


def in_this_repository(folder: Path) -> bool:
    """True inside the AgentPlay repository itself, where Python files need the SPDX line."""
    for parent in [folder, *folder.parents]:
        if (parent / "scripts" / "check_spdx.py").is_file() and (
            parent / "src" / "agentplaykit"
        ).is_dir():
            return True
    return False


def names(name: str) -> Dict[str, str]:
    if not NAME_RE.match(name):
        raise ScaffoldError(
            f'"{name}" is not a valid name',
            "use lowercase letters, digits, - and _, starting with a letter, such as auction",
        )
    ident = name.replace("-", "_")
    cls = "".join(part.capitalize() for part in re.split(r"[-_]", name) if part)
    return {"__NAME__": name, "__IDENT__": ident, "__CLASS__": cls}


def new(kind: str, name: str, folder: Optional[Path] = None) -> List[Path]:
    """Write a starter and return the files written (SCF-001..005)."""
    if kind not in KINDS:
        raise ScaffoldError(f'unknown starter "{kind}"', f"use one of {', '.join(KINDS)}")
    values = names(name)
    target = Path(folder) if folder is not None else Path(name)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ScaffoldError(
            f"{target} already exists and is not empty", "choose another name or --dir"
        )
    plan = []
    for template_name, template in FILES[kind].items():
        filename = template_name
        text = template
        for key, value in values.items():
            filename = filename.replace(key, value)
            text = text.replace(key, value)
        plan.append((target / filename, text))
    spdx = in_this_repository(target.resolve())
    target.mkdir(parents=True, exist_ok=True)
    for path, text in plan:
        if path.suffix == ".py" and spdx:
            text = SPDX + text
        path.write_text(text, encoding="utf-8")
    return [path for path, _ in plan]


__all__ = ["KINDS", "ScaffoldError", "new"]
