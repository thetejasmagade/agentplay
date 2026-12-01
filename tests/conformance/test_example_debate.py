# SPDX-License-Identifier: MIT
"""The debate example (examples/debate): its scenarios validate, and the world copes with the
mistakes small models make, against a fake model server."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.core import read_log, run_episode
from agentplaykit.registry import Registry
from agentplaykit.scenario import check_scenario

from .fakes import FakeServer

DEBATE = Path(__file__).resolve().parents[2] / "examples" / "debate"
CONFIG: Dict[str, Any] = {
    "topic": "Which AI model is better?",
    "sides": {"qwen": "Argue for qwen.", "llama": "Argue for llama."},
    "rounds": 2,
    "max_chars": 60,
}


def world_class() -> Any:
    spec = importlib.util.spec_from_file_location("debate_world", DEBATE / "debate_world.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["debate_world"] = module
    spec.loader.exec_module(module)
    return module.Debate


@pytest.mark.parametrize(
    "name", ["scenario.yaml", "scenario-colab.yaml", "scenario-transformers.yaml"]
)
def test_debate_scenarios_validate(name: str) -> None:
    assert check_scenario(DEBATE / name, registry=Registry(entry_points=lambda g: [])) == []


def play(replies: Dict[str, List[Any]], **config: Any) -> List[Dict[str, Any]]:
    """Play a debate where each agent answers with its list of actions, in order."""
    turn = {"qwen": 0, "llama": 0}
    seen: List[Dict[str, Any]] = []

    def handler(req: Dict[str, Any]) -> Any:
        user = json.loads(req["json"]["messages"][1]["content"])
        seen.append(user)
        me = user["you"]
        action = replies[me][min(turn[me], len(replies[me]) - 1)]
        turn[me] += 1
        content = json.dumps({"action": action, "say": [{"to": "*", "text": "hello"}]})
        return 200, {}, {"model": "m", "choices": [{"message": {"content": content}}]}

    with FakeServer(handler=handler) as srv:
        agents = {
            k: ChatApiAgent({"base_url": f"{srv.url}/v1", "model": "m", "local": True})
            for k in ("qwen", "llama")
        }
        world = world_class()({**CONFIG, **config})
        with tempfile.TemporaryDirectory() as tmp:
            run_episode(world, agents, seed=1, log_path=Path(tmp) / "d.jsonl")
            events = read_log(Path(tmp) / "d.jsonl").events
    return [*events, {"type": "_seen", "seen": seen}]


def test_debate_both_sides_argue_and_see_the_debate_so_far() -> None:
    events = play({"qwen": ["Qwen is faster."], "llama": ["Llama is kinder."]})
    actions = [e["action"] for e in events if e["type"] == "action"]
    assert actions == ["Qwen is faster.", "Llama is kinder."] * 2
    assert events[-2]["reason"] == "finished"
    assert events[-2]["outcome"]["winners"] == []  # a debate is decided by a judge
    seen = events[-1]["seen"]
    assert seen[1]["observation"]["debate_so_far"] == [
        {"by": "qwen", "argument": "Qwen is faster."}
    ]


def test_debate_word_only_reply_gets_a_hint_and_recovers() -> None:
    # What qwen2.5:3b really did: the word "argument" as the move, the text only in "say".
    events = play({"qwen": ["argument", "Qwen is faster."], "llama": ["Llama is kinder."]})
    rejected = [e for e in events if e["type"] == "step_result" and not e["ok"]]
    assert len(rejected) == 1 and 'just the word "argument"' in rejected[0]["error"]
    assert events[-2]["reason"] == "finished"


def test_debate_too_long_rejects_by_default_and_cut_shortens() -> None:
    long = "x" * 100
    events = play({"qwen": [long], "llama": ["ok"]})
    assert events[-2]["reason"] == "forfeit"  # 3 illegal moves in a row
    events = play({"qwen": [long], "llama": ["ok"]}, too_long="cut")
    assert events[-2]["reason"] == "finished"
    first = next(e for e in events if e["type"] == "step_result" and e["agent"] == "qwen")
    assert first["ok"] is True and first["info"] == {"cut": True}
    seen = events[-1]["seen"]
    assert seen[1]["observation"]["debate_so_far"][0]["argument"] == "x" * 57 + "..."
