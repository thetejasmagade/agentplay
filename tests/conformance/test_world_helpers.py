# SPDX-License-Identifier: MIT
"""SPEC-017 World helpers and text-move worlds (WLD-001..010), with RUN-023."""

from __future__ import annotations

import ast
import importlib.util
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from agentplaykit.core import Agent, Environment, Limits, read_log, run_episode
from agentplaykit.testkit import check_world, illegal_probe, sample
from agentplaykit.worlds import ChoiceMoves, TextMoves, TurnBased

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"


def load(path: Path, cls: str) -> Any:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    return getattr(module, cls)


class Say(TurnBased, TextMoves):
    name, version, move_name = "say", "1", "line"
    rounds = 2

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"history": [dict(h) for h in self.history]}


class Pick(TurnBased, ChoiceMoves):
    name, version = "pick", "1"
    players = ["p", "q"]
    rounds = 3

    def legal(self, agent: str) -> List[Any]:
        return [1, 2, 3, "rock", "paper"]

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        if move == 3:
            self.finish([agent])
            return {"three": True}
        return None

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"moves": len(self.history)}


class Script(Agent):
    def __init__(self, moves: List[Any]) -> None:
        super().__init__()
        self.moves, self.i = moves, 0
        self.requests: List[Dict[str, Any]] = []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.requests.append(request)
        move = self.moves[min(self.i, len(self.moves) - 1)]
        self.i += 1
        return {"action": move}


# ---------------- helpers (WLD-001..005) ----------------


def test_WLD_001_helpers_use_only_the_public_interface() -> None:
    assert issubclass(TurnBased, Environment) and issubclass(TextMoves, Environment)
    runner = (ROOT / "src" / "agentplaykit" / "core" / "runner.py").read_text(encoding="utf-8")
    assert "agentplaykit.worlds" not in runner  # no special cases for helper worlds


def test_WLD_002_turns_rounds_history_and_finish() -> None:
    w = Say()
    w.reset(0)
    assert w.agents() == ["a", "b"] and w.to_act() == ["a"]
    for i, agent in enumerate(["a", "b", "a", "b"]):
        assert w.to_act() == [agent]
        assert w.step(agent, f"line {i}")["ok"]
    assert w.done() and w.to_act() == []
    assert w.history[0] == {"by": "a", "move": "line 0", "step": 0}
    assert w.outcome() == {"winners": [], "scores": {"a": 0.0, "b": 0.0}}
    w = Say({"rounds": 1, "players": ["x", "y", "z"]})
    w.reset(0)
    assert w.agents() == ["x", "y", "z"] and w.moves_left("x") == 1
    p = Pick()
    p.reset(0)
    r = p.step("p", 3)
    assert r["done"] and r["info"] == {"three": True} and p.outcome()["winners"] == ["p"]
    endless = Say({"rounds": None})
    endless.reset(0)
    for _ in range(50):
        endless.step(endless.to_act()[0], "more")
    assert not endless.done() and endless.moves_left("a") is None


def test_WLD_003_text_moves() -> None:
    w = Say({"max_chars": 20})
    w.reset(0)
    assert w.actions("a") == {
        "type": "string",
        "minLength": 1,
        "description": "Your line itself, as plain text.",
        "maxLength": 20,
    }
    assert w.check("a", {"line": "from a key"}) is None
    for bad, expected in [
        (42, 'your action must be your line as plain text: {"action": "<your line as plain'),
        ("   ", "the line is empty"),
        ("line", 'your action was just the word "line"'),
        ("Argument.", 'your action was just the word "Argument."'),
        ("x" * 21, "too long: 21 characters; keep your line under 20 characters"),
    ]:
        error = w.check("a", bad)
        assert error and error.startswith(expected), (bad, error)
    cut = Say({"max_chars": 20, "too_long": "cut"})
    cut.reset(0)
    assert "maxLength" not in cut.actions("a")
    result = cut.step("a", "y" * 30)
    assert result["ok"] and result["info"] == {"cut": True}
    assert cut.history[0]["move"] == "y" * 17 + "..."


@pytest.mark.parametrize(
    "sent,read_as",
    [(2, 2), ("2", 2), (" 3 ", 3), (2.0, 2), ("Rock", "rock"), (" PAPER ", "paper")],
)
def test_WLD_004_choice_normalisation(sent: Any, read_as: Any) -> None:
    w = Pick()
    w.reset(0)
    assert w.check("p", sent) is None
    result = w.step("p", sent)
    assert w.history[0]["move"] == read_as and type(w.history[0]["move"]) is type(read_as)
    if sent == read_as and type(sent) is type(read_as):
        assert "normalised" not in (result["info"] or {})
    else:
        assert result["info"]["normalised"] == {"sent": sent, "read_as": read_as}


@pytest.mark.parametrize("bad", [True, 7, "scissors", None, [1], {"x": 1}])
def test_WLD_004_choice_errors_list_the_legal_moves(bad: Any) -> None:
    w = Pick()
    w.reset(0)
    error = w.check("p", bad)
    assert error and 'legal moves: 1, 2, 3, "rock", "paper"' in error
    assert 'Reply like {"action": 1}' in error


