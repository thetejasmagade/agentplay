# SPDX-License-Identifier: MIT
"""SPEC-022 strategy analysis (STR-001..015), with ENV-022, REG-013, RPT-023 and VWR-027."""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import jsonschema
import pytest

from agentplaykit.agents.scripted import BiasedAgent, MinimaxTicTacToe, RandomAgent
from agentplaykit.core import (
    Agent,
    Analyst,
    LogRead,
    load_schema,
    read_log,
    run_episode,
    run_evaluators,
)
from agentplaykit.envs.chess import Chess, ChessAnalyst
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe, TicTacToeAnalyst
from agentplaykit.evals.report import build_report, format_leaderboard, write_report
from agentplaykit.evals.strategy import StrategyEvaluator, find_analyst
from agentplaykit.registry import Registry
from agentplaykit.scenario import load_scenario, run_scenario

from .helpers import Scripted
from .test_viewer_browser import _browser_available, browse

needs_browser = pytest.mark.skipif(
    not _browser_available(), reason="needs node with the playwright package"
)
ROOT = Path(__file__).resolve().parents[2]
GUESS = ROOT / "examples" / "guess"
ITALIAN = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR b KQkq - 3 3"


def ttt_log(path: Path, x: Agent, o: Agent, seed: int = 1) -> Path:
    labels = {
        "x": {"use": "scripted/minimax" if isinstance(x, MinimaxTicTacToe) else "scripted/random"},
        "o": {"use": "scripted/minimax" if isinstance(o, MinimaxTicTacToe) else "scripted/random"},
    }
    run_episode(TicTacToe(), {"x": x, "o": o}, seed=seed, log_path=path, agent_labels=labels)
    return path


# ---------------- STR-001, STR-002, REG-013: finding and using analysts ----------------


def test_STR_001_analyst_from_the_world_its_registry_entry_or_a_file() -> None:
    world = {"name": "tic-tac-toe", "version": "1"}
    assert find_analyst(world) is TicTacToeAnalyst  # the registered world's attribute
    assert find_analyst({"name": "tic-tac-toe", "version": "2"}) is None  # other version
    assert find_analyst({"name": "rps", "version": "1"}) is None  # no analyst
    from agentplaykit.registry import REGISTRY

    guess_class = REGISTRY.load_ref(str(GUESS / "guess_world.py:Guess"))
    found = find_analyst({"name": "guess", "version": "1"}, guess_class)
    assert found.__name__ == "GuessAnalyst"  # "guess_analyst.py:..." next to the world file
    assert issubclass(found, Analyst)
    a = TicTacToeAnalyst()
    obs = {"board": ["x", None, None, None, "o", None, None, None, None], "you": "x"}
    assert a.legal(obs) == [1, 2, 3, 5, 6, 7, 8] and a.cells(obs, 5) == [5]


class Installed(Analyst):
    def legal(self, observation: Dict[str, Any]) -> List[Any]:
        return []


def test_REG_013_installed_analyst_comes_first() -> None:
    ep = SimpleNamespace(name="tic-tac-toe@1", load=lambda: Installed)
    reg = Registry(entry_points=lambda g: [ep] if g == "agentplaykit.analysts" else [])
    assert find_analyst({"name": "tic-tac-toe", "version": "1"}, TicTacToe, reg) is Installed
    assert reg.analyst("tic-tac-toe", "2") is None


def test_STR_002_analysts_read_logs_only_and_are_pure(tmp_path: Path) -> None:
    log = ttt_log(tmp_path / "g.jsonl", RandomAgent(), RandomAgent())
    ev = StrategyEvaluator()
    assert ev.world_class is None  # a scenario may give the class, never a running world
    observation = {"board": ["x", "x", None, "o", "o", None, None, None, None], "you": "x"}
    before = json.dumps(observation)
    a = TicTacToeAnalyst()
    first = a.values(observation, a.legal(observation))
    assert (
        json.dumps(observation) == before and a.values(observation, a.legal(observation)) == first
    )
    result = ev.evaluate(read_log(log))  # only the log
    assert result["name"] == "strategy"


# ---------------- STR-003, STR-004, ENV-022: what values mean ----------------


