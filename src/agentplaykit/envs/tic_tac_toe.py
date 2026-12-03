# SPDX-License-Identifier: MIT
"""Tic-tac-toe: the reference two-player world. "x" moves first."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Analyst, Environment

LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def winner(board: List[Optional[str]]) -> Optional[str]:
    for a, b, c in LINES:
        if board[a] is not None and board[a] == board[b] == board[c]:
            return board[a]
    return None


@lru_cache(maxsize=None)
def minimax(board: Tuple[Optional[str], ...], me: str, turn: str) -> int:
    """The value of `board` for `me` with `turn` to move, with perfect play: 1, 0 or -1."""
    w = winner(list(board))
    if w is not None:
        return 1 if w == me else -1
    empty = [i for i, c in enumerate(board) if c is None]
    if not empty:
        return 0
    nxt = "o" if turn == "x" else "x"
    values = [minimax(board[:i] + (turn,) + board[i + 1 :], me, nxt) for i in empty]
    return max(values) if turn == me else min(values)


class TicTacToeAnalyst(Analyst):
    """Exact values from minimax (SPEC-022 STR-004): 1 win, 0 draw, -1 loss."""

    def legal(self, observation: Dict[str, Any]) -> List[Any]:
        return [i for i, c in enumerate(observation.get("board") or []) if c is None]

    def values(self, observation: Dict[str, Any], legal_actions: List[Any]) -> Dict[Any, float]:
        board = tuple(observation["board"])
        me = observation["you"]
        other = "o" if me == "x" else "x"
        return {
            a: float(minimax(board[:a] + (me,) + board[a + 1 :], me, other)) for a in legal_actions
        }

    def cells(self, observation: Dict[str, Any], action: Any) -> List[int]:
        return [action] if isinstance(action, int) else []


class TicTacToe(Environment):
    name = "tic-tac-toe"
    view = {"type": "grid", "key": "board", "rows": 3, "cols": 3}  # how viewers draw it
    version = "1"
    analyst = TicTacToeAnalyst  # SPEC-022 STR-004
    analysis = {
        "kind": "exact",
        "values": "1 win, 0 draw, -1 loss with perfect play",
        "blunder_threshold": 1,
        "best_margin": 0,
    }
    rules = (
        "Tic-tac-toe on a 3x3 board. Cells are numbered 0-8, left to right, top to bottom. "
        "Players 'x' and 'o' take turns, x first. On your turn reply with the number of an "
        "empty cell. Three in a row (row, column or diagonal) wins; a full board is a draw."
    )

    def reset(self, seed: int) -> None:
        self.board: List[Optional[str]] = [None] * 9
        self.turn = "x"

    def agents(self) -> List[str]:
        return ["x", "o"]

    def done(self) -> bool:
        return winner(self.board) is not None or all(c is not None for c in self.board)

    def to_act(self) -> List[str]:
        return [] if self.done() else [self.turn]

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"board": list(self.board), "you": agent, "turn": self.turn}

    def actions(self, agent: str) -> List[int]:
        return [i for i, c in enumerate(self.board) if c is None]

    def check(self, agent: str, action: Any) -> Optional[str]:
        legal = self.actions(agent)
        if isinstance(action, bool) or not isinstance(action, int):
            return f"action must be a cell number 0-8, got {action!r}; legal cells: {legal}"
        if action not in range(9):
            return f"cell {action} is off the board; legal cells: {legal}"
        if self.board[action] is not None:
            return f"cell {action} is taken; legal cells: {legal}"
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self.board[action] = agent
        self.turn = "o" if agent == "x" else "x"
        return {"rewards": self.outcome()["scores"]} if self.done() else None

    def outcome(self) -> Dict[str, Any]:
        w = winner(self.board)
        if w is None:
            return {"winners": [], "scores": {"x": 0.5, "o": 0.5}}
        return {"winners": [w], "scores": {a: 1.0 if a == w else 0.0 for a in ("x", "o")}}