@pytest.mark.parametrize("world", [Say, Pick])
def test_WLD_005_helper_worlds_pass_the_testkit(world: type) -> None:
    failed = [c for c in check_world(world, seeds=3) if not c.ok]
    assert failed == []


def test_WLD_005_example_worlds_pass_the_testkit() -> None:
    for path, cls in [
        (EXAMPLES / "debate" / "debate_world.py", "Debate"),
        (EXAMPLES / "negotiation" / "negotiation_world.py", "Negotiation"),
    ]:
        assert [c for c in check_world(load(path, cls), seeds=3) if not c.ok] == []


# ---------------- examples (WLD-006, WLD-007) ----------------


def code_lines(path: Path) -> int:
    source = path.read_text(encoding="utf-8")
    docs = set()
    for node in ast.walk(ast.parse(source)):
        body = getattr(node, "body", None)
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef))
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            docs.update(range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1))
    return sum(
        1
        for i, line in enumerate(source.splitlines(), 1)
        if line.strip() and not line.strip().startswith("#") and i not in docs
    )


def test_WLD_006_debate_is_short() -> None:
    assert code_lines(EXAMPLES / "debate" / "debate_world.py") <= 40


def test_WLD_007_negotiation_deal_and_no_deal(tmp_path: Path) -> None:
    negotiation = load(EXAMPLES / "negotiation" / "negotiation_world.py", "Negotiation")
    keep_books = "offer: I keep 3 books, 0 hats, 0 balls"

    def play(a: List[Any], b: List[Any], name: str) -> Any:
        log = tmp_path / f"{name}.jsonl"
        return run_episode(negotiation(), {"a": Script(a), "b": Script(b)}, seed=1, log_path=log)

    deal = play([keep_books], ["accept"], "deal")
    w = negotiation()
    w.reset(1)
    values = w.values
    assert deal.reason == "finished"
    expected = {
        "a": values["a"]["books"] * 3 / 10,
        "b": (values["b"]["hats"] * 2 + values["b"]["balls"]) / 10,
    }
    assert deal.outcome["scores"] == expected
    walk = play(["walk away"], ["accept"], "walk")
    assert walk.outcome == {"winners": [], "scores": {"a": 0.0, "b": 0.0}}
    stall = play([keep_books], ["offer: I keep 3 books, 2 hats, 1 balls"], "stall")
    assert stall.reason == "finished" and stall.outcome["scores"] == {"a": 0.0, "b": 0.0}
    early = play(["accept", keep_books], ["walk away"], "early")  # accept with nothing on the table
    assert early.reason == "finished"
    events = read_log(tmp_path / "early.jsonl").events
    assert any(e["type"] == "step_result" and not e["ok"] for e in events)
    assert all(
        sum(3 * v["books"] + 2 * v["hats"] + v["balls"] for v in [vals]) == 10
        for vals in values.values()
    )


# ---------------- illegal moves and steps (WLD-008, RUN-023) ----------------


def test_WLD_008_RUN_023_rejected_steps_need_not_count(tmp_path: Path) -> None:
    """Covers WLD-008, RUN-023."""

    def run(count: bool) -> Any:
        a = Script(["line", "first good", "line", "second good"])
        b = Script(["line", "reply one", "line", "reply two"])
        limits = Limits(max_steps=4, max_illegal=3, count_rejected_steps=count)
        log = tmp_path / f"c{count}.jsonl"
        result = run_episode(Say(), {"a": a, "b": b}, seed=1, log_path=log, limits=limits)
        return result, a

    counted, _ = run(True)
    assert counted.reason == "step_limit"  # rejected replies used up the 4 steps
    free, a = run(False)
    assert free.reason == "finished" and free.steps == 8  # 4 accepted, 4 rejected
    assert [r["limits"]["steps_left"] for r in a.requests] == [4, 4, 2, 2]
    start = read_log(tmp_path / "cFalse.jsonl").events[0]
    assert start["limits"]["count_rejected_steps"] is False
    assert "count_rejected_steps" not in read_log(tmp_path / "cTrue.jsonl").events[0]["limits"]


# ---------------- testing text-move worlds (WLD-009, WLD-010) ----------------


def test_WLD_009_testkit_samples_texts() -> None:
    rng = random.Random(1)
    ok, text = sample({"type": "string", "minLength": 1, "maxLength": 20}, rng)
    assert ok and isinstance(text, str) and 1 <= len(text) <= 20
    assert sample({"type": "string", "examples": ["only this"]}, rng) == (True, "only this")
    assert sample({"type": "string", "minLength": 500}, rng) == (False, None)


def test_WLD_010_probe_is_a_value_the_schema_rejects() -> None:
    w = Say()
    w.reset(0)
    assert illegal_probe(w, "a") == 12345

    class Declared(Say):
        def describe(self) -> Dict[str, Any]:
            return {**super().describe(), "illegal_example": {"nope": 1}}

    d = Declared()
    d.reset(0)
    assert illegal_probe(d, "a") == {"nope": 1}

    class Anything(Say):
        def check_move(self, agent: str, action: Any) -> Optional[str]:
            return None  # accepts everything, even numbers: a bug the testkit must catch

    failed = [c.id for c in check_world(Anything, seeds=2) if not c.ok]
    assert "ENV-012" in failed
