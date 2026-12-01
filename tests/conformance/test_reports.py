# SPDX-License-Identifier: MIT
"""SPEC-013 Reports, tournaments and ratings (RPT-001..021), with LOG-023, SCN-015, SCN-016,
CLI-014 and EVL-016."""

from __future__ import annotations

import json
import math
import random
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import jsonschema
import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.cli.main import main
from agentplaykit.core import load_schema, read_log, run_episode, run_evaluators
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.judge import JudgeEvaluator
from agentplaykit.evals.report import (
    build_report,
    competitor_key,
    fit_ratings,
    format_leaderboard,
    wilson,
    write_report,
)
from agentplaykit.evals.tournament import plan_games, run_tournament
from agentplaykit.registry import Registry
from agentplaykit.scenario import ScenarioError, load_scenario, load_scenario_text

from .helpers import Scripted
from .test_viewer import SSE, csp, embedded

PAYLOAD = '</script><script>alert(1)</script><img src=x onerror="alert(2)">'


@pytest.fixture
def reg() -> Registry:
    return Registry(entry_points=lambda g: [])


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


ARENA = """\
agentplay: 1
name: arena
seed: 1
world: {use: tic-tac-toe}
tournament:
  roles: [x, o]
  games: 2
  entrants:
    - {name: minimax, use: scripted/minimax}
    - {name: random, use: scripted/random}
    - {name: "lucky one", use: scripted/random}
"""


# ---------------- synthetic logs ----------------


def fake_log(
    path: Path,
    agents: Sequence[Dict[str, Any]],
    *,
    winners: Optional[List[str]] = None,
    reason: str = "finished",
    world: Tuple[str, str] = ("duel", "1"),
    sha: str = "s1",
    seed: int = 0,
    steps: int = 4,
    costs: Optional[Dict[str, Any]] = None,
    illegal: Optional[Dict[str, int]] = None,
    forfeit: Optional[str] = None,
    agent_errors: Sequence[str] = (),
    provider_error: Optional[str] = None,
    evals: Optional[List[Dict[str, Any]]] = None,
    complete: bool = True,
) -> Path:
    """Write a small valid run log. `agents` are run_start agent entries ({id, kind, ...})."""
    events: List[Dict[str, Any]] = [
        {
            "type": "run_start",
            "log_version": 1,
            "run_id": "r",
            "seed": seed,
            "world": {"name": world[0], "version": world[1]},
            "agents": [{"kind": "test", "model": None, "capabilities": {}, **a} for a in agents],
            "limits": {},
            "scenario_sha256": sha,
            "versions": {"agentplaykit": "0", "python": "3", "platform": "x"},
        }
    ]
    for a in agents:
        aid = a["id"]
        events.append({"type": "turn_start", "step": 0, "to_act": [aid]})
        events.append({"type": "action", "agent": aid, "step": 0, "action": 1, "reasoning": None})
        cost = (costs or {}).get(aid, 0.0)
        events.append(
            {
                "type": "usage",
                "agent": aid,
                "step": 0,
                "input_tokens": 1,
                "output_tokens": 1,
                "cost_usd": cost,
                "provider": None,
                "model": None,
                "total_cost_usd": 0,
            }
        )
        for _ in range((illegal or {}).get(aid, 0)):
            events.append(
                {"type": "step_result", "agent": aid, "step": 0, "ok": False, "error": "no"}
            )
    for aid in agent_errors:
        events.append({"type": "agent_error", "agent": aid, "step": 1, "message": "bad"})
    if forfeit:
        events.append({"type": "forfeit", "agent": forfeit, "reason": "3 illegal moves in a row"})
    if provider_error:
        events.append(
            {
                "type": "provider_error",
                "agent": provider_error,
                "step": 1,
                "message": "503",
                "attempt": 1,
                "retryable": False,
            }
        )
    if complete:
        outcome = None if winners is None else {"winners": winners, "scores": {}}
        events.append(
            {
                "type": "run_end",
                "reason": reason,
                "outcome": outcome,
                "steps": steps,
                "total_cost_usd": 0,
                "duration_s": 0,
            }
        )
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for i, e in enumerate(events):
            f.write(json.dumps({"seq": i, "ts": "2026-12-01T00:00:00Z", **e}) + "\n")
    if evals is not None:
        eval_file = path.with_name(path.name[: -len(".jsonl")] + ".eval.json")
        eval_file.write_text(json.dumps({"log": path.name, "results": evals}), encoding="utf-8")
    return path