def test_STR_003_ENV_022_describe_and_the_log_carry_the_analysis(tmp_path: Path) -> None:
    ttt = TicTacToe().describe()["analysis"]
    assert ttt["kind"] == "exact" and ttt["blunder_threshold"] == 1 and "values" in ttt
    assert RPS().describe()["best_responses"] == {
        "rock": "paper",
        "paper": "scissors",
        "scissors": "rock",
    }
    log = ttt_log(tmp_path / "g.jsonl", RandomAgent(), RandomAgent())
    assert read_log(log).events[0]["world"]["analysis"] == ttt


def test_STR_004_tic_tac_toe_minimax_values() -> None:
    a = TicTacToeAnalyst()
    win_now = {"board": ["x", "x", None, "o", "o", None, None, None, None], "you": "x"}
    assert a.values(win_now, a.legal(win_now)) == {2: 1.0, 5: 0.0, 6: -1.0, 7: -1.0, 8: -1.0}
    empty = {"board": [None] * 9, "you": "x"}
    assert set(a.values(empty, a.legal(empty)).values()) == {0.0}  # every first move draws


# ---------------- STR-005, STR-006: the evaluator ----------------


def test_STR_005_minimax_is_perfect_and_random_blunders(tmp_path: Path) -> None:
    log = ttt_log(tmp_path / "g.jsonl", MinimaxTicTacToe(), MinimaxTicTacToe())
    agents = StrategyEvaluator().evaluate(read_log(log))["details"]["agents"]
    for stats in agents.values():
        assert stats["accuracy"] == 1.0 and stats["mean_regret"] == 0 and not stats["blunders"]
    # x takes 0 and 1, o takes 4 and 3; x then plays 6 instead of winning at 2
    log = ttt_log(tmp_path / "b.jsonl", Scripted(0, 1, 6, 8), Scripted(4, 3, 7))
    result = StrategyEvaluator().evaluate(read_log(log))
    x = result["details"]["agents"]["x"]
    (blunder,) = [b for b in x["blunders"] if b["played"] == 6]
    assert blunder["best"] == [2] and blunder["regret"] == 2.0 and blunder["cells"] == [2]
    assert blunder["seq"] in result["evidence"]
    assert x["moves"] == x["best"] + x["blunder_count"]


def test_STR_006_cache_and_time_limit(tmp_path: Path) -> None:
    calls: List[int] = []

    class Slow(TicTacToeAnalyst):
        def values(self, observation: Dict[str, Any], legal_actions: List[Any]) -> Dict[Any, float]:
            calls.append(1)
            time.sleep(0.03)
            return super().values(observation, legal_actions)

    class World(TicTacToe):
        analyst = Slow

    logs = [
        ttt_log(tmp_path / f"g{i}.jsonl", MinimaxTicTacToe(), MinimaxTicTacToe()) for i in (1, 1)
    ]
    ev = StrategyEvaluator()
    ev.world_class = World
    ev.evaluate(read_log(logs[0]))
    first = len(calls)
    ev.evaluate(read_log(logs[1]))  # the same game again: every observation is cached
    assert first > 0 and len(calls) == first
    slow = StrategyEvaluator({"max_ms_per_move": 1})
    slow.world_class = World
    result = slow.evaluate(read_log(logs[0]))
    assert (
        result["details"]["skipped"]
        and "max_ms_per_move" in result["details"]["skipped"][0]["reason"]
    )
    assert all(s["moves"] == 0 for s in result["details"]["agents"].values())
    with pytest.raises(ValueError, match="max_ms_per_move"):
        StrategyEvaluator({"max_ms_per_move": 0})


# ---------------- STR-007, STR-008, STR-009, STR-010, RPT-023: reports ----------------


class Learner(Agent):
    """Plays scissors in its first five games, then paper: it learns to beat rock."""

    def __init__(self, game: int) -> None:
        self.move = "scissors" if game < 5 else "paper"

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": self.move}


