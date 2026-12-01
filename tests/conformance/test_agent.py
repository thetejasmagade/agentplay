# SPDX-License-Identifier: MIT
"""SPEC-002 Agent conformance (AGT-001..009, 011)."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Dict

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import Agent, run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe

from .helpers import Counter, Raising, Scripted, bad_output, events, last

REQUEST_KEYS = {
    "agent_id",
    "step",
    "observation",
    "actions",
    "rules",
    "inbox",
    "limits",
    "notes",
    "last_error",
}


def test_AGT_001_act_returns_reply_with_action() -> None:
    agent = RandomAgent()
    agent.reset(1, "x")
    w = TicTacToe()
    w.reset(0)
    reply = agent.act({"agent_id": "x", "observation": w.observe("x"), "actions": w.actions("x")})
    assert "action" in reply and reply["action"] in w.actions("x")


def test_AGT_002_request_contents(tmp_path: Path) -> None:
    a = Scripted("inc")
    run_episode(Counter({"goal": 2}), {"a": a}, seed=1, log_path=tmp_path / "r.jsonl")
    req = a.requests[0]
    assert set(req) >= REQUEST_KEYS
    assert req["agent_id"] == "a" and req["step"] == 0 and req["inbox"] == []
    assert req["observation"] == {"n": 0} and req["actions"] == ["inc"]
    assert set(req["limits"]) == {"steps_left", "seconds_left", "cost_left_usd"}
    assert a.requests[1]["step"] == 1


def test_AGT_003_reply_without_action_is_agent_error(tmp_path: Path) -> None:
    class NoAction(Agent):
        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            return {"say": []}

    log = tmp_path / "r.jsonl"
    run_episode(Counter(), {"a": NoAction()}, seed=1, log_path=log)
    assert "action" in last(log, "agent_error")["message"]


def test_AGT_004_usage_logged_and_zero_when_omitted(tmp_path: Path) -> None:
    """Covers AGT-004, LOG-011."""
    log = tmp_path / "r.jsonl"
    run_episode(Counter({"goal": 1}), {"a": Scripted("inc")}, seed=1, log_path=log)
    u = last(log, "usage")
    assert (u["input_tokens"], u["output_tokens"], u["cost_usd"]) == (0, 0, 0)

    usage = {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.002}
    run_episode(Counter({"goal": 1}), {"a": Scripted("inc", usage=usage)}, seed=1, log_path=log)
    u = last(log, "usage")
    assert (u["input_tokens"], u["output_tokens"], u["cost_usd"]) == (10, 5, 0.002)


def test_AGT_005_reported_model_and_provider_logged(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    meta = {"provider": "local", "model": "tiny-7b"}
    run_episode(Counter({"goal": 1}), {"a": Scripted("inc", meta=meta)}, seed=1, log_path=log)
    u = last(log, "usage")
    assert (u["provider"], u["model"]) == ("local", "tiny-7b")


def test_AGT_006_capabilities_declared() -> None:
    for agent in (RandomAgent(), MinimaxTicTacToe(), Scripted()):
        caps = agent.capabilities()
        assert {"tool_calls", "vision", "json_mode"} <= set(caps)
        assert all(isinstance(v, bool) for v in caps.values())


def test_AGT_007_scripted_agents_deterministic_from_seed(tmp_path: Path) -> None:
    def moves(seed: int) -> list:  # type: ignore[type-arg]
        log = tmp_path / f"{seed}.jsonl"
        run_episode(
            TicTacToe(), {"x": RandomAgent(), "o": MinimaxTicTacToe()}, seed=seed, log_path=log
        )
        return [e["action"] for e in events(log) if e["type"] == "action"]

    assert moves(3) == moves(3)
    assert len({json.dumps(moves(s)) for s in range(6)}) > 1


def test_AGT_008_agent_sees_only_plain_request(tmp_path: Path) -> None:
    a = Scripted("inc")
    run_episode(Counter({"goal": 1}), {"a": a}, seed=1, log_path=tmp_path / "r.jsonl")
    req = a.requests[0]
    assert json.loads(json.dumps(req)) == req  # plain data, no objects
    assert not any(isinstance(v, (Counter, Agent)) for v in req.values())


def test_AGT_009_agent_error_counts_as_illegal(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    result = run_episode(Counter(), {"a": Raising(bad_output)}, seed=1, log_path=log)
    assert result.reason == "forfeit"
    assert [e["type"] for e in events(log)].count("agent_error") == 3


def test_AGT_011_scripted_agent_under_30_lines() -> None:
    src = inspect.getsource(RandomAgent)
    assert len(src.strip().splitlines()) < 30