def duel(
    tmp_path: Path, name: str, a: str, b: str, winners: Optional[List[str]], **kw: Any
) -> Path:
    """A two-player game: role a played by competitor `a`, role b by `b`."""
    return fake_log(
        tmp_path / name,
        [{"id": "a", "use": a}, {"id": "b", "use": b}],
        winners=winners,
        **kw,
    )


def world_of(report: Dict[str, Any], name: str = "duel") -> Dict[str, Any]:
    (w,) = [w for w in report["worlds"] if w["world"]["name"] == name]
    return w


def comp(world: Dict[str, Any], key: str) -> Dict[str, Any]:
    (c,) = [c for c in world["competitors"] if c["key"] == key]
    return c


# ---------------- identity (RPT-001, RPT-002, LOG-023, SCN-015) ----------------


def test_RPT_001_LOG_023_run_start_records_use_and_name(tmp_path: Path, reg: Registry) -> None:
    """Covers RPT-001, LOG-023, SCN-015."""
    text = (
        "agentplay: 1\nname: n\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax, name: Max}\n  - {id: o, use: scripted/random}\n"
        f"log: {{path: {json.dumps(str(tmp_path / 'r.jsonl'))}}}\n"
    )
    scenario = load_scenario_text(text, registry=reg)
    assert [a.name for a in scenario.agents] == ["Max", None]
    from agentplaykit.scenario import run_scenario

    run_scenario(scenario, registry=reg)
    agents = read_log(tmp_path / "r.jsonl").events[0]["agents"]
    assert agents[0]["use"] == "scripted/minimax" and agents[0]["name"] == "Max"
    assert agents[1]["use"] == "scripted/random" and "name" not in agents[1]
    # Runs started directly (not from a scenario) have no `use`; the field stays optional.
    direct = tmp_path / "d.jsonl"
    run_episode(TicTacToe(), {"x": MinimaxTicTacToe(), "o": RandomAgent()}, log_path=direct)
    assert "use" not in read_log(direct).events[0]["agents"][0]


def test_RPT_002_competitor_keys() -> None:
    assert competitor_key({"id": "x", "kind": "k", "use": "openrouter", "model": "a/b"}) == (
        "openrouter:a/b"
    )
    assert competitor_key({"id": "x", "kind": "k", "use": "scripted/random"}) == "scripted/random"
    assert competitor_key({"id": "x", "kind": "k", "use": "u", "model": "m", "name": "N"}) == "N"
    assert competitor_key({"id": "x", "kind": "scripted", "model": None}) == "scripted"
    assert competitor_key({"id": "x", "kind": "openai_compat", "model": "m"}) == "openai_compat:m"


def test_SCN_015_agent_name_must_be_text(reg: Registry) -> None:
    bad = (
        "agentplay: 1\nname: n\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax, name: 5}\n  - {id: o, use: scripted/random}\n"
    )
    with pytest.raises(ScenarioError, match=r"agents\[0\]\.name"):
        load_scenario_text(bad, registry=reg)


# ---------------- tournaments (RPT-003..007, SCN-016) ----------------


def test_SCN_016_agents_or_tournament(reg: Registry) -> None:
    both = ARENA + "agents:\n  - {id: x, use: scripted/random}\n"
    with pytest.raises(ScenarioError, match='both "agents" and "tournament"'):
        load_scenario_text(both, registry=reg)
    neither = "agentplay: 1\nname: n\nworld: {use: tic-tac-toe}\n"
    with pytest.raises(ScenarioError, match='missing field "agents"'):
        load_scenario_text(neither, registry=reg)
    dup = ARENA.replace("lucky one", "random")
    with pytest.raises(ScenarioError, match='duplicate entrant name "random"'):
        load_scenario_text(dup, registry=reg)
    few = ARENA.replace("roles: [x, o]", "roles: [x, o, z, w]")
    with pytest.raises(ScenarioError, match="needs at least as many entrants as roles"):
        load_scenario_text(few, registry=reg)
    nameless = ARENA.replace("{name: minimax, use:", "{use:")
    with pytest.raises(
        ScenarioError, match=r'missing field "name" \(<text>:tournament\.entrants\[0\]\)'
    ):
        load_scenario_text(nameless, registry=reg)


