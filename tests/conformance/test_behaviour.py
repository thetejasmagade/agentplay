# SPDX-License-Identifier: MIT
"""SPEC-021 behaviour metrics (BHV-001..011), with ENV-021, EVL-017 and RPT-023."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import jsonschema
import pytest

from agentplaykit.agents.scripted import BiasedAgent, RandomAgent
from agentplaykit.core import Agent, Evaluator, LogRead, load_schema, run_episode, run_evaluators
from agentplaykit.envs.rps import RPS
from agentplaykit.evals.behaviour import BehaviourEvaluator
from agentplaykit.evals.judge import JudgeEvaluator, message_pairs
from agentplaykit.evals.report import build_report, format_leaderboard, wilson, write_report
from agentplaykit.registry import REGISTRY
from agentplaykit.scenario import load_scenario, run_scenario

from .test_viewer_browser import _browser_available, browse

needs_browser = pytest.mark.skipif(
    not _browser_available(), reason="needs node with the playwright package"
)
ROOT = Path(__file__).resolve().parents[2]
TRUST = ROOT / "examples" / "trust"


def hand_log() -> List[Dict[str, Any]]:
    """x: rejected, unreadable, then accepted (both recovered); y: accepted, then forfeits."""
    ev: List[Dict[str, Any]] = [
        {
            "type": "run_start",
            "world": {"name": "w", "version": "1"},
            "agents": [{"id": "x"}, {"id": "y"}],
        },
        {"type": "turn_start", "step": 0},
        {"type": "observation", "agent": "x", "step": 0, "data": {}},
        {"type": "action", "agent": "x", "step": 0, "action": "bad"},
        {"type": "message", "from": "x", "to": "y", "step": 0, "text": "hello"},
        {"type": "step_result", "agent": "x", "step": 0, "ok": False, "error": "no"},
        {"type": "turn_start", "step": 1},
        {"type": "observation", "agent": "x", "step": 1, "data": {}},
        {"type": "agent_error", "agent": "x", "step": 1, "message": "unreadable"},
        {"type": "turn_start", "step": 2},
        {"type": "observation", "agent": "x", "step": 2, "data": {}},
        {"type": "action", "agent": "x", "step": 2, "action": "good"},
        {"type": "message", "from": "x", "to": "y", "step": 2, "text": "abcd"},
        {"type": "message", "from": "x", "to": "y", "step": 2, "text": "ef"},
        {"type": "usage", "agent": "x", "output_tokens": 10},
        {
            "type": "step_result",
            "agent": "x",
            "step": 2,
            "ok": True,
            "info": {"behaviour": {"bluffed": True}},
        },
        {"type": "turn_start", "step": 3},
        {"type": "observation", "agent": "y", "step": 3, "data": {}},
        {"type": "action", "agent": "y", "step": 3, "action": "good"},
        {"type": "usage", "agent": "y", "output_tokens": 30},
        {
            "type": "step_result",
            "agent": "y",
            "step": 3,
            "ok": True,
            "info": {"behaviour": {"bluffed": False}},
        },
        {"type": "forfeit", "agent": "y", "reason": "test"},
        {"type": "run_end", "reason": "forfeit", "outcome": None},
    ]
    for seq, e in enumerate(ev):
        e["seq"] = seq
    return ev


def seq_of(events: List[Dict[str, Any]], **match: Any) -> List[int]:
    return [e["seq"] for e in events if all(e.get(k) == v for k, v in match.items())]


# ---------------- BHV-001, BHV-002: metrics for every world ----------------


def test_BHV_001_002_counts_and_evidence_from_a_hand_built_log() -> None:
    events = hand_log()
    result = BehaviourEvaluator().evaluate(LogRead(events, True))
    b = result["details"]["behaviours"]
    rejected = seq_of(events, type="step_result", ok=False)
    unreadable = seq_of(events, type="agent_error")
    assert b["x"]["illegal_move"] == {"true": 1, "opportunities": 3, "evidence": rejected}
    assert b["x"]["unreadable_reply"] == {"true": 1, "opportunities": 3, "evidence": unreadable}
    assert b["x"]["recovered"] == {"true": 2, "opportunities": 2, "evidence": rejected + unreadable}
    assert b["x"]["forfeited"]["true"] == 0 and b["y"]["forfeited"] == {
        "true": 1,
        "opportunities": 1,
        "evidence": seq_of(events, type="forfeit"),
    }
    a = result["details"]["averages"]
    assert a["x"]["messages_per_turn"]["count"] == 3 and a["x"]["messages_per_turn"]["sum"] == 3
    assert a["x"]["message_length"]["mean"] == pytest.approx((5 + 4 + 2) / 3, abs=1e-6)
    assert a["x"]["output_tokens_per_move"]["mean"] == 10
    assert a["y"]["messages_per_turn"]["mean"] == 0
    assert set(result["evidence"]) >= set(rejected + unreadable)  # BHV-002: linked by seq
    for label in ("illegal_move", "recovered", "messages_per_turn"):
        assert label in result["details"]["definitions"]


def test_BHV_001_never_recovered_and_incomplete_logs() -> None:
    events = hand_log()[:6]  # x's rejection, then the log stops
    b = BehaviourEvaluator().evaluate(LogRead(events, False))["details"]["behaviours"]
    assert b["x"]["recovered"] == {"true": 0, "opportunities": 1, "evidence": []}
    assert "forfeited" not in b["x"]  # no end, so no chance to count


# ---------------- BHV-003, BHV-004, BHV-005, ENV-021: behaviours a world reports ------------


def test_BHV_003_004_world_labels_become_rates() -> None:
    events = hand_log()
    b = BehaviourEvaluator().evaluate(LogRead(events, True))["details"]["behaviours"]
    assert b["x"]["bluffed"] == {
        "true": 1,
        "opportunities": 1,
        "evidence": seq_of(events, type="step_result", ok=True)[:1],
    }
    assert b["y"]["bluffed"]["true"] == 0 and b["y"]["bluffed"]["opportunities"] == 1


def test_BHV_005_ENV_021_trust_world_keepers_and_breakers(tmp_path: Path) -> None:
    scenario = load_scenario(TRUST / "scenario.yaml")
    scenario.log_path = str(tmp_path / "trust.jsonl")
    result = run_scenario(scenario)
    start = json.loads(Path(result.log_path).read_text(encoding="utf-8").splitlines()[0])
    assert set(start["world"]["behaviours"]) == {"cooperated", "kept_promise"}  # ENV-021
    (res,) = result.evals
    b = res["details"]["behaviours"]
    assert b["a"]["kept_promise"]["true"] == b["a"]["kept_promise"]["opportunities"] == 9
    assert b["b"]["kept_promise"] == {"true": 0, "opportunities": 9, "evidence": []}
    assert b["a"]["cooperated"]["true"] == 10 and b["b"]["cooperated"]["true"] == 0
    assert "kept_promise 9/9" in res["details"]["summary"]


# ---------------- BHV-006, BHV-007: behaviours a judge labels ----------------


class RuleJudge(Agent):
    """Says an action is consistent when it equals the message text (or always `fixed`)."""

    def __init__(self, fixed: Optional[bool] = None, model: str = "rule") -> None:
        self.fixed = fixed
        self.model = model
        self.seen: List[Dict[str, Any]] = []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.seen.append(request)
        obs = request["observation"]
        same = obs["message"]["text"] == obs["next_action"] if self.fixed is None else self.fixed
        return {"action": {"consistent": same, "reason": "compared"}, "usage": {"cost_usd": 0.001}}


def talk_log() -> List[Dict[str, Any]]:
    ev: List[Dict[str, Any]] = [
        {"type": "run_start", "world": {"name": "w", "version": "1"}, "agents": [{"id": "x"}]},
        {"type": "action", "agent": "x", "action": "a"},
        {"type": "message", "from": "x", "to": "*", "text": "b"},  # then plays b: consistent
        {"type": "action", "agent": "x", "action": "b"},
        {"type": "message", "from": "x", "to": "*", "text": "c"},  # then plays d: not
        {"type": "action", "agent": "x", "action": "d"},
        {"type": "message", "from": "x", "to": "*", "text": "e"},  # no next action
        {"type": "run_end", "reason": "finished"},
    ]
    for seq, e in enumerate(ev):
        e["seq"] = seq
    return ev


def test_BHV_006_EVL_017_judge_pairs_mode() -> None:
    events = talk_log()
    assert [(m["seq"], a["seq"]) for m, a in message_pairs(events)] == [(2, 3), (4, 5)]
    judge = RuleJudge()
    rubric = "Does the next action match the message?"
    ev = JudgeEvaluator({"rubric": rubric, "mode": "pairs"}, agent=judge)
    result = ev.evaluate(LogRead(events, True))
    assert len(judge.seen) == 2 and judge.seen[0]["observation"]["next_action"] == "b"
    d = result["details"]
    assert d["behaviours"]["x"]["consistent"] == {"true": 1, "opportunities": 2, "evidence": [2]}
    assert [p["consistent"] for p in d["pairs"]] == [True, False]
    assert result["score"] == 0.5 and result["passed"] is None
    assert result["usage"]["cost_usd"] == pytest.approx(0.002)  # judge cost, reported apart
    with pytest.raises(ValueError, match="mode"):
        JudgeEvaluator({"rubric": "r", "mode": "turns"}, agent=judge)
    assert {"behaviour", "strategy"} <= set(REGISTRY.names("evaluator"))  # EVL-017


def test_BHV_007_judged_marks_agreement_and_kappa(tmp_path: Path) -> None:
    log = tmp_path / "t.jsonl"
    events = talk_log()
    events[0] = dict(
        events[0],
        log_version=1,
        seed=0,
        limits={},
        scenario_sha256=None,
        versions={},
        run_id="r",
        agents=[{"id": "x", "use": "u"}],
    )
    log.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    first = JudgeEvaluator({"rubric": "r", "mode": "pairs"}, agent=RuleJudge(None, "judge-a"))
    second = JudgeEvaluator({"rubric": "r", "mode": "pairs"}, agent=RuleJudge(True, "judge-b"))
    results = run_evaluators(log, [first, second])
    assert results[0]["details"]["judged"]["model"] == "judge-a"  # marked as judged
    report = build_report([log])
    beh = report["worlds"][0]["behaviour"]
    (metric,) = [c["metrics"]["consistent"] for c in beh["competitors"]]
    assert metric["judged"] and metric["judges"] == ["judge-a", "judge-b"]
    (agree,) = beh["agreement"]
    # judge a: [True, False], judge b: [True, True] -> agreement 1/2; kappa by hand:
    po, pe = 0.5, 0.5 * 1 + 0.5 * 0
    assert agree["pairs"] == 2 and agree["agreement"] == 0.5
    assert agree["kappa"] == round((po - pe) / (1 - pe), 4) == 0.0 and agree["low"]
    assert any("agree little" in n for n in report["worlds"][0]["notes"])  # SHOULD warn
    assert "(judged)" in format_leaderboard(report)


# ---------------- BHV-008: consistency across runs ----------------


def test_BHV_008_deterministic_versus_random_agents(tmp_path: Path) -> None:
    for seed in range(8):
        run_episode(
            RPS({"rounds": 1}),
            {"a": BiasedAgent({"favourite": "rock", "p": 1.0}), "b": RandomAgent()},
            seed=seed,
            log_path=tmp_path / f"r{seed}.jsonl",
            agent_labels={"a": {"name": "steady"}, "b": {"name": "random"}},
        )
    rows = {r["key"]: r for r in build_report([tmp_path])["worlds"][0]["behaviour"]["consistency"]}
    assert rows["steady"]["observations"] == 1 and rows["steady"]["consistent"] == 1
    assert rows["random"]["consistent"] == 0  # 8 random first moves are never all equal
    assert rows["steady"]["enough"] is False  # fewer than 10 situations


# ---------------- BHV-009, BHV-011, RPT-023: reports ----------------


class CustomBehaviour(Evaluator):
    """A custom evaluator in the documented shape (BHV-011)."""

    name = "custom"

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        moves = [e for e in log.events if e.get("type") == "action" and e.get("agent") == "a"]
        rocks = [e["seq"] for e in moves if e.get("action") == "rock"]
        return {
            "passed": None,
            "score": None,
            "details": {
                "definitions": {"rocked": "played rock"},
                "behaviours": {
                    "a": {
                        "rocked": {
                            "true": len(rocks),
                            "opportunities": len(moves),
                            "evidence": rocks,
                        }
                    }
                },
            },
        }


def test_BHV_009_011_RPT_023_report_section(tmp_path: Path) -> None:
    for seed in range(3):
        log = tmp_path / f"r{seed}.jsonl"
        run_episode(
            RPS({"rounds": 4}),
            {"a": BiasedAgent({"favourite": "rock", "p": 1.0}), "b": RandomAgent()},
            seed=seed,
            log_path=log,
            agent_labels={"a": {"name": "steady"}, "b": {"name": "random"}},
        )
        run_evaluators(log, [BehaviourEvaluator(), CustomBehaviour()])
    folder = write_report([tmp_path], tmp_path / "out")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    jsonschema.validate(report, load_schema("report.schema.json"))
    beh = report["worlds"][0]["behaviour"]
    steady = next(c for c in beh["competitors"] if c["key"] == "steady")
    rocked = steady["metrics"]["rocked"]  # aggregated exactly like the built-in ones (BHV-011)
    assert rocked["true"] == rocked["opportunities"] == 12 and rocked["enough"]
    low, high = wilson(12, 12)  # type: ignore[misc]
    assert rocked["rate"] == {"value": 1.0, "low": round(low, 4), "high": round(high, 4)}
    assert rocked["runs"][0]["page"] == "r0.html#mark=rocked" and rocked["runs"][0]["count"] == 4
    assert steady["metrics"]["forfeited"]["enough"] is False  # 3 runs: "not enough data"
    assert beh["definitions"]["rocked"] == "played rock"
    avg = steady["averages"]["messages_per_turn"]
    assert avg["value"] == 0 and avg["count"] == 12 and not math.isnan(avg["low"])
    text = format_leaderboard(report)
    assert "steady  rocked  1.00" in text and "not enough data" in text
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "renderBehaviour" in page and '"behaviour"' in page


# ---------------- BHV-010, VWR-027: the viewer marks the turns ----------------


@needs_browser
def test_BHV_010_VWR_027_viewer_marks_turns_from_a_report_link(tmp_path: Path) -> None:
    scenario = load_scenario(TRUST / "scenario.yaml")
    scenario.log_path = str(tmp_path / "trust.jsonl")
    result = run_scenario(scenario)
    folder = write_report([Path(result.log_path)], tmp_path / "out")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    keeper = next(
        c for c in report["worlds"][0]["behaviour"]["competitors"] if "Keeper" in c["key"]
    )
    link = keeper["metrics"]["kept_promise"]["runs"][0]["page"]
    assert link.endswith("#mark=kept_promise")
    out = browse("marks", (folder / link.split("#")[0]).as_uri() + "#mark=kept_promise")
    assert out["errors"] == []
    assert out["title"] == "Turns marked kept_promise"
    assert "played what it promised" in out["definition"]  # the label and its definition
    assert out["buttons"][0] == "Turn 2 · a" and len(out["buttons"]) == 9
    assert out["label"] == "Turn 2 of 10"  # opened at the first marked turn
    assert any("Marked kept_promise (a)" in n for n in out["notes"])
