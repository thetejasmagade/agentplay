# SPDX-License-Identifier: MIT
"""SPEC-024 chess world (CHS-001..009). SPEC-001 conformance runs through conftest.WORLDS."""

from __future__ import annotations

import ast
import random
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.cli.main import main
from agentplaykit.envs.chess import START, Chess, Position, perft, square
from agentplaykit.registry import REGISTRY

ROOT = Path(__file__).resolve().parents[2]


def game(config: Dict[str, Any] | None = None, seed: int = 1) -> Chess:
    world = Chess(config)
    world.reset(seed)
    return world


def moves(world: Chess, *sans: str) -> List[Dict[str, Any]]:
    out = []
    for san in sans:
        (agent,) = world.to_act()
        result = world.step(agent, san)
        assert result["ok"], (san, result)
        out.append(result)
    return out


# ---------------- CHS-001, CHS-002: the rules ----------------


def test_CHS_001_builtin_and_needs_no_other_package() -> None:
    assert "chess" in REGISTRY.names("env")
    source = (ROOT / "src" / "agentplaykit" / "envs" / "chess.py").read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "re", "typing", "agentplaykit"}


def test_CHS_001_special_rules() -> None:
    # castling both ways, and not through an attacked square
    p = Position("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    sans = {p.san(m) for m in p.legal()}
    assert {"O-O", "O-O-O"} <= sans
    p = Position("r3k2r/8/8/8/8/8/5r2/R3K2R w KQkq - 0 1")  # f-file attacked: no short castle
    assert "O-O" not in {p.san(m) for m in p.legal()}
    after = p.play(p.parse("O-O-O") or (0, 0, None))
    assert after.board[square("d1")] == "R" and after.board[square("c1")] == "K"
    assert "Q" not in after.castling and "K" not in after.castling
    # en passant: right after the double step only
    p = Position("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
    ep = p.parse("exd6")
    assert ep is not None and p.play(ep).board[square("d5")] is None
    assert Position("4k3/8/8/3pP3/8/8/8/4K3 w - - 0 1").parse("exd6") is None
    # promotion to any piece, with check marks
    p = Position("8/4P3/8/8/8/8/k7/4K3 w - - 0 1")
    assert {p.san(m) for m in p.legal() if p.board[m[0]] == "P"} == {"e8=Q", "e8=R", "e8=B", "e8=N"}
    # a pinned piece cannot move; in check only moves that end the check
    p = Position("4k3/4r3/8/8/8/8/4B3/4K3 w - - 0 1")
    assert all(p.board[m[0]] != "B" for m in p.legal())
    p = Position("4k3/8/8/8/8/8/3PP3/r3K3 w - - 0 1")
    assert p.in_check() and {p.san(m) for m in p.legal()} == {"Kf2"}
    assert Position("4k3/8/8/8/8/8/3PPP2/r3K3 w - - 0 1").legal() == []  # back-rank mate


@pytest.mark.parametrize(
    "fen,counts",
    [
        (START, [20, 400, 8902]),
        ("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", [48, 2039]),
        ("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", [14, 191, 2812]),
        ("r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", [6, 264, 9467]),
        ("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", [44, 1486]),
    ],
)
def test_CHS_002_perft_matches_the_published_counts(fen: str, counts: List[int]) -> None:
    assert [perft(Position(fen), d) for d in range(1, len(counts) + 1)] == counts


def test_CHS_002_fen_round_trip() -> None:
    for fen in (START, "r3k2r/8/8/8/8/8/8/R3K2R b Kq e3 4 20"):
        assert Position(fen).fen() == fen


# ---------------- CHS-003: config ----------------


def test_CHS_003_config() -> None:
    w = game({"players": ["qwen", "llama"], "max_moves": 2, "at_limit": "material"})
    assert w.agents() == ["qwen", "llama"] and w.to_act() == ["qwen"]
    assert w.observe("qwen")["you_play"].startswith("white")
    assert w.observe("llama")["you_play"].startswith("black")
    black_first = game({"fen": "4k3/8/8/8/8/8/8/R3K3 b - - 0 1"})
    assert black_first.to_act() == ["black"]
    for bad, field in (
        ({"fen": "nonsense"}, "fen"),
        ({"fen": "8/8/8/8/8/8/8/8 w - - 0 1"}, "fen"),
        ({"at_limit": "coin"}, "at_limit"),
        ({"players": ["a"]}, "players"),
        ({"max_moves": 0}, "max_moves"),
    ):
        with pytest.raises(ValueError, match=f'chess "{field}"'):
            Chess(bad)


# ---------------- CHS-004, CHS-005: moves ----------------


@pytest.mark.parametrize(
    "sent,read_as",
    [
        ("e4", "e4"),
        ("e2e4", "e4"),
        ("E2-E4", "e4"),
        ("e2 e4", "e4"),
        ("Nf3", "Nf3"),
        ("g1f3", "Nf3"),
    ],
)
def test_CHS_004_san_uci_and_variations(sent: str, read_as: str) -> None:
    w = game()
    assert len(w.actions("white")) == 20 and "e4" in w.actions("white")
    result = w.step("white", sent)
    assert result["ok"] and w.history[-1]["move"] == read_as
    if sent != read_as:
        assert result["info"]["normalised"] == {"sent": sent, "read_as": read_as}


def test_CHS_004_castling_promotion_and_check_marks() -> None:
    w = game({"fen": "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"})
    assert w.step("white", "0-0")["ok"] and w.history[-1]["move"] == "O-O"
    w = game({"fen": "8/4P3/8/8/8/8/k7/4K3 w - - 0 1"})
    assert w.step("white", "e8Q")["ok"] and w.history[-1]["move"] == "e8=Q"
    w = game({"fen": "4k3/8/8/8/8/8/R7/4K3 w - - 0 1"})
    assert w.step("white", "Ra8")["ok"] and w.history[-1]["move"] == "Ra8+"  # "+" may be left out


def test_CHS_005_rejection_lists_the_legal_moves() -> None:
    w = game()
    result = w.step("white", "Ke2")
    assert not result["ok"]
    assert result["error"].startswith('"Ke2" is not a legal move; legal moves: "Nc3", "Na3"')
    assert result["error"].endswith('Reply like {"action": "Nc3"}')
    assert w.step("black", "e5")["ok"] is False  # not black's turn
    assert w.to_act() == ["white"] and w.history == []


# ---------------- CHS-006, CHS-007: what players see ----------------


def test_CHS_006_observation() -> None:
    w = game({"players": ["qwen", "llama"], "talk": True})
    moves(w, "e4")
    seen = w.observe("llama")
    assert seen["opponent"] == "qwen" and seen["your_turn"] and not seen["in_check"]
    assert seen["board"][0] == "8 r n b q k b n r" and seen["board"][-1] == "  a b c d e f g h"
    assert seen["board"][4] == "4 . . . . P . . ."
    assert len(seen["squares"]) == 64 and seen["squares"][0] == "♜" and seen["squares"][63] == "♖"
    assert seen["fen"].startswith("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq")
    assert seen["last_moves"] == ["e4"] and "e5" in seen["legal_moves"]
    assert seen["material"] == {"you": 39, "opponent": 39} and seen["your_moves_left"] == 60
    assert '"to": "qwen"' in seen["talk"]  # the exact id, so the message is delivered
    waiting = w.observe("qwen")
    assert not waiting["your_turn"] and waiting["legal_moves"] == []
    assert "talk" not in game().observe("white")


def test_CHS_007_view_hint() -> None:
    assert Chess().describe()["view"] == {"type": "grid", "key": "squares", "rows": 8, "cols": 8}


# ---------------- CHS-008: endings ----------------


def test_CHS_008_checkmate() -> None:
    w = game({"players": ["qwen", "llama"]})
    results = moves(w, "f3", "e5", "g4", "Qh4#")
    assert w.done() and results[-1]["info"]["ending"] == "checkmate: llama wins"
    assert w.outcome() == {
        "winners": ["llama"],
        "scores": {"qwen": 0.0, "llama": 1.0},
        "ending": "checkmate: llama wins",
    }


def test_CHS_008_draws() -> None:
    w = game({"fen": "7k/8/6K1/8/8/8/8/5Q2 w - - 0 1"})
    moves(w, "Qf7")  # black has no legal move and is not in check
    assert w.outcome()["ending"] == "stalemate: a draw"
    assert w.outcome()["scores"] == {"white": 0.5, "black": 0.5}
    w = game()
    moves(w, "Nf3", "Nf6", "Ng1", "Ng8", "Nf3", "Nf6", "Ng1", "Ng8")
    assert w.done() and w.outcome()["ending"] == "the same position three times: a draw"
    w = game({"fen": "4k3/8/8/8/8/8/8/R3K3 w - - 99 80"})
    moves(w, "Ra2")
    assert w.outcome()["ending"] == "50 moves without a capture or pawn move: a draw"
    w = game({"fen": "4k3/8/8/8/8/8/3r4/4K3 w - - 0 1"})
    moves(w, "Kxd2")
    assert w.outcome()["ending"] == "not enough material to checkmate: a draw"


def test_CHS_008_move_limit() -> None:
    w = game({"max_moves": 1})
    moves(w, "e4", "e5")
    assert w.done() and w.outcome()["ending"] == "move limit: a draw (material 39 to 39)"
    w = game({"max_moves": 2, "at_limit": "material"})
    moves(w, "e4", "d5", "exd5", "Nf6")
    assert w.outcome()["winners"] == ["white"]
    assert w.outcome()["ending"] == "move limit: white wins on material (39 to 38)"


def test_CHS_008_random_games_always_end_properly() -> None:
    for seed in range(5):
        rng = random.Random(seed)
        w = game({"max_moves": None}, seed)
        while not w.done():
            (agent,) = w.to_act()
            assert w.step(agent, rng.choice(w.actions(agent)))["ok"]
        assert w.outcome()["ending"]


# ---------------- CHS-009: example and docs ----------------


def test_CHS_009_example_and_docs(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(ROOT / "examples" / "chess" / "scenario.yaml")]) == 0
    assert "world chess" in capsys.readouterr().out
    text = (ROOT / "docs" / "guides" / "chess.md").read_text(encoding="utf-8")
    for phrase in ("max_moves", "at_limit", "talk", "SAN", "UCI", "checkmate", "stalemate"):
        assert phrase in text, phrase
    assert "guides/chess.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
