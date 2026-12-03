# SPDX-License-Identifier: MIT
"""SPEC-003 Run log conformance (LOG-001..018)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import (
    Limits,
    RunLogWriter,
    log_lines,
    read_log,
    run_episode,
    validate_log,
)
from agentplaykit.envs.tic_tac_toe import TicTacToe

from .helpers import Counter, Raising, Scripted, events, last, provider_down, raw_lines, types

GOLDEN = Path(__file__).parent.parent / "golden" / "tic_tac_toe_minimax_vs_random_seed7.jsonl"
VOLATILE = {"ts", "run_id", "duration_s", "versions"}


def tic_tac_toe_run(path: Path, seed: int = 7) -> Path:
    run_episode(
        TicTacToe(), {"x": MinimaxTicTacToe(), "o": RandomAgent()}, seed=seed, log_path=path
    )
    return path


def normalize(path: Path) -> str:
    out = []
    for line in log_lines(path.read_text(encoding="utf-8")):
        e: Dict[str, Any] = json.loads(line)
        out.append(json.dumps({k: ("*" if k in VOLATILE else v) for k, v in e.items()}))
    return "\n".join(out) + "\n"


def test_LOG_001_jsonl_utf8_no_blank_lines(tmp_path: Path) -> None:
    lines = raw_lines(tic_tac_toe_run(tmp_path / "r.jsonl"))
    assert lines[-1] == ""  # trailing newline, nothing after it
    for line in lines[:-1]:
        assert line and isinstance(json.loads(line), dict)
    assert b"\r\n" not in (tmp_path / "r.jsonl").read_bytes()


def test_LOG_002_seq_and_ts(tmp_path: Path) -> None:
    evs = events(tic_tac_toe_run(tmp_path / "r.jsonl"))
    assert [e["seq"] for e in evs] == list(range(len(evs)))
    assert all(e["ts"].endswith("Z") for e in evs)


def test_LOG_003_first_run_start_last_run_end_and_incomplete_detected(tmp_path: Path) -> None:
    log = tic_tac_toe_run(tmp_path / "r.jsonl")
    t = types(log)
    assert t[0] == "run_start" and t[-1] == "run_end"
    assert read_log(log).complete
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join(raw_lines(log)[:5]) + "\n", encoding="utf-8")
    assert not read_log(cut).complete


def test_LOG_004_every_log_validates(tmp_path: Path) -> None:
    for seed in range(5):
        assert validate_log(tic_tac_toe_run(tmp_path / f"{seed}.jsonl", seed)) == []
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"seq":0,"ts":"x","type":"nope"}\n', encoding="utf-8")
    assert validate_log(bad)


def test_LOG_005_run_start_fields(tmp_path: Path) -> None:
    s = events(tic_tac_toe_run(tmp_path / "r.jsonl"))[0]
    assert s["log_version"] == 1 and s["seed"] == 7
    assert s["world"] == {
        "name": "tic-tac-toe",
        "version": "1",
        "view": {"type": "grid", "key": "board", "rows": 3, "cols": 3},  # LOG-022
        "analysis": {  # SPEC-022 STR-003
            "kind": "exact",
            "values": "1 win, 0 draw, -1 loss with perfect play",
            "blunder_threshold": 1,
            "best_margin": 0,
        },
    }
    assert [a["id"] for a in s["agents"]] == ["x", "o"]
    assert set(s["versions"]) == {"agentplaykit", "python", "platform"}
    assert set(s["limits"]) == {
        "max_steps",
        "max_seconds",
        "max_cost_usd",
        "max_illegal",
        "max_message_chars",
        "max_messages_per_turn",
        "max_tokens",
    }


def test_LOG_006_to_011_turn_events(tmp_path: Path) -> None:
    """Covers LOG-006, LOG-007, LOG-008, LOG-009."""
    evs = events(tic_tac_toe_run(tmp_path / "r.jsonl"))
    turn = [e["type"] for e in evs[1:6]]
    assert turn == ["turn_start", "observation", "action", "usage", "step_result"]
    assert evs[1]["to_act"] == ["x"]
    assert evs[2]["agent"] == "x" and "board" in evs[2]["data"]
    assert evs[5]["ok"] is True


def test_LOG_012_provider_and_agent_errors_are_distinct(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    run_episode(Counter(), {"a": Raising(provider_down)}, seed=1, log_path=log)
    e = last(log, "provider_error")
    assert e["retryable"] is False and e["attempt"] == 1 and "agent_error" not in types(log)


def test_LOG_013_forfeit_and_limit_hit(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    run_episode(Counter(), {"a": Scripted("bad")}, seed=1, log_path=log)
    assert last(log, "forfeit")["agent"] == "a"
    run_episode(Counter(), {"a": Scripted()}, seed=1, log_path=log, limits=Limits(max_steps=4))
    assert last(log, "limit_hit") == {**last(log, "limit_hit"), "limit": "steps", "value": 4}


def test_LOG_014_run_end_fields(tmp_path: Path) -> None:
    e = last(tic_tac_toe_run(tmp_path / "r.jsonl"), "run_end")
    assert e["reason"] == "finished" and set(e["outcome"]) == {"winners", "scores"}
    assert e["steps"] >= 5 and e["total_cost_usd"] == 0 and e["duration_s"] >= 0


def test_LOG_015_each_event_flushed(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    w = RunLogWriter(path)
    w.write("turn_start", {"step": 0, "to_act": ["a"]})
    assert json.loads(path.read_text(encoding="utf-8"))["type"] == "turn_start"
    w.close()


def test_LOG_016_secrets_redacted(tmp_path: Path) -> None:
    secret = "sk-test-1234567890"
    log = tmp_path / "r.jsonl"
    agent = Scripted("inc", reasoning=f"my key is {secret}")
    run_episode(Counter({"goal": 1}), {"a": agent}, seed=1, log_path=log, secrets=[secret])
    text = log.read_text(encoding="utf-8")
    assert secret not in text and "[REDACTED]" in text


def test_LOG_017_golden_log(tmp_path: Path) -> None:
    got = normalize(tic_tac_toe_run(tmp_path / "r.jsonl"))
    if os.environ.get("UPDATE_GOLDEN"):
        with GOLDEN.open("w", encoding="utf-8", newline="\n") as f:
            f.write(got)
    if not GOLDEN.exists():
        pytest.fail("golden log missing; run with UPDATE_GOLDEN=1")
    assert got == GOLDEN.read_text(encoding="utf-8")


def test_LOG_018_log_version(tmp_path: Path) -> None:
    starts: List[Dict[str, Any]] = [e for e in events(tic_tac_toe_run(tmp_path / "r.jsonl"))[:1]]
    assert starts[0]["log_version"] == 1


def test_LOG_001_unicode_line_separators_stay_inside_events(tmp_path: Path) -> None:
    """Covers LOG-001: lines are separated by \\n only, so U+2028/U+2029/U+0085 in model text
    (which str.splitlines() would treat as line breaks) never split an event."""
    tricky = "a b c\x85d\x0be\x1cf"
    log = tmp_path / "r.jsonl"
    run_episode(
        Counter({"goal": 1}), {"a": Scripted("inc", reasoning=tricky)}, seed=1, log_path=log
    )
    actions = [e for e in read_log(log).events if e["type"] == "action"]
    assert actions[0]["reasoning"] == tricky
    assert validate_log(log) == []