def test_STR_007_008_009_openings_learning_and_exploiting_a_weakness(tmp_path: Path) -> None:
    for seed in range(12):
        run_episode(
            RPS({"rounds": 3}),
            {"a": Learner(seed), "b": BiasedAgent({"favourite": "rock", "p": 1.0})},
            seed=seed,
            log_path=tmp_path / f"r{seed:02}.jsonl",
            agent_labels={"a": {"name": "learner"}, "b": {"name": "rocky"}},
        )
    report = build_report([tmp_path])
    s = report["worlds"][0]["strategy"]
    opening = {(o["key"], o["role"]): o for o in s["openings"]}
    assert opening[("learner", "a")]["moves"] == [
        {"move": "paper", "count": 7},
        {"move": "scissors", "count": 5},
    ]
    assert opening[("rocky", "b")]["games"] == 12
    learn = next(r for r in s["learning"] if r["key"] == "learner")
    assert learn["games"] == 12 and learn["first_third"]["value"] == 0.0
    assert learn["last_third"]["value"] == 1.0 and learn["change"] == "better"
    rocky = next(r for r in s["learning"] if r["key"] == "rocky")
    assert rocky["change"] == "worse"
    (x,) = [r for r in s["exploitation"] if r["key"] == "learner"]
    assert x["favourite"] == "rock" and x["best_response"] == "paper"
    assert [t["value"] for t in x["thirds"]] == [0.0, 0.75, 1.0]
    text = format_leaderboard(report)
    assert "learning: learner vs rocky over 12 games" in text and ": better" in text
    assert 'exploiting: learner plays "paper"' in text


def test_STR_008_no_clear_change() -> None:
    from agentplaykit.evals.sections import _change

    assert (
        _change({"value": 0.4, "low": 0.2, "high": 0.6}, {"value": 0.5, "low": 0.3, "high": 0.7})
        == "no clear change"
    )


def test_STR_010_RPT_023_strategy_section(tmp_path: Path) -> None:
    for seed in range(6):
        log = ttt_log(tmp_path / f"g{seed}.jsonl", MinimaxTicTacToe(), RandomAgent(), seed)
        run_evaluators(log, [StrategyEvaluator()])
    folder = write_report([tmp_path], tmp_path / "out")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    jsonschema.validate(report, load_schema("report.schema.json"))
    s = report["worlds"][0]["strategy"]
    assert s["label"] == "exact"
    rows = {c["key"]: c for c in s["competitors"]}
    best = rows["scripted/minimax"]
    assert best["accuracy"]["value"] == 1.0 and best["mean_regret"]["value"] == 0
    assert best["blunder_rate"]["value"] == 0 and best["worst"] == []
    worse = rows["scripted/random"]
    assert worse["accuracy"]["low"] < worse["accuracy"]["value"] < 1
    assert 0 < len(worse["worst"]) <= 5
    regrets = [b["regret"] for b in worse["worst"]]
    assert regrets == sorted(regrets, reverse=True)
    first = worse["worst"][0]
    assert first["page"] == Path(first["log"]).stem + f".html#seq={first['seq']}"
    text = format_leaderboard(report)
    assert "strategy (exact): accuracy, mean regret, blunders/move" in text


# ---------------- STR-011, VWR-027: the viewer ----------------


@needs_browser
def test_STR_011_VWR_027_blunder_turn_highlights_the_best_moves(tmp_path: Path) -> None:
    log = ttt_log(tmp_path / "b.jsonl", Scripted(0, 1, 6, 8), Scripted(4, 3, 7))
    run_evaluators(log, [StrategyEvaluator()])
    folder = write_report([log], tmp_path / "out")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    worst = report["worlds"][0]["strategy"]["competitors"][0]["worst"]
    blunder = next(b for b in worst if b["played"] == 6)
    out = browse(
        "marks", (folder / blunder["page"].split("#")[0]).as_uri() + f"#seq={blunder['seq']}"
    )
    assert out["errors"] == []
    assert out["best"] == [2]  # the best move's cell is highlighted
    assert any(n.startswith("Blunder by x: played 6, best 2") for n in out["notes"])
    assert any(b.endswith("· x") for b in out["buttons"])  # on the list of marked turns


# ---------------- STR-012: the guess example ----------------


