# SPDX-License-Identifier: MIT
"""The blank world: the smallest complete world, and a template for new ones.

Copy this file, rename the class, and change the rules. Config:
    agents: list of agent IDs (default ["a"])
    turns:  total moves before the episode ends (default 3)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment


class Blank(Environment):
    """Agents take turns replying "pass" until the turns run out."""

    name = "blank"
    version = "1"
    rules = 'Reply with the action "pass". The episode ends after a fixed number of turns.'

    def reset(self, seed: int) -> None:
        # Put all episode state here; derive any randomness from `seed`.
        self.moves = 0

    def agents(self) -> List[str]:
        return [str(a) for a in self.config.get("agents", ["a"])]

    def done(self) -> bool:
        return self.moves >= int(self.config.get("turns", 3))

    def to_act(self) -> List[str]:
        ids = self.agents()
        return [] if self.done() else [ids[self.moves % len(ids)]]

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"moves": self.moves, "turns_left": int(self.config.get("turns", 3)) - self.moves}

    def actions(self, agent: str) -> List[Any]:
        return ["pass"]

    def check(self, agent: str, action: Any) -> Optional[str]:
        return None if action == "pass" else f"unknown action {action!r}; legal actions: ['pass']"

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self.moves += 1
        return None

    def outcome(self) -> Dict[str, Any]:
        return {"winners": [], "scores": {a: 0.0 for a in self.agents()}}
