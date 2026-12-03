# SPDX-License-Identifier: MIT
"""SPEC-026: scripted chess opponents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.scripted import ChessOpponent, RandomAgent
from agentplaykit.core import Agent, AgentError, run_episode
from agentplaykit.envs.chess import Chess, ChessAnalyst, near_best
from agentplaykit.evals.report import competitor_key
from agentplaykit.registry import REGISTRY

ITALIAN = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR b KQkq - 3 3"
MATE_IN_TWO = [  # level 3 sees three half-moves ahead; level 2 does not
    "7k/8/8/8/8/8/R7/1R4K1 w - - 0 1",  # Ra7 (or Rb7), then mate on the back rank
    "r5k1/5ppp/8/8/8/8/1Q3PPP/1R4K1 w - - 0 1",  # Qb8+ Rxb8, Rxb8#
]


def request(fen: str) -> Dict[str, Any]:
    analyst = ChessAnalyst()
    return {
        "agent_id": "black",
        "step": 0,
        "observation": {"fen": fen},
        "actions": analyst.legal({"fen": fen}),
        "inbox": [],
        "notes": [],
        "limits": {},
        "last_error": None,
    }


def events(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def game(white: Agent, black: Agent, seed: int, tmp_path: Path, moves: int = 40) -> Path:
    log = tmp_path / f"g{seed}-{id(white)}.jsonl"
    world = Chess({"max_moves": moves, "at_limit": "material", "talk": True})
    run_episode(world, {"white": white, "black": black}, seed=seed, log_path=log)
    return log


def score(make_hi: Any, make_lo: Any, seeds: range, tmp_path: Path, moves: int) -> float:
    total = 0.0
    for seed in seeds:
        total += events(game(make_hi(), make_lo(), seed, tmp_path, moves))[-1]["outcome"]["scores"][
            "white"
        ]
        total += events(game(make_lo(), make_hi(), seed, tmp_path, moves))[-1]["outcome"]["scores"][
            "black"
        ]
    return total / (2 * len(seeds))


def test_OPP_001_config_and_wrong_world() -> None:
    entry = REGISTRY.find("agent", "scripted/chess")
    assert entry is not None and REGISTRY.load(entry) is ChessOpponent
    assert ChessOpponent().level == 1 and ChessOpponent().margin == 0.3
    for bad in (0, 4, "2", True, 1.5):
        with pytest.raises(ConfigError, match='"level" must be 1, 2 or 3'):
            ChessOpponent({"level": bad})
    for bad in (-0.1, 2.5, "x", False):
        with pytest.raises(ConfigError, match='"margin"'):
            ChessOpponent({"margin": bad})
    tic_tac_toe = {"observation": {"board": [None] * 9}, "actions": list(range(9))}
    with pytest.raises(AgentError, match='plays only the "chess" world'):
        ChessOpponent().act(tic_tac_toe)


def test_OPP_002_near_best_moves_seeded(tmp_path: Path) -> None:
    for level in (1, 2):
        opponent = ChessOpponent({"level": level, "margin": 0.3})
        values = ChessAnalyst({"depth": level}).values(
            {"fen": ITALIAN}, ChessAnalyst().legal({"fen": ITALIAN})
        )
        best = max(values.values())
        near = {a for a, v in values.items() if v >= best - 0.3 - 1e-9}
        assert set(near_best(ITALIAN, level, 0.3)) == near  # the analyst's values
        chosen = set()
        for seed in range(12):
            opponent.reset(seed, "black")
            chosen.add(opponent.act(request(ITALIAN))["action"])
        assert chosen <= near and len(chosen) > 1  # varies with the seed, never worse
    one = events(game(ChessOpponent({"level": 1}), RandomAgent(), 3, tmp_path, 12))
    again = events(game(ChessOpponent({"level": 1}), RandomAgent(), 3, tmp_path, 12))
    other = events(game(ChessOpponent({"level": 1}), RandomAgent(), 4, tmp_path, 12))

    def moves(evs: List[Dict[str, Any]]) -> List[Any]:
        return [e["action"] for e in evs if e["type"] == "action"]

    assert moves(one) == moves(again) and moves(one) != moves(other)
    usage = [e for e in one if e["type"] == "usage"]
    assert all(e["cost_usd"] in (0, 0.0) for e in usage)


def test_OPP_003_names_no_messages_and_reasoning(tmp_path: Path) -> None:
    log = game(ChessOpponent({"level": 2}), RandomAgent(), 1, tmp_path, 4)
    evs = events(log)
    white = next(a for a in evs[0]["agents"] if a["id"] == "white")
    assert white["model"] == "level-2"
    assert competitor_key({"use": "scripted/chess", "model": "level-2"}) == (
        "scripted/chess:level-2"
    )
    assert not [e for e in evs if e["type"] == "message" and e["from"] == "white"]
    reasons = [e["reasoning"] for e in evs if e["type"] == "action" and e["agent"] == "white"]
    assert reasons and all(r.endswith("(level 2)") and r.startswith("value ") for r in reasons)


def test_OPP_004_higher_levels_are_stronger(tmp_path: Path) -> None:
    assert score(lambda: ChessOpponent({"level": 1}), RandomAgent, range(3), tmp_path, 40) > 0.75
    level = lambda n: lambda: ChessOpponent({"level": n})  # noqa: E731
    assert score(level(2), level(1), range(2), tmp_path, 30) > 0.5
    for fen in MATE_IN_TWO:  # level 3 finds a mate in two that level 2 cannot see
        assert min(near_best(fen, 3, 0.0).values()) >= 90
        assert max(near_best(fen, 2, 0.0).values()) < 90


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "chess"


def test_OPP_005_ladder_experiment(tmp_path: Path) -> None:
    import yaml

    from agentplaykit.evals.report import build_report
    from agentplaykit.experiments import check_experiment, load_experiment, plan, run_experiment

    ladder = EXAMPLES / "ladder.yaml"
    assert check_experiment(ladder) == []
    cells = plan(load_experiment(ladder), tmp_path)["cells"]
    seatings = {(c["label"]) for c in cells}
    for level in ("level-1", "level-2", "level-3"):
        assert any(f"white=my-model black={level}" in s for s in seatings)
        assert any(f"white={level} black=my-model" in s for s in seatings)
    # a cut-down copy with no model: short games against levels 1 and 2
    doc = yaml.safe_load(ladder.read_text(encoding="utf-8"))
    doc["entrants"] = [
        {"name": "my-model", "use": "scripted/random"},
        *[e for e in doc["entrants"] if e["name"] in ("level-1", "level-2")],
    ]
    doc["seeds"] = 1
    doc["vary"] = {"world.config.max_moves": [6]}
    doc["scenarios"] = [str(EXAMPLES / "ladder-game.yaml")]
    small = tmp_path / "ladder.yaml"
    small.write_text(yaml.safe_dump(doc), encoding="utf-8")
    run_experiment(small, tmp_path / "runs", echo=lambda _: None)
    logs = sorted((tmp_path / "runs").rglob("*.jsonl"))
    report = build_report(logs)
    pairs = {(h["a"], h["b"]) for h in report["worlds"][0]["head_to_head"]}
    for level in ("level-1", "level-2"):
        assert (level, "my-model") in pairs or ("my-model", level) in pairs


def test_OPP_006_guide_gives_levels_and_times() -> None:
    root = Path(__file__).resolve().parents[2]
    guide = (root / "docs" / "guides" / "chess.md").read_text(encoding="utf-8")
    assert "## Play against a scripted opponent" in guide and "## The ladder" in guide
    assert "head-to-head" in guide  # how to read the ladder's report (OPP-005)
    for time in ("about 5 ms", "about 50 ms", "about 0.4 s"):
        assert time in guide
    assert "about ten times slower than level 2" in guide
    for measured in ("1.00", "0.84", "0.81"):  # OPP-004: each level against the one below
        assert measured in guide
    assert "Misses" in guide  # what each level typically misses (OPP-005)
