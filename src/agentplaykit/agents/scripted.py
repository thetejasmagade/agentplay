# SPDX-License-Identifier: MIT
"""Scripted reference agents: free and deterministic from the seed (ADP-013)."""

from __future__ import annotations

import random
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Agent, AgentError


def chat(config: Dict[str, Any], request: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Optional table talk: config `say` is a list of lines, cycled one per turn, sent to all."""
    lines = config.get("say") or []
    return [{"to": "*", "text": str(lines[request.get("step", 0) % len(lines)])}] if lines else []


class RandomAgent(Agent):
    """Picks a uniformly random legal action from an explicit action list."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        actions = request.get("actions")
        if not isinstance(actions, list) or not actions:
            raise AgentError("random agent needs a non-empty list of actions")
        if not hasattr(self, "rng"):
            self.reset(0, request.get("agent_id", ""))
        return {"action": self.rng.choice(actions), "say": chat(self.config, request)}


class BiasedAgent(Agent):
    """Plays config `favourite` with probability `p` (default 0.6), else a random legal action.

    A predictable opponent for benchmarks (SPEC-020 BEN-009): a good player notices the bias
    and exploits it. An illegal or missing favourite falls back to a random legal action."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        actions = request.get("actions")
        if not isinstance(actions, list) or not actions:
            raise AgentError("biased agent needs a non-empty list of actions")
        if not hasattr(self, "rng"):
            self.reset(0, request.get("agent_id", ""))
        favourite = self.config.get("favourite")
        p = float(self.config.get("p", 0.6))
        roll = self.rng.random()
        if favourite in actions and roll < p:
            action = favourite
        else:
            action = actions[int(self.rng.random() * len(actions))]
        return {"action": action, "say": chat(self.config, request)}


LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
Board = Tuple[Optional[str], ...]


def _winner(b: Board) -> Optional[str]:
    for x, y, z in LINES:
        if b[x] is not None and b[x] == b[y] == b[z]:
            return b[x]
    return None


@lru_cache(maxsize=None)
def _score(b: Board, me: str, turn: str) -> int:
    """Minimax value of board `b` for `me`, with `turn` to move: +1 win, 0 draw, -1 loss."""
    w = _winner(b)
    if w is not None:
        return 1 if w == me else -1
    empty = [i for i, c in enumerate(b) if c is None]
    if not empty:
        return 0
    other = "o" if turn == "x" else "x"
    values = [_score(b[:i] + (turn,) + b[i + 1 :], me, other) for i in empty]
    return max(values) if turn == me else min(values)


class MinimaxTicTacToe(Agent):
    """Perfect tic-tac-toe player; breaks ties between equally good moves with its seeded RNG."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request.get("observation") or {}
        board: Board = tuple(obs.get("board") or ())
        me = obs.get("you") or request.get("agent_id")
        if len(board) != 9 or me not in ("x", "o"):
            raise AgentError("minimax agent only plays tic-tac-toe (needs 'board' and 'you')")
        if not hasattr(self, "rng"):
            self.reset(0, me)
        other = "o" if me == "x" else "x"
        moves: List[int] = [i for i, c in enumerate(board) if c is None]
        scored = [(_score(board[:i] + (me,) + board[i + 1 :], me, other), i) for i in moves]
        best = max(s for s, _ in scored)
        move = self.rng.choice([i for s, i in scored if s == best])
        return {"action": move, "say": chat(self.config, request)}


class ShellAgent(Agent):
    """Sends the tool actions in config `actions`, in order, then `{"tool": "done"}`.

    For sandbox tests and demos (SPEC-014 SBX-019): free, no model needed.
    """

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.index = 0

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        planned = self.config.get("actions") or []
        if not isinstance(planned, list):
            raise AgentError('scripted/shell needs "actions": a list of tool actions')
        index = getattr(self, "index", 0)
        self.index = index + 1
        action = planned[index] if index < len(planned) else {"tool": "done"}
        return {"action": action}
