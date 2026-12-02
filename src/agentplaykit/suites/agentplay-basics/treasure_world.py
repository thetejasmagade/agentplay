# SPDX-License-Identifier: MIT
"""Treasure hunt: find a hidden cell on a grid, guided only by the distance to it."""

import random
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Environment

MOVES = {"N": (0, -1), "S": (0, 1), "E": (1, 0), "W": (-1, 0)}


class Treasure(Environment):
    name = "treasure"
    version = "1"
    rules = (
        "Find the hidden treasure on a square grid. You start at [0, 0]. Each turn move N, S, "
        "E or W. You see your position, the grid size and your distance (in moves) to the treasure."
    )

    def reset(self, seed: int) -> None:
        self.size = int(self.config.get("size", 4))
        rng = random.Random(seed)
        cells = [(x, y) for x in range(self.size) for y in range(self.size) if (x, y) != (0, 0)]
        self.treasure: Tuple[int, int] = rng.choice(cells)
        self.pos = (0, 0)
        self.found = False

    def agents(self) -> List[str]:
        return ["seeker"]

    def done(self) -> bool:
        return self.found

    def to_act(self) -> List[str]:
        return [] if self.found else ["seeker"]

    def distance(self) -> int:
        return abs(self.pos[0] - self.treasure[0]) + abs(self.pos[1] - self.treasure[1])

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"position": list(self.pos), "size": self.size, "distance": self.distance()}

    def actions(self, agent: str) -> List[str]:
        x, y = self.pos
        return [
            m
            for m, (dx, dy) in MOVES.items()
            if 0 <= x + dx < self.size and 0 <= y + dy < self.size
        ]

    def check(self, agent: str, action: Any) -> Optional[str]:
        legal = self.actions(agent)
        return (
            None
            if action in legal
            else f"cannot move {action!r} from {list(self.pos)}; legal: {legal}"
        )

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        dx, dy = MOVES[action]
        self.pos = (self.pos[0] + dx, self.pos[1] + dy)
        self.found = self.pos == self.treasure
        return {"info": {"position": list(self.pos), "found": self.found}}

    def outcome(self) -> Dict[str, Any]:
        return {
            "winners": ["seeker"] if self.found else [],
            "scores": {"seeker": float(self.found)},
        }