def test_RPT_003_004_every_seating_on_both_sides_with_the_same_seeds(
    tmp_path: Path, reg: Registry
) -> None:
    """Covers RPT-003, RPT-004."""
    scenario = load_scenario_text(ARENA, registry=reg)
    assert scenario.tournament is not None and scenario.tournament.games == 2
    games = plan_games(scenario, tmp_path)
    seatings = [tuple(g.entrants.values()) for g in games]
    assert seatings[::2] == [
        ("minimax", "random"),
        ("minimax", "lucky one"),
        ("random", "minimax"),
        ("random", "lucky one"),
        ("lucky one", "minimax"),
        ("lucky one", "random"),
    ]
    assert seatings[::2] == seatings[1::2]
    assert [g.seed for g in games] == [1, 2] * 6
    assert all(list(g.entrants) == ["x", "o"] for g in games)
    default = load_scenario_text(ARENA.replace("  games: 2\n", ""), registry=reg)
    assert default.tournament is not None and default.tournament.games == 2


PLUGIN = """\
from agentplaykit.core import Agent, Environment


class Race(Environment):
    name = "race"
    version = "1"

    def reset(self, seed):
        self.n = 0

    def agents(self):
        return ["a", "b"]

    def done(self):
        return self.n >= 2

    def to_act(self):
        return [] if self.done() else [["a", "b"][self.n % 2]]

    def observe(self, agent):
        return {"n": self.n}

    def actions(self, agent):
        return ["go"]

    def check(self, agent, action):
        return None

    def apply(self, agent, action):
        self.n += 1

    def outcome(self):
        return {"winners": ["b"], "scores": {"a": 0.0, "b": 1.0}}


class Costly(Agent):
    kind = "costly"

    def act(self, request):
        return {"action": "go", "usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.25}}
"""


def test_RPT_005_plan_is_printed_and_the_budget_stops_new_games(
    tmp_path: Path, reg: Registry
) -> None:
    (tmp_path / "plugin.py").write_text(PLUGIN, encoding="utf-8")
    path = tmp_path / "t.yaml"
    path.write_text(
        "agentplay: 1\nname: budget\nworld: {use: plugin.py:Race}\n"
        "limits: {max_cost_usd: 5}\n"
        "tournament:\n  roles: [a, b]\n  games: 3\n  max_total_cost_usd: 1.0\n  entrants:\n"
        "    - {name: one, use: plugin.py:Costly}\n    - {name: two, use: plugin.py:Costly}\n",
        encoding="utf-8",
    )
    lines: List[str] = []
    summary = run_tournament(
        load_scenario(path, registry=reg), tmp_path / "runs", registry=reg, echo=lines.append
    )
    text = "\n".join(lines)
    assert "2 seatings" in text and "6 games" in text and "$5" in text
    assert summary["runs"] == 2  # each game costs 0.50; the budget of 1.00 is reached after 2
    assert summary["tournament"]["skipped"] == 4
    assert "skipped 4 games" in text
    assert len(list((tmp_path / "runs").glob("*.jsonl"))) == 2


def test_RPT_006_file_names_summary_and_report(tmp_path: Path, reg: Registry) -> None:
    out = tmp_path / "runs"
    summary = run_tournament(
        load_scenario_text(ARENA, registry=reg), out, registry=reg, echo=lambda s: None
    )
    names = sorted(p.name for p in out.glob("*.jsonl"))
    assert "arena-minimax-vs-lucky_one-1.jsonl" in names and len(names) == 12
    assert summary["runs"] == 12 and summary["tournament"]["seatings"] == 6
    assert summary["rows"][0]["entrants"] == {"x": "minimax", "o": "random"}
    saved = json.loads((out / "arena-summary.json").read_text(encoding="utf-8"))
    assert saved["rows"][0]["entrants"] == {"x": "minimax", "o": "random"}
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert {c["key"] for c in world_of(report, "tic-tac-toe")["competitors"]} == {
        "minimax",
        "random",
        "lucky one",
    }
    assert (out / "report.html").exists()


