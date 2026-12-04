# SPDX-License-Identifier: MIT
"""SPEC-010 Evaluators conformance (EVL-001..014) and the M5 exit criteria."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import jsonschema
import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import (
    Agent,
    Evaluator,
    LogRead,
    eval_path,
    load_schema,
    read_log,
    run_episode,
    run_evaluators,
)
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.judge import JudgeEvaluator
from agentplaykit.evals.outcome import OutcomeChecker
from agentplaykit.evals.summary import run_many
from agentplaykit.registry import Registry
from agentplaykit.scenario import load_scenario, run_scenario

from .helpers import Scripted

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
SCENARIO = """\
agentplay: 1
name: evals
seed: 5
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
evaluators:
  - {use: outcome, config: {agent: x}}
"""


@pytest.fixture
def reg() -> Registry:
    return Registry(entry_points=lambda g: [])


def tic_tac_toe_log(tmp_path: Path, seed: int = 1, name: str = "r.jsonl") -> Path:
    path = tmp_path / name
    run_episode(
        TicTacToe(), {"x": MinimaxTicTacToe(), "o": RandomAgent()}, seed=seed, log_path=path
    )
    return path


class Recorder(Evaluator):
    name = "recorder"

    def __init__(self, config: Any = None) -> None:
        super().__init__(config)
        self.seen: List[Any] = []

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        self.seen.append(log)
        return {"name": self.name, "passed": True, "score": float(len(log.events)), "details": {}}


def test_EVL_001_011_evaluate_receives_a_log_copy(tmp_path: Path) -> None:
    """Covers EVL-001, EVL-011."""
    path = tic_tac_toe_log(tmp_path)
    rec = Recorder()
    run_evaluators(path, [rec])
    (log,) = rec.seen
    assert isinstance(log, LogRead) and log.complete
    assert log.events == read_log(path).events


def test_EVL_002_012_results_file_and_schema(tmp_path: Path) -> None:
    """Covers EVL-002, EVL-012."""
    path = tic_tac_toe_log(tmp_path)
    results = run_evaluators(path, [OutcomeChecker({"agent": "x"})])
    out = eval_path(path)
    assert out == tmp_path / "r.eval.json"
    data = json.loads(out.read_text(encoding="utf-8"))
    jsonschema.validate(data, load_schema("evalresult.schema.json"))
    assert data == {"log": str(path), "results": results}
    assert set(results[0]) >= {"name", "passed", "score", "details"}


def test_EVL_003_004_evaluators_cannot_touch_the_log_or_each_other(tmp_path: Path) -> None:
    """Covers EVL-003, EVL-004."""
    path = tic_tac_toe_log(tmp_path)
    before = path.read_bytes()

    class Vandal(Evaluator):
        name = "vandal"

        def evaluate(self, log: LogRead) -> Dict[str, Any]:
            log.events.clear()
            return {"name": self.name, "passed": None, "score": None, "details": {}}

    rec = Recorder()
    run_evaluators(path, [Vandal(), rec])
    assert path.read_bytes() == before
    assert rec.seen[0].events == read_log(path).events


def test_EVL_003_evaluators_run_after_agents_are_closed(tmp_path: Path, reg: Registry) -> None:
    order: List[str] = []

    class Closing(Scripted):
        def close(self) -> None:
            order.append("agent closed")

    class Late(Evaluator):
        name = "late"

        def evaluate(self, log: LogRead) -> Dict[str, Any]:
            order.append("evaluated")
            return {"name": self.name, "passed": True, "score": None, "details": {}}

    from .helpers import Counter

    r = run_episode(Counter({"goal": 1}), {"a": Closing()}, seed=1, log_path=tmp_path / "r.jsonl")
    run_evaluators(r.log_path, [Late()])
    assert order == ["agent closed", "evaluated"]


def test_EVL_005_failing_evaluator_is_reported_not_fatal(tmp_path: Path) -> None:
    path = tic_tac_toe_log(tmp_path)

    class Broken(Evaluator):
        name = "broken"

        def evaluate(self, log: LogRead) -> Dict[str, Any]:
            raise KeyError("missing")

    class Bad(Evaluator):
        name = "bad"

        def evaluate(self, log: LogRead) -> Dict[str, Any]:
            return {"passed": "yes"}  # not a valid result

    results = run_evaluators(path, [Broken(), Bad(), OutcomeChecker()])
    assert results[0]["name"] == "broken" and results[0]["passed"] is None
    assert results[0]["code"] == "evaluator.bug"  # SPEC-023 ERR-012: a code, not a class name
    assert "test_evaluators.py:" in results[0]["error"] and "'missing'" in results[0]["error"]
    assert "KeyError" not in results[0]["error"] and results[0]["fix"]
    assert results[1]["name"] == "bad" and "invalid result" in results[1]["error"]
    assert results[2]["passed"] is True


VERDICT = {"passed": True, "score": 0.8, "reason": "x played well"}


def test_EVL_006_013_judge_uses_any_agent_and_reports_its_own_usage(tmp_path: Path) -> None:
    path = tic_tac_toe_log(tmp_path)
    usage = {"input_tokens": 900, "output_tokens": 40, "cost_usd": 0.01}
    judge_agent = Scripted(VERDICT, usage=usage)
    judge_agent.reset(0, "judge")
    judge = JudgeEvaluator({"rubric": "Did x play sensibly?"}, agent=judge_agent)
    (result,) = run_evaluators(path, [judge])
    assert (result["passed"], result["score"]) == (True, 0.8)
    assert result["details"]["reason"] == "x played well"
    assert result["usage"] == usage
    req = judge_agent.requests[0]
    assert req["observation"]["rubric"] == "Did x play sensibly?"
    assert any(line.get("action") is not None for line in req["observation"]["transcript"])
    assert req["actions"]["required"] == ["passed", "score", "reason"]
    assert read_log(path).events[-1]["total_cost_usd"] == 0  # judge cost is not run cost


def test_EVL_013_judge_bad_verdict_and_config(tmp_path: Path) -> None:
    path = tic_tac_toe_log(tmp_path)
    bad = Scripted({"passed": "maybe"})
    bad.reset(0, "judge")
    (result,) = run_evaluators(path, [JudgeEvaluator({"rubric": "?"}, agent=bad)])
    assert result["passed"] is None and "verdict" in result["error"]
    with pytest.raises(ValueError, match="rubric"):
        JudgeEvaluator({"rubric": "  ", "agent": {"use": "scripted/random"}})
    # a rubric is optional only for a workspace run with judge checks (SPEC-030)
    (missing,) = run_evaluators(path, [JudgeEvaluator({}, agent=bad)])
    assert missing["passed"] is None and "rubric" in missing["error"]


def test_EVL_007_014_multi_run_summary(tmp_path: Path, reg: Registry) -> None:
    """Covers EVL-007, EVL-014."""
    scenario = tmp_path / "s.yaml"
    scenario.write_text(SCENARIO, encoding="utf-8")
    out = tmp_path / "runs"
    summary = run_many(load_scenario(scenario, registry=reg), 20, out_dir=out, registry=reg)
    assert summary["seeds"] == list(range(5, 25))
    assert summary["logs"] == [str(out / f"evals-{s}.jsonl") for s in range(5, 25)]
    assert all(Path(p).exists() and eval_path(p).exists() for p in summary["logs"])
    steps = [row["steps"] for row in summary["rows"]]
    assert summary["steps"]["min"] == min(steps) and summary["steps"]["max"] == max(steps)
    assert summary["steps"]["mean"] == pytest.approx(sum(steps) / 20)
    assert summary["reasons"] == {"finished": 20}
    assert sum(summary["outcomes"].values()) == 20 and "o" not in summary["outcomes"]
    rate = summary["evals"]["outcome"]
    assert rate["judged"] == 20 and rate["pass_rate"] == rate["passed"] / 20
    text = (out / "evals-summary.json").read_text(encoding="utf-8")
    assert '"ts"' not in text and "duration" not in text


def test_M5_exit_summary_reproducible_from_seeds(tmp_path: Path, reg: Registry) -> None:
    scenario = tmp_path / "s.yaml"
    scenario.write_text(SCENARIO, encoding="utf-8")
    out = tmp_path / "runs"
    run_many(load_scenario(scenario, registry=reg), 20, out_dir=out, registry=reg)
    first = (out / "evals-summary.json").read_bytes()
    run_many(load_scenario(scenario, registry=reg), 20, out_dir=out, registry=reg)
    assert (out / "evals-summary.json").read_bytes() == first


def test_EVL_008_one_run_reproduced_alone(tmp_path: Path, reg: Registry) -> None:
    scenario = tmp_path / "s.yaml"
    scenario.write_text(SCENARIO, encoding="utf-8")
    summary = run_many(
        load_scenario(scenario, registry=reg), 4, out_dir=tmp_path / "many", registry=reg
    )
    s = load_scenario(scenario, registry=reg)
    s.seed, s.log_path = 7, str(tmp_path / "alone.jsonl")
    run_scenario(s, registry=reg)
    volatile = ("ts", "run_id", "duration_s", "versions")

    def norm(path: Any) -> List[Dict[str, Any]]:
        return [{k: v for k, v in e.items() if k not in volatile} for e in read_log(path).events]

    assert norm(summary["logs"][2]) == norm(tmp_path / "alone.jsonl")


def test_EVL_009_outcome_checker() -> None:
    def log(reason: str, outcome: Any, complete: bool = True) -> LogRead:
        events = [{"seq": 0, "type": "run_start"}]
        if complete:
            events.append({"seq": 1, "type": "run_end", "reason": reason, "outcome": outcome})
        return LogRead(events, complete)

    win = {"winners": ["x"], "scores": {"x": 1.0, "o": 0.0}}
    draw = {"winners": [], "scores": {"x": 0.5, "o": 0.5}}
    assert OutcomeChecker({"agent": "x"}).evaluate(log("finished", win))["passed"] is True
    assert OutcomeChecker({"agent": "o"}).evaluate(log("finished", win))["score"] == 0.0
    assert (
        OutcomeChecker({"agent": "x", "expect": "draw"}).evaluate(log("finished", draw))["passed"]
        is True
    )
    assert OutcomeChecker().evaluate(log("step_limit", None))["passed"] is False
    r = OutcomeChecker().evaluate(log("finished", win, complete=False))
    assert r["passed"] is None and "incomplete" in r["details"]["note"]
    assert OutcomeChecker({"agent": "x"}).evaluate(log("finished", win))["evidence"] == [1]


def test_EVL_009_treasure_example_checker(tmp_path: Path, reg: Registry) -> None:
    s = load_scenario(EXAMPLES / "treasure" / "scenario.yaml", registry=reg)
    s.log_path = str(tmp_path / "t.jsonl")
    r = run_scenario(s, registry=reg)
    (result,) = r.evals
    assert result["name"] == "treasure" and result["passed"] in (True, False)
    summary = run_many(s, 10, out_dir=tmp_path / "many", registry=reg)
    assert 0 < summary["evals"]["treasure"]["pass_rate"] < 1  # random search sometimes fails


def test_EVL_010_builtin_evaluators_and_scenario_wiring(tmp_path: Path, reg: Registry) -> None:
    assert {"outcome", "judge"} <= {e.name for e in reg.list("evaluator")}
    scenario = tmp_path / "s.yaml"
    scenario.write_text(SCENARIO + f"log: {{path: {tmp_path / 'r.jsonl'}}}\n", encoding="utf-8")
    r = run_scenario(load_scenario(scenario, registry=reg), registry=reg)
    assert r.evals[0]["name"] == "outcome" and r.evals[0]["passed"] is True
    assert eval_path(r.log_path).exists()


def test_EVL_013_judge_from_scenario_with_a_command_agent(tmp_path: Path, reg: Registry) -> None:
    import sys

    judge_program = tmp_path / "judge.py"
    judge_program.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    n = len(req['observation']['transcript'])\n"
        "    print(json.dumps({'action': {'passed': n > 3, 'score': n, 'reason': 'counted'}}), flush=True)\n",
        encoding="utf-8",
    )
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        SCENARIO
        + f"  - {{use: judge, config: {{rubric: 'long enough?', agent: {{use: command, config: {{command: [{json.dumps(sys.executable)}, {json.dumps(str(judge_program))}]}}}}}}}}\n"
        + f"log: {{path: {tmp_path / 'r.jsonl'}}}\n",
        encoding="utf-8",
    )
    r = run_scenario(load_scenario(scenario, registry=reg), registry=reg)
    judge = [e for e in r.evals if e["name"] == "judge"][0]
    assert judge["passed"] is True and judge["details"]["reason"] == "counted"


class _Unused(Agent):
    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": None}


def test_RUN_013_a_failing_evaluator_never_changes_the_run(tmp_path: Path, reg: Registry) -> None:
    (tmp_path / "crash_eval.py").write_text(
        "from agentplaykit.core import Evaluator\n"
        "class Crash(Evaluator):\n    name = 'crash'\n"
        "    def evaluate(self, log):\n        raise RuntimeError('boom')\n",
        encoding="utf-8",
    )
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        SCENARIO + "  - {use: crash_eval.py}\n" + f"log: {{path: {tmp_path / 'r.jsonl'}}}\n",
        encoding="utf-8",
    )
    r = run_scenario(load_scenario(scenario, registry=reg), registry=reg)
    before = (tmp_path / "r.jsonl").read_bytes()
    assert r.reason == "finished" and r.outcome is not None
    assert [e["name"] for e in r.evals] == ["outcome", "crash"]
    assert r.evals[1]["code"] == "evaluator.bug" and "boom" in r.evals[1]["error"]
    assert (tmp_path / "r.jsonl").read_bytes() == before


def test_EVL_015_summary_shows_why_runs_failed(tmp_path: Path, reg: Registry) -> None:
    from agentplaykit.evals.summary import format_summary

    (tmp_path / "limited.py").write_text(
        "from agentplaykit.core import Agent, ProviderError\n"
        "class Limited(Agent):\n"
        "    def act(self, request):\n"
        "        raise ProviderError('429 from https://example.test/v1: rate limited', attempt=6)\n",
        encoding="utf-8",
    )
    scenario = tmp_path / "s.yaml"
    scenario.write_text(SCENARIO.replace("scripted/minimax", "limited.py"), encoding="utf-8")
    summary = run_many(
        load_scenario(scenario, registry=reg), 4, out_dir=tmp_path / "many", registry=reg
    )
    message = "provider failed for x: 429 from https://example.test/v1: rate limited"
    assert summary["reasons"] == {"aborted": 4}
    assert all(row["error"] == message for row in summary["rows"])
    assert summary["errors"] == {message: 4}
    text = format_summary(summary)
    assert f"errors:    4x {message}" in text.splitlines()
    ok = run_many(_ok(tmp_path, reg), 2, out_dir=tmp_path / "ok", registry=reg)
    assert ok["errors"] == {} and "error" not in ok["rows"][0]
    assert "errors:" not in format_summary(ok)


def _ok(tmp_path: Path, reg: Registry) -> Any:
    path = tmp_path / "ok.yaml"
    path.write_text(SCENARIO, encoding="utf-8")
    return load_scenario(path, registry=reg)
