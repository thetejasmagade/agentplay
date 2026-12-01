# SPDX-License-Identifier: MIT
"""Tic-tac-toe: the reference two-player world. "x" moves first."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment

LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def winner(board: List[Optional[str]]) -> Optional[str]:
    for a, b, c in LINES:
        if board[a] is not None and board[a] == board[b] == board[c]:
            return board[a]
    return None


class TicTacToe(Environment):
    name = "tic-tac-toe"
    view = {"type": "grid", "key": "board", "rows": 3, "cols": 3}  # how viewers draw it
    version = "1"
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
