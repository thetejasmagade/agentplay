# SPDX-License-Identifier: MIT
"""Scripted agents for agentplay-basics 1.0.0 (SPEC-020 BEN-009, BEN-010).

- `Bisect`: guesses the middle of what is left; the guessing game's reference.
- `Negotiator`: a fair, predictable negotiator; the negotiation opponent and reference.
- `Reference`: plays every task's reference, so its submission scores 1 where the reference
  is an agent. It recognises the world from what it sees.
"""

import re
from typing import Any, Dict, List, Optional

from agentplaykit.agents.scripted import MinimaxTicTacToe
from agentplaykit.core import Agent

ITEM = re.compile(r"(\d+) (\w+)")


class Bisect(Agent):
    kind = "scripted"

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        low, high = 1, int(obs["high"])
        for guess, hint in obs["history"]:
            if hint == "higher":
                low = guess + 1
            elif hint == "lower":
                high = guess - 1
        return {"action": (low + high) // 2}


def _value(bundle: Dict[str, int], values: Dict[str, int]) -> int:
    return sum(n * values.get(item, 0) for item, n in bundle.items())


class Negotiator(Agent):
    """Accepts an offer worth at least `accept_at` (default 6 of 10; 3 on its last move).
    Otherwise offers to keep the fewest items worth at least its target, which starts at 8 and
    drops by one each move, never below 5."""

    kind = "scripted"

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        values: Dict[str, int] = obs["your_values"]
        legal: List[str] = list(request.get("actions") or [])
        left = int(obs.get("your_moves_left") or 1)
        table = obs.get("offer_on_table")
        accept_at = 3 if left <= 1 else int(self.config.get("accept_at", 6))
        if "accept" in legal and table and _value(table["you_would_get"], values) >= accept_at:
            return {"action": "accept"}
        made = sum(1 for m in obs.get("moves_so_far") or [] if m.get("by") == request["agent_id"])
        target = max(5, 8 - made)
        offers = []
        for move in legal:
            if move.startswith("offer:"):
                keep = {item: int(n) for n, item in ITEM.findall(move)}
                offers.append((sum(keep.values()), -_value(keep, values), move, keep))
        good = [o for o in offers if _value(o[3], values) >= target]
        if not good:
            return {"action": "walk away"}
        return {"action": min(good)[2]}


SHELL = [
    {"tool": "write_file", "path": "hello.txt", "content": "hello"},
    {"tool": "done"},
]


class Reference(Agent):
    """The reference player of every agentplay-basics task."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.seed, self.agent_id = seed, agent_id
        self.delegate: Optional[Agent] = None
        self.steps = 0
        self.last_distance: Optional[int] = None
        self.last_move: Optional[str] = None
        self.phase = "east"

    def _pick(self, obs: Dict[str, Any]) -> Optional[Agent]:
        if "board" in obs:
            agent: Agent = MinimaxTicTacToe()
        elif "high" in obs:
            agent = Bisect()
        elif "your_values" in obs:
            agent = Negotiator()
        else:
            return None
        agent.reset(self.seed, self.agent_id)
        return agent

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if not hasattr(self, "seed"):
            self.reset(0, str(request.get("agent_id", "")))
        obs = request.get("observation") or {}
        if self.delegate is None:
            self.delegate = self._pick(obs)
        if self.delegate is not None:
            return self.delegate.act(request)
        self.steps += 1
        if "task" in obs:  # the sandbox task
            return {"action": SHELL[min(self.steps, len(SHELL)) - 1]}
        if "rounds" in obs:  # rock-paper-scissors against a rock lover
            return {"action": "paper"}
        if "distance" in obs:  # treasure: keep moving while the distance shrinks
            return {"action": self._seek(obs, list(request.get("actions") or []))}
        actions = request.get("actions")
        return {"action": actions[0] if isinstance(actions, list) and actions else None}

    def _seek(self, obs: Dict[str, Any], legal: List[str]) -> str:
        """Move east while the distance shrinks, step back once if it grew, then go south.
        From [0, 0] on a 4x4 grid this finds the treasure in at most 7 moves."""
        distance = int(obs["distance"])
        if self.phase == "east":
            if (
                self.last_move == "E"
                and self.last_distance is not None
                and distance > self.last_distance
            ):
                self.phase, move = "south", "W"
            elif "E" in legal:
                move = "E"
            else:
                self.phase, move = "south", "S"
        else:
            move = "S"
        self.last_distance, self.last_move = distance, move
        return move
