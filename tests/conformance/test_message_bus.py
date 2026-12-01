# SPDX-License-Identifier: MIT
"""SPEC-008 Message bus conformance (MSG-001..013) and the M3 exit check."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from agentplaykit.core import Limits, MessageBus, read_log, run_episode
from agentplaykit.envs.blank import Blank
from agentplaykit.envs.rps import RPS
from agentplaykit.registry import Registry
from agentplaykit.scenario import load_scenario, run_scenario

from .helpers import Counter, Duel, Scripted, events

TIC_TAC_TOE_CHAT = (
    Path(__file__).resolve().parents[2] / "examples" / "tic-tac-toe-chat" / "scenario.yaml"
)


def msg(to: Any, text: str) -> Dict[str, Any]:
    return {"to": to, "text": text}


def of_type(path: Path, type_: str) -> List[Dict[str, Any]]:
    return [e for e in events(path) if e["type"] == type_]


def test_MSG_001_002_say_delivered_in_next_request(tmp_path: Path) -> None:
    """Covers MSG-001, MSG-002, RUN-015, LOG-010."""
    log = tmp_path / "r.jsonl"
    a, b = Scripted("inc", say=[msg("b", "hi")]), Scripted()
    run_episode(Duel({"goal": 4}), {"a": a, "b": b}, seed=1, log_path=log)
    assert b.requests[0]["inbox"] == [{"from": "a", "to": "b", "text": "hi", "step": 0}]
    assert b.requests[1]["inbox"] == [{"from": "a", "to": "b", "text": "hi", "step": 2}]
    m = of_type(log, "message")[0]
    assert (m["from"], m["to"], m["text"], m["step"]) == ("a", "b", "hi", 0)


def test_MSG_003_private_messages_reach_only_recipients(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    world = Blank({"agents": ["a", "b", "c"], "turns": 6})
    a = Scripted("pass", say=[msg("b", "secret"), msg("*", "hello all")])
    b, c = Scripted("pass"), Scripted("pass")
    run_episode(world, {"a": a, "b": b, "c": c}, seed=1, log_path=log)
    assert [m["text"] for m in b.requests[0]["inbox"]] == ["secret", "hello all"]
    assert [m["text"] for m in c.requests[0]["inbox"]] == ["hello all"]
    assert [m["text"] for m in of_type(log, "message")][:2] == ["secret", "hello all"]


def test_MSG_004_stable_total_order() -> None:
    bus = MessageBus(["a", "b", "c"])
    bus.post("c", [msg("b", "c0")], step=0)
    bus.post("a", [msg("b", "a0-1"), msg("b", "a0-2")], step=0)
    bus.post("a", [msg("*", "a1")], step=1)
    assert [m["text"] for m in bus.inbox("b")] == ["a0-1", "a0-2", "c0", "a1"]
    assert bus.inbox("b") == []  # delivered once


def test_MSG_005_size_and_count_limits() -> None:
    bus = MessageBus(["a", "b"], max_chars=5, max_per_turn=2)
    sent, dropped = bus.post("a", [msg("b", "ok"), msg("b", "far too long"), msg("b", "x")], step=3)
    assert [m["text"] for m in sent] == ["ok"]
    assert [d["reason"] for d in dropped] == [
        "message longer than 5 characters",
        "more than 2 messages in one turn",
    ]
    assert dropped[0]["text"] == "far t" and dropped[0]["step"] == 3
    assert bus.notes("a") == [
        "message dropped: message longer than 5 characters",
        "message dropped: more than 2 messages in one turn",
    ]
    assert bus.notes("a") == []


def test_MSG_006_unknown_or_self_rejected_move_unaffected(tmp_path: Path) -> None:
    """Covers MSG-006, MSG-011, AGT-012, LOG-019."""
    log = tmp_path / "r.jsonl"
    a = Scripted("inc", say=[msg("zed", "?"), msg("a", "me"), msg(["b", "a"], "mixed")])
    run_episode(Duel({"goal": 3}), {"a": a, "b": Scripted()}, seed=1, log_path=log)
    reasons = [d["reason"] for d in of_type(log, "message_dropped")[:3]]
    assert reasons == [
        'unknown recipient "zed"',
        "cannot send a message to yourself",
        "cannot send a message to yourself",
    ]
    assert of_type(log, "step_result")[0]["ok"] is True
    assert a.requests[1]["notes"][0] == 'message dropped: unknown recipient "zed"'


def test_MSG_007_messages_are_text_only(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a = Scripted("inc", say=[{"to": "b", "text": "hi", "action": "inc", "x": 1}])
    r = run_episode(Duel({"goal": 2}), {"a": a, "b": Scripted()}, seed=1, log_path=log)
    m = of_type(log, "message")[0]
    assert set(m) == {"seq", "ts", "type", "from", "to", "text", "step"}
    assert r.steps == 2
    bad, dropped = MessageBus(["a", "b"]).post("a", [{"to": "b", "text": 5}, "hi"], step=0)
    assert bad == [] and len(dropped) == 2


def test_MSG_008_world_can_disable_chat(tmp_path: Path) -> None:
    class Quiet(Counter):
        chat = False

    log = tmp_path / "r.jsonl"
    run_episode(
        Quiet({"goal": 1}), {"a": Scripted("inc", say=[msg("*", "hi")])}, seed=1, log_path=log
    )
    assert of_type(log, "message") == []
    assert of_type(log, "message_dropped")[0]["reason"] == "this world does not allow messages"


def test_MSG_009_message_cost_is_part_of_reported_usage(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    usage = {"input_tokens": 3, "output_tokens": 9, "cost_usd": 0.01}
    a = Scripted("inc", say=[msg("b", "hi")], usage=usage)
    r = run_episode(Duel({"goal": 1}), {"a": a, "b": Scripted()}, seed=1, log_path=log)
    assert r.total_cost_usd == 0.01 and of_type(log, "usage")[0]["output_tokens"] == 9


def test_MSG_010_public_message_skips_sender(tmp_path: Path) -> None:
    a = Scripted("inc", say=[msg("*", "hi")])
    run_episode(Duel({"goal": 4}), {"a": a, "b": Scripted()}, seed=1, log_path=tmp_path / "r.jsonl")
    assert all(q["inbox"] == [] for q in a.requests)


def test_MSG_012_limits_from_scenario(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    a = Scripted("inc", say=[msg("b", "hello")])
    run_episode(
        Duel({"goal": 1}),
        {"a": a, "b": Scripted()},
        seed=1,
        log_path=log,
        limits=Limits(max_message_chars=3),
    )
    assert of_type(log, "message_dropped")[0]["reason"] == "message longer than 3 characters"


def test_MSG_013_simultaneous_messages_wait_for_next_round(tmp_path: Path) -> None:
    a = Scripted("rock", say=[msg("b", "I play rock")])
    b = Scripted("paper")
    run_episode(RPS({"rounds": 2}), {"a": a, "b": b}, seed=1, log_path=tmp_path / "r.jsonl")
    assert b.requests[0]["inbox"] == []
    assert [m["text"] for m in b.requests[1]["inbox"]] == ["I play rock"]


def test_M3_exit_tic_tac_toe_chat_is_reproducible(tmp_path: Path) -> None:
    reg = Registry(entry_points=lambda g: [])
    logs = []
    for i in range(2):
        s = load_scenario(TIC_TAC_TOE_CHAT, registry=reg)
        s.log_path = str(tmp_path / f"{i}.jsonl")
        run_scenario(s, registry=reg)
        evs = read_log(s.log_path).events
        logs.append(
            [
                json.dumps(
                    {
                        k: v
                        for k, v in e.items()
                        if k not in ("ts", "run_id", "duration_s", "versions")
                    }
                )
                for e in evs
            ]
        )
    assert logs[0] == logs[1]
    kinds = [json.loads(e)["type"] for e in logs[0]]
    assert kinds.count("message") >= 4 and kinds.count("action") >= 5
    first_msg, last_action = kinds.index("message"), len(kinds) - kinds[::-1].index("action")
    assert first_msg < last_action  # chat is interleaved with the moves
