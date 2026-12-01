# SPDX-License-Identifier: MIT
"""SPEC-004 Runner conformance (RUN-001..012, 016)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import Agent, Limits, derive_seed, run_episode
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe

from .helpers import Counter, Duel, Raising, Scripted, bad_output, events, last, provider_down


def test_RUN_001_lifecycle(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a = Scripted()
    result = run_episode(Counter({"goal": 3}), {"a": a}, seed=9, log_path=log)
    assert result.reason == "finished" and result.steps == 3
    assert a.reset_calls == [(derive_seed(9, "a"), "a")]
    assert result.log_path == log


def test_RUN_002_turn_order_alternates(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    run_episode(Duel({"goal": 4}), {"a": Scripted(), "b": Scripted()}, seed=1, log_path=log)
    actors = [e["agent"] for e in events(log) if e["type"] == "action"]
    assert actors == ["a", "b", "a", "b"]


def test_RUN_002_agents_must_match_world(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing agents: b"):
        run_episode(Duel(), {"a": Scripted()}, seed=1, log_path=tmp_path / "r.jsonl")


def test_RUN_003_simultaneous_round_collects_then_applies(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a, b = Scripted("rock"), Scripted("paper")
    r = run_episode(RPS({"rounds": 2}), {"a": a, "b": b}, seed=1, log_path=log)
    assert r.reason == "finished" and r.outcome == {
        "winners": ["b"],
        "scores": {"a": 0.0, "b": 2.0},
    }
    t = [e["type"] for e in events(log)][1:9]
    assert t == [
        "turn_start",
        "observation",
        "observation",
        "action",
        "usage",
        "step_result",
        "action",
        "usage",
    ]
    assert events(log)[1]["to_act"] == ["a", "b"]
    # b decided without seeing a's choice
    assert "rock" not in json.dumps(b.requests[0]["observation"])


def test_RUN_018_round_step_numbers(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a, b = Scripted("rock"), Scripted("paper")
    run_episode(RPS({"rounds": 2}), {"a": a, "b": b}, seed=1, log_path=log)
    assert [q["step"] for q in a.requests] == [0, 2] and [q["step"] for q in b.requests] == [0, 2]
    assert [e["step"] for e in events(log) if e["type"] == "step_result"] == [0, 1, 2, 3]


def test_RUN_018_illegal_agent_acts_again_alone(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a, b = Scripted("lava", "rock"), Scripted("paper")
    r = run_episode(RPS({"rounds": 1}), {"a": a, "b": b}, seed=1, log_path=log)
    assert r.reason == "finished" and r.outcome["winners"] == ["b"]  # type: ignore[index]
    starts = [e["to_act"] for e in events(log) if e["type"] == "turn_start"]
    assert starts == [["a", "b"], ["a"]]
    assert "lava" in a.requests[1]["last_error"] and len(b.requests) == 1


def test_RUN_004_derived_seeds(tmp_path: Path) -> None:
    assert derive_seed(1, "x") == derive_seed(1, "x")
    assert derive_seed(1, "x") != derive_seed(1, "o") != derive_seed(2, "x")
    log = tmp_path / "r.jsonl"
    run_episode(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()}, seed=5, log_path=log)
    seeds = {a["id"]: a["seed"] for a in events(log)[0]["agents"]}
    assert seeds == {"x": derive_seed(5, "x"), "o": derive_seed(5, "o")}


def test_RUN_005_limits_on_by_default() -> None:
    lim = Limits()
    assert (lim.max_steps, lim.max_seconds, lim.max_cost_usd, lim.max_illegal) == (
        200,
        600.0,
        1.0,
        3,
    )


def test_RUN_006_step_limit(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    r = run_episode(Counter(), {"a": Scripted()}, seed=1, log_path=log, limits=Limits(max_steps=7))
    assert (r.reason, r.steps, r.outcome) == ("step_limit", 7, None)


def test_RUN_006_time_limit(tmp_path: Path) -> None:
    ticks = itertools.count(0, 10.0)
    r = run_episode(
        Counter(),
        {"a": Scripted()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=Limits(max_seconds=35),
        monotonic=lambda: next(ticks),
    )
    assert r.reason == "time_limit" and last(r.log_path, "limit_hit")["limit"] == "time"


def test_RUN_006_null_limit_disables(tmp_path: Path) -> None:
    r = run_episode(
        Counter({"goal": 250}),
        {"a": Scripted()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=Limits(max_steps=None),
    )
    assert r.reason == "finished" and r.steps == 250


def test_RUN_007_budget_cap(tmp_path: Path) -> None:
    usage = {"input_tokens": 100, "output_tokens": 10, "cost_usd": 0.4}
    r = run_episode(
        Counter(), {"a": Scripted("inc", usage=usage)}, seed=1, log_path=tmp_path / "r.jsonl"
    )
    assert (r.reason, r.steps) == ("budget_exceeded", 3)
    assert r.total_cost_usd == pytest.approx(1.2)
    assert last(r.log_path, "limit_hit")["limit"] == "cost"


def test_RUN_008_illegal_move_error_sent_back(tmp_path: Path) -> None:
    """Covers RUN-008, RUN-017."""
    a = Scripted("bad", "inc")
    r = run_episode(Counter({"goal": 1}), {"a": a}, seed=1, log_path=tmp_path / "r.jsonl")
    assert r.reason == "finished"
    assert a.requests[0]["last_error"] is None
    assert "unknown action 'bad'" in a.requests[1]["last_error"]


def test_RUN_009_forfeit_after_repeated_illegal_moves(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    r = run_episode(
        Duel({"goal": 10}), {"a": Scripted("bad"), "b": Scripted()}, seed=1, log_path=log
    )
    assert r.reason == "forfeit"
    assert r.outcome == {"winners": ["b"], "scores": {"a": 0.0, "b": 1.0}}
    assert last(log, "forfeit")["agent"] == "a"


def test_RUN_009_legal_move_resets_illegal_count(tmp_path: Path) -> None:
    a = Scripted("bad", "bad", "inc", "bad", "bad", "inc")
    r = run_episode(Counter({"goal": 2}), {"a": a}, seed=1, log_path=tmp_path / "r.jsonl")
    assert r.reason == "finished"


def test_RUN_010_agent_error_counts_as_illegal(tmp_path: Path) -> None:
    r = run_episode(
        Counter(),
        {"a": Raising(bad_output)},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=Limits(max_illegal=2),
    )
    assert (r.reason, r.steps) == ("forfeit", 2)


def test_RUN_011_provider_error_aborts_without_forfeit(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    r = run_episode(Counter(), {"a": Raising(provider_down)}, seed=1, log_path=log)
    assert r.reason == "aborted" and r.outcome is None
    assert "forfeit" not in [e["type"] for e in events(log)]


def test_RUN_012_world_bug_ends_run(tmp_path: Path) -> None:
    class Buggy(Counter):
        def apply(self, agent: str, action: Any) -> None:
            raise ZeroDivisionError("oops")

    log = tmp_path / "r.jsonl"
    r = run_episode(Buggy(), {"a": Scripted()}, seed=1, log_path=log)
    assert r.reason == "world_error"
    assert "counter.step" in r.error and "ZeroDivisionError" in r.error  # type: ignore[operator]
    assert events(log)[-1]["type"] == "run_end"


def test_RUN_012_non_plain_world_data_is_world_error(tmp_path: Path) -> None:
    class Leaky(Counter):
        def observe(self, agent: str) -> Dict[str, Any]:
            return {"n": object()}

    r = run_episode(Leaky(), {"a": Scripted()}, seed=1, log_path=tmp_path / "r.jsonl")
    assert r.reason == "world_error" and "observe" in r.error  # type: ignore[operator]


def test_RUN_016_agent_cannot_mutate_world(tmp_path: Path) -> None:
    class Vandal(Agent):
        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            request["observation"]["board"][0] = "o"
            request["actions"].clear()
            return {"action": 4}

    w = TicTacToe()
    run_episode(
        w,
        {"x": Vandal(), "o": MinimaxTicTacToe()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=Limits(max_steps=1),
    )
    assert w.observe("x")["board"][0] is None


def test_RUN_full_tic_tac_toe_game_minimax_never_loses(tmp_path: Path) -> None:
    results: List[Any] = []
    for seed in range(10):
        r = run_episode(
            TicTacToe(),
            {"x": RandomAgent(), "o": MinimaxTicTacToe()},
            seed=seed,
            log_path=tmp_path / f"{seed}.jsonl",
        )
        results.append(r.outcome["winners"])  # type: ignore[index]
    assert all(w in ([], ["o"]) for w in results)