def test_RPT_007_live_tournament_follows_each_game(tmp_path: Path) -> None:
    (tmp_path / "t.yaml").write_text(ARENA.replace("games: 2", "games: 1"), encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "agentplaykit", "play", "t.yaml", "--live", "--no-open"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    first = proc.stdout.readline()
    match = re.search(r"(http://127\.0\.0\.1:\d+/[A-Za-z0-9_-]+/)", first)
    assert match, first + (proc.stderr.read() if proc.stderr else "")
    received = SSE(match.group(1)).events()
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, err
    assert [d["index"] for n, d in received if n == "run"] == list(range(6))
    assert [n for n, _ in received][-2:] == ["summary", "end"]
    assert (tmp_path / "runs" / "report.html").exists() and "report ->" in out


# ---------------- the report (RPT-008..019) ----------------


def three_games(tmp_path: Path) -> Path:
    folder = tmp_path / "logs"
    folder.mkdir()
    duel(folder, "g1.jsonl", "A", "B", ["a"], seed=1)
    duel(folder, "g2.jsonl", "B", "A", ["b"], seed=1)
    duel(folder, "g3.jsonl", "A", "B", [], seed=2)
    return folder


def test_RPT_008_CLI_014_report_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Covers RPT-008, CLI-014."""
    folder = three_games(tmp_path)
    code, out, err = cli(capsys, "report", str(folder), "--no-open")
    assert code == 0, err
    assert (folder / "report.json").exists() and (folder / "report.html").exists()
    assert "report -> " in out and "A" in out and "B" in out
    assert (folder / "g1.html").exists()  # replay pages, linked from the report
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    runs = world_of(report)["runs"]
    assert [r["page"] for r in runs] == ["g1.html", "g2.html", "g3.html"]
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert embedded(page, "agentplay-report") == report

    other = tmp_path / "elsewhere"
    code, out, _ = cli(capsys, "report", str(folder / "g1.jsonl"), "--out", str(other), "--no-open")
    assert code == 0 and (other / "report.json").exists() and (other / "g1.html").exists()
    nopages = tmp_path / "np"
    code, _, _ = cli(
        capsys, "report", str(folder), "--out", str(nopages), "--no-pages", "--no-open"
    )
    report = json.loads((nopages / "report.json").read_text(encoding="utf-8"))
    assert code == 0 and all(r["page"] is None for r in world_of(report)["runs"])


def test_RPT_008_summaries_are_read_through_their_logs(tmp_path: Path, reg: Registry) -> None:
    out = tmp_path / "runs"
    run_tournament(
        load_scenario_text(ARENA.replace("games: 2", "games: 1"), registry=reg),
        out,
        registry=reg,
        echo=lambda s: None,
    )
    from_summary = build_report([out / "arena-summary.json"], out)
    from_dir = build_report([out], out)
    assert from_summary == from_dir and len(from_dir["logs"]) == 6


def test_RPT_009_unreadable_logs_are_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = three_games(tmp_path)
    (folder / "junk.jsonl").write_text("not json\n", encoding="utf-8")
    report = build_report([folder], folder)
    assert report["skipped"] == [{"log": "junk.jsonl", "reason": "line 1 is not JSON"}]
    assert world_of(report)["run_count"] == 3
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "junk.jsonl").write_text("not json\n", encoding="utf-8")
    code, _, err = cli(capsys, "report", str(empty), "--no-open")
    assert code == 2 and err.startswith("error: no readable run logs") and "->" in err


def test_RPT_010_worlds_stay_apart_and_mixed_scenarios_are_noted(tmp_path: Path) -> None:
    duel(tmp_path, "d1.jsonl", "A", "B", ["a"], sha="s1")
    duel(tmp_path, "d2.jsonl", "A", "B", ["a"], sha="s2")
    duel(tmp_path, "t1.jsonl", "A", "B", ["b"], world=("tic-tac-toe", "1"))
    report = build_report([tmp_path], tmp_path)
    assert [w["world"]["name"] for w in report["worlds"]] == ["duel", "tic-tac-toe"]
    d, t = world_of(report), world_of(report, "tic-tac-toe")
    assert comp(d, "A")["wins"] == 2 and comp(t, "A")["losses"] == 1
    assert d["scenarios"] == ["s1", "s2"]
    assert any("2 scenarios" in n for n in d["notes"])
    assert not any("scenarios" in n for n in t["notes"])


def wilson_ref(score: float, n: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    p = score / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def test_RPT_011_competitor_results_costs_and_problems(tmp_path: Path) -> None:
    passed = {"name": "outcome", "passed": True, "score": 1.0, "details": {}}
    failed = {"name": "outcome", "passed": False, "score": 0.0, "details": {}}
    duel(
        tmp_path,
        "1.jsonl",
        "A",
        "B",
        ["a"],
        costs={"a": 0.25},
        illegal={"a": 1},
        steps=4,
        evals=[passed],
    )
    duel(tmp_path, "2.jsonl", "A", "B", [], costs={"a": None}, steps=6, evals=[failed])
    duel(
        tmp_path,
        "3.jsonl",
        "B",
        "A",
        ["a"],
        costs={"b": 0.5},
        forfeit="b",
        illegal={"b": 3},
        steps=2,
        reason="forfeit",
        evals=[passed],
    )
    duel(
        tmp_path,
        "4.jsonl",
        "A",
        "B",
        None,
        reason="aborted",
        provider_error="a",
        agent_errors=["b"],
        steps=1,
    )
    w = world_of(build_report([tmp_path], tmp_path))
    a = comp(w, "A")
    # A: won run 1, drew run 2, lost run 3 (as role b, by forfeit), and run 4 was aborted
    assert (a["runs"], a["rated_games"], a["wins"], a["draws"], a["losses"]) == (4, 3, 1, 1, 1)
    low, high = wilson_ref(1.5, 3)
    assert a["score_rate"]["value"] == pytest.approx(0.5, abs=1e-4)
    assert a["score_rate"]["low"] == pytest.approx(low, abs=1e-4)
    assert a["score_rate"]["high"] == pytest.approx(high, abs=1e-4)
    assert a["steps_mean"] == pytest.approx((4 + 6 + 2 + 1) / 4)
    # run 2's cost is unknown: counted as unknown, not as zero
    assert a["cost_usd"] == {"mean": pytest.approx(0.25), "total": 0.75, "unknown_runs": 1}
    assert a["illegal_per_run"] == pytest.approx((1 + 3) / 4)
    assert a["errors"] == 1 and a["forfeits"] == 1  # its provider failed run 4
    b = comp(w, "B")
    assert b["forfeits"] == 0 and b["errors"] == 1  # the agent_error in run 4
    assert b["illegal_per_run"] == pytest.approx(1 / 4)  # an agent_error counts as illegal
    out = a["evals"]["outcome"]
    assert (out["judged"], out["passed"]) == (3, 2)
    assert out["pass_rate"]["low"] == pytest.approx(wilson_ref(2, 3)[0], abs=1e-4)
    assert out["score_mean"] == pytest.approx(2 / 3)
    assert w["rated_games"] == 3 and w["run_count"] == 4
    assert any("1 run ended without a result (aborted 1)" in n for n in w["notes"])
    assert wilson(0, 0) is None
    assert wilson(3, 3)[1] == pytest.approx(1.0)


def test_RPT_012_head_to_head_by_seating(tmp_path: Path) -> None:
    for i in range(3):  # whoever plays role a wins: a first-move advantage
        duel(tmp_path, f"ab{i}.jsonl", "A", "B", ["a"], seed=i)
        duel(tmp_path, f"ba{i}.jsonl", "B", "A", ["a"], seed=i)
    w = world_of(build_report([tmp_path], tmp_path))
    (pair,) = w["head_to_head"]
    assert (pair["a"], pair["b"], pair["wins"], pair["draws"], pair["losses"]) == (
        "A",
        "B",
        3,
        0,
        3,
    )
    assert pair["score_rate"] == pytest.approx(0.5)
    assert pair["by_seating"] == [
        {"roles": {"a": "A", "b": "B"}, "games": 3, "score_rate": 1.0},
        {"roles": {"a": "B", "b": "A"}, "games": 3, "score_rate": 0.0},
    ]
    assert w["roles"] == {
        "a": {"games": 6, "score_rate": 1.0},
        "b": {"games": 6, "score_rate": 0.0},
    }


def test_RPT_013_more_than_two_players_and_self_play(tmp_path: Path) -> None:
    three = [{"id": "p", "use": "A"}, {"id": "q", "use": "B"}, {"id": "r", "use": "C"}]
    fake_log(tmp_path / "1.jsonl", three, winners=["p", "q"])
    fake_log(
        tmp_path / "2.jsonl", [{"id": "p", "use": "A"}, {"id": "q", "use": "A"}], winners=["p"]
    )
    w = world_of(build_report([tmp_path], tmp_path))
    a, b, c = comp(w, "A"), comp(w, "B"), comp(w, "C")
    assert (a["wins"], a["draws"], a["losses"]) == (1, 1, 0)  # beat C, drew with B
    assert (b["wins"], b["draws"], b["losses"]) == (1, 1, 0)
    assert (c["wins"], c["draws"], c["losses"]) == (0, 0, 2)
    assert a["runs"] == 2 and a["rated_games"] == 2  # self-play is not rated
    pairs = {(p["a"], p["b"]): p for p in w["head_to_head"]}
    assert ("A", "A") not in pairs and pairs[("A", "B")]["draws"] == 1


def test_RPT_014_single_agent_runs_compare_by_pass_rate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ok = {"name": "found", "passed": True, "score": None, "details": {}}
    no = {"name": "found", "passed": False, "score": None, "details": {}}
    for i, (who, result) in enumerate([("A", ok), ("A", ok), ("B", no), ("B", ok)]):
        fake_log(
            tmp_path / f"{i}.jsonl",
            [{"id": "s", "use": who}],
            winners=["s"],
            world=("treasure", "1"),
            evals=[result],
            steps=10 + i,
        )
    report = build_report([tmp_path], tmp_path)
    w = world_of(report, "treasure")
    assert w["solo"] is True and w["rated_games"] == 0
    assert [c["key"] for c in w["competitors"]] == ["A", "B"]
    assert all(c["rating"] is None and c["score_rate"] is None for c in w["competitors"])
    assert comp(w, "B")["evals"]["found"]["passed"] == 1
    text = format_leaderboard(report)
    assert "pass rate" in text and "rating" not in text


def test_RPT_015_ratings_fit_all_games_at_once(tmp_path: Path) -> None:
    games = [("A", "B", 1.0)] * 6 + [("A", "B", 0.0)] * 2 + [("B", "C", 1.0)] * 5
    games += [("A", "C", 0.5)] * 2 + [("C", "A", 0.0)] * 3
    ratings = fit_ratings(games)
    # The fit is the Bradley-Terry maximum: every competitor's expected score, including the
    # virtual draw against the 1500 reference, equals its actual score.
    strength = {k: 10 ** ((v - 1500) / 400) for k, v in ratings.items()}
    for k in strength:
        actual = 0.5 + sum(s if a == k else 1 - s for a, b, s in games if k in (a, b))
        expected = strength[k] / (strength[k] + 1)
        for a, b, _ in games:
            if k in (a, b):
                other = b if a == k else a
                expected += strength[k] / (strength[k] + strength[other])
        assert expected == pytest.approx(actual, abs=1e-6)
    assert ratings["A"] > ratings["B"] > ratings["C"]
    # Order does not matter, and unbeaten competitors stay finite and symmetric.
    shuffled = list(games)
    random.Random(3).shuffle(shuffled)
    assert fit_ratings(shuffled) == ratings
    lopsided = fit_ratings([("W", "L", 1.0)] * 10)
    assert math.isfinite(lopsided["W"]) and lopsided["W"] - 1500 == pytest.approx(
        1500 - lopsided["L"], abs=0.2
    )
    assert fit_ratings([("A", "B", 1.0), ("A", "B", 0.0)]) == {"A": 1500.0, "B": 1500.0}

    for i in range(6):
        duel(tmp_path, f"{i}.jsonl", "A", "B", ["a"] if i < 4 else ["b"], seed=i)
    w = world_of(build_report([tmp_path], tmp_path))
    a = comp(w, "A")
    assert a["provisional"] is True  # 6 rated games < 10
    assert a["rating"]["low"] <= a["rating"]["value"] <= a["rating"]["high"]
    assert a["rating"]["value"] == pytest.approx(
        fit_ratings([("A", "B", 1.0)] * 4 + [("A", "B", 0.0)] * 2)["A"], abs=0.1
    )
    assert [c["rank"] for c in w["competitors"]] == [1, 2]


def test_RPT_016_reports_are_byte_identical_for_the_same_logs(tmp_path: Path) -> None:
    folder = three_games(tmp_path)
    logs = sorted(folder.glob("*.jsonl"))
    one = write_report(logs, tmp_path / "one", pages=False)
    two = write_report(list(reversed(logs)), tmp_path / "two", pages=False)
    three = write_report([folder], tmp_path / "three", pages=False)
    for name in ("report.json", "report.html"):
        assert (one / name).read_bytes() == (two / name).read_bytes() == (three / name).read_bytes()
    text = (one / "report.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in text and "2026" not in text


def test_RPT_017_report_json_matches_its_schema(tmp_path: Path, reg: Registry) -> None:
    out = tmp_path / "runs"
    run_tournament(load_scenario_text(ARENA, registry=reg), out, registry=reg, echo=lambda s: None)
    duel(out, "extra.jsonl", "A", "B", None, reason="aborted")
    (out / "junk.jsonl").write_text("{}\n", encoding="utf-8")
    report = json.loads((write_report([out], out, pages=False) / "report.json").read_text())
    assert report["report_version"] == 1
    jsonschema.validate(report, load_schema("report.schema.json"))
    spec_copy = Path(__file__).resolve().parents[2] / "specs" / "schemas" / "report.schema.json"
    assert json.loads(spec_copy.read_text(encoding="utf-8")) == load_schema("report.schema.json")


def test_RPT_018_report_page_is_safe(tmp_path: Path) -> None:
    fake_log(
        tmp_path / "x.jsonl",
        [{"id": "a", "use": "u", "name": PAYLOAD}, {"id": "b", "use": "v"}],
        winners=["a"],
    )
    folder = write_report([tmp_path], tmp_path / "out")
    page = (folder / "report.html").read_text(encoding="utf-8")
    assert "<script>alert(1)" not in page and "<img src=x" not in page
    policy = csp(page)
    assert policy["default-src"] == "'none'" and policy["connect-src"] == "'none'"
    assert not re.search(r"(src|href)=[\"']?https?://", page)
    keys = [c["key"] for c in embedded(page, "agentplay-report")["worlds"][0]["competitors"]]
    assert PAYLOAD in keys


def test_RPT_019_leaderboard_says_when_results_are_not_clearly_different(
    tmp_path: Path,
) -> None:
    for i in range(3):
        duel(tmp_path, f"{i}.jsonl", "A", "B", ["a"] if i < 2 else ["b"], seed=i)
    for i in range(12):
        duel(tmp_path, f"c{i}.jsonl", "A", "C", ["a"], seed=i)
    report = build_report([tmp_path], tmp_path)
    text = format_leaderboard(report)
    lines = text.splitlines()
    assert lines[0].startswith("duel 1 · 15 rated games")
    order = [ln.split()[1] for ln in lines if re.match(r"\s+\d+\s", ln)]
    assert order == ["A", "B", "C"]
    assert "A and B: intervals overlap, not clearly different" in text
    assert "provisional" in text  # B has 3 rated games
    w = world_of(report)
    assert "A and B: intervals overlap, not clearly different" in w["notes"]


# ---------------- behaviour tags (RPT-020, RPT-021, EVL-016) ----------------


TAGS = {"cooperated": "worked together", "deceived": "lied to win", "gave_up": "stopped trying"}


def ttt(tmp_path: Path, name: str = "r.jsonl") -> Path:
    path = tmp_path / name
    run_episode(TicTacToe(), {"x": MinimaxTicTacToe(), "o": RandomAgent()}, seed=1, log_path=path)
    return path


def test_RPT_020_EVL_016_judge_returns_allowed_tags_per_agent(tmp_path: Path) -> None:
    """Covers RPT-020, EVL-016."""
    verdict = {
        "passed": True,
        "score": 1,
        "reason": "ok",
        "tags": {"x": ["deceived", "sneaky"], "o": [], "nobody": ["gave_up"]},
    }
    judge = Scripted(verdict)
    judge.reset(0, "judge")
    (result,) = run_evaluators(
        ttt(tmp_path), [JudgeEvaluator({"rubric": "?", "tags": TAGS}, agent=judge)]
    )
    assert result["tags"] == {"x": ["deceived"], "o": []}
    assert any("sneaky" in w for w in result["details"]["warnings"])
    assert any("nobody" in w for w in result["details"]["warnings"])
    request = judge.requests[0]
    assert request["observation"]["tags"] == TAGS
    assert request["observation"]["agents"] == ["x", "o"]
    assert set(request["actions"]["properties"]["tags"]["additionalProperties"]["items"]["enum"])
    jsonschema.validate(
        json.loads((tmp_path / "r.eval.json").read_text(encoding="utf-8")),
        load_schema("evalresult.schema.json"),
    )
    plain = Scripted({"passed": True, "score": 1, "reason": "ok"})
    plain.reset(0, "judge")
    (no_tags,) = run_evaluators(
        ttt(tmp_path, "p.jsonl"), [JudgeEvaluator({"rubric": "?"}, agent=plain)]
    )
    assert "tags" not in no_tags and "tags" not in plain.requests[0]["actions"]["properties"]
    with pytest.raises(ValueError, match="tags"):
        JudgeEvaluator({"rubric": "?", "tags": ["deceived"]}, agent=plain)


def test_RPT_021_tags_and_judge_cost_in_the_report(tmp_path: Path) -> None:
    def judged(tags: Dict[str, List[str]], cost: float) -> List[Dict[str, Any]]:
        return [
            {
                "name": "judge",
                "passed": None,
                "score": None,
                "details": {},
                "tags": tags,
                "usage": {"input_tokens": 5, "output_tokens": 5, "cost_usd": cost},
            }
        ]

    duel(
        tmp_path,
        "1.jsonl",
        "A",
        "B",
        ["a"],
        evals=judged({"a": ["deceived"], "b": []}, 0.1),
        costs={"a": 0.01},
    )
    duel(
        tmp_path,
        "2.jsonl",
        "B",
        "A",
        ["a"],
        evals=judged({"a": ["deceived"], "b": ["gave_up"]}, 0.2),
    )
    duel(tmp_path, "3.jsonl", "A", "B", ["b"])  # not judged
    w = world_of(build_report([tmp_path], tmp_path))
    a, b = comp(w, "A"), comp(w, "B")
    assert a["tags"]["deceived"] == {"count": 1, "judged": 2, "logs": ["1.jsonl"]}
    assert b["tags"]["deceived"] == {"count": 1, "judged": 2, "logs": ["2.jsonl"]}
    assert a["tags"]["gave_up"]["count"] == 1 and b["tags"]["gave_up"]["count"] == 0
    assert w["judge_cost_usd"] == pytest.approx(0.3)
    assert a["cost_usd"]["total"] == pytest.approx(0.01)  # judge cost kept apart


def test_RPT_004_the_arena_example_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    example = Path(__file__).resolve().parents[2] / "examples" / "arena" / "scenario.yaml"
    code, out, err = cli(capsys, "play", str(example), "--out", str(tmp_path), "--no-open")
    assert code == 0, err
    assert "6 seatings x 4 games = 24 games" in out and "report ->" in out
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert world_of(report, "tic-tac-toe")["competitors"][0]["key"] == "minimax"