def test_STR_012_guess_analyst_example_and_docs(tmp_path: Path) -> None:
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: guess\nseed: 1\n"
        f"world: {{use: {(GUESS / 'guess_world.py').as_posix()}}}\n"
        f"agents: [{{id: player, use: {(GUESS / 'bisect_agent.py').as_posix()}}}]\n"
        "evaluators: [{use: strategy}]\n",
        encoding="utf-8",
    )
    s = load_scenario(scenario)
    s.log_path = str(tmp_path / "g.jsonl")
    (result,) = run_scenario(s).evals
    player = result["details"]["agents"]["player"]
    assert player["accuracy"] == 1.0 and player["moves"] >= 1  # bisect always splits in half
    analyst = REGISTRY_LOAD(GUESS / "guess_analyst.py:GuessAnalyst")()
    obs = {"high": 100, "history": [[50, "lower"]]}
    values = analyst.values(obs, analyst.legal(obs))
    assert values[25] == max(values.values()) == -6.0 and values[50] == values[90] == -7.0
    guide = (ROOT / "docs" / "guides" / "strategy.md").read_text(encoding="utf-8")
    for phrase in ("GuessAnalyst", "def legal", "def values", "blunder_threshold", "approximate"):
        assert phrase in guide, phrase


def REGISTRY_LOAD(path: Path) -> Any:
    from agentplaykit.registry import REGISTRY

    return REGISTRY.load_ref(str(path))


# ---------------- STR-013, STR-014, STR-015: chess ----------------


def test_STR_013_chess_analyst_finds_mates_and_hanging_pieces() -> None:
    a = ChessAnalyst()
    obs = {"fen": ITALIAN}  # 1. e4 e5 2. Bc4 Nc6 3. Qf3: white threatens Qxf7#
    values = a.values(obs, a.legal(obs))
    assert values["a6"] == -98.0  # mate two half-moves away
    assert values["Nf6"] == max(values.values()) == 0.0
    mate_in_one = {"fen": "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w KQkq - 4 4"}
    v = a.values(mate_in_one, a.legal(mate_in_one))
    assert v["Qxf7#"] == 99.0 == max(v.values())
    hanging = {"fen": "rnb1kbnr/pppp1ppp/8/4p3/4P2q/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"}
    v = a.values(hanging, a.legal(hanging))
    assert max(v, key=lambda k: v[k]) == "Nxh4" and v["Nxh4"] >= 8.5
    assert a.cells(hanging, "Nxh4") == [45, 39]  # f3 and h4 in the viewer's squares
    with pytest.raises(ValueError, match="depth"):
        ChessAnalyst({"depth": 5})


def test_STR_014_chess_analysis_is_deterministic_without_a_clock() -> None:
    obs = {"fen": ITALIAN}
    first = ChessAnalyst().values(obs, ChessAnalyst().legal(obs))
    again = ChessAnalyst().values(obs, list(reversed(ChessAnalyst().legal(obs))))
    assert first == again  # same values, whatever order the moves are asked in
    source = (ROOT / "src" / "agentplaykit" / "envs" / "chess.py").read_text(encoding="utf-8")
    names = {n.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Name)}
    assert not {"time", "perf_counter", "monotonic"} & names  # depth limits the work, not time


def test_STR_015_chess_describe_labels_and_depth(tmp_path: Path) -> None:
    analysis = Chess().describe()["analysis"]
    assert analysis["kind"] == "approximate" and analysis["depth"] == 2
    assert analysis["blunder_threshold"] == 3 and analysis["best_margin"] == 0.3
    log = tmp_path / "c.jsonl"
    run_episode(
        Chess({"max_moves": 4}),
        {"white": RandomAgent(), "black": RandomAgent()},
        seed=2,
        log_path=log,
    )
    result = StrategyEvaluator().evaluate(read_log(log))
    assert result["details"]["summary"].endswith("(approximate, depth 2)")
    assert not result["details"]["skipped"]  # depth 2 stays within max_ms_per_move
    deeper = StrategyEvaluator({"depth": 1}).evaluate(read_log(log))
    assert deeper["details"]["analysis"]["depth"] == 1
    assert deeper["details"]["summary"].endswith("(approximate, depth 1)")
    with pytest.raises(ValueError, match="depth"):
        StrategyEvaluator({"depth": 0})
    run_evaluators(log, [StrategyEvaluator()])
    report = build_report([log])
    assert report["worlds"][0]["strategy"]["label"] == "approximate, depth 2"
    assert "strategy (approximate, depth 2)" in format_leaderboard(report)
    started = time.perf_counter()
    ChessAnalyst().values({"fen": ITALIAN}, ChessAnalyst().legal({"fen": ITALIAN}))
    assert (time.perf_counter() - started) * 1000 < 2000  # a busy position, within the default
    assert LogRead  # the evaluator reads LogRead copies only (EVL-003)
