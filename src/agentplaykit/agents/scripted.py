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


class LinesAgent(Agent):
    """Types its config `lines` in turn, cycling, when a move is free text; picks a random
    legal move when the moves are listed (ADP-004, SPEC-029 NCW-018).

    A key-free stand-in for quizzes with typed answers and for conversations. Without `lines`
    it sends "ok"."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)
        self.sent = 0

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if not hasattr(self, "rng"):
            self.reset(0, request.get("agent_id", ""))
        actions = request.get("actions")
        if isinstance(actions, list):
            if not actions:
                raise AgentError("lines agent got an empty list of actions")
            return {"action": self.rng.choice(actions)}
        lines = [str(x) for x in (self.config.get("lines") or ["ok"])]
        line = lines[self.sent % len(lines)]
        self.sent += 1
        limit = actions.get("maxLength") if isinstance(actions, dict) else None
        if isinstance(limit, int) and limit > 0:
            line = line[:limit]
        return {"action": line}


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


class ChessOpponent(Agent):
    """A chess opponent of fixed strength (SPEC-026): `level` 1, 2 or 3 is how many half-moves
    its search looks ahead, with the chess analyst of SPEC-022. It plays a move whose value is
    within `margin` pawns (default 0.3) of the best, picked with its seeded random generator.
    """

    kind = "scripted"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        from agentplaykit.agents.config import ConfigError

        super().__init__(config)
        level = self.config.get("level", 1)
        if isinstance(level, bool) or level not in (1, 2, 3):
            raise ConfigError(
                f'scripted/chess "level" must be 1, 2 or 3, got {level!r}', "level: 2"
            )
        margin = self.config.get("margin", 0.3)
        if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0 <= margin <= 2:
            raise ConfigError(
                f'scripted/chess "margin" must be a number of pawns from 0 to 2, got {margin!r}',
                "margin: 0.3",
            )
        self.level = int(level)
        self.margin = float(margin)
        self.model = f"level-{self.level}"  # OPP-003: each level is its own competitor
        self.rng = random.Random(0)

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        from agentplaykit.envs.chess import near_best

        observation = request.get("observation")
        actions = request.get("actions")
        fen = observation.get("fen") if isinstance(observation, dict) else None
        if not isinstance(fen, str) or not isinstance(actions, list) or not actions:
            raise AgentError(
                'scripted/chess plays only the "chess" world: this observation has no chess '
                "position"
            )
        values = near_best(fen, self.level, self.margin)
        near = [a for a in actions if a in values]
        if not near:
            raise AgentError("scripted/chess found no legal move in this position")
        move = self.rng.choice(near)
        best = max(values.values())
        return {
            "action": move,
            "reasoning": f"value {values[move]:.1f}, best {best:.1f} (level {self.level})",
        }
