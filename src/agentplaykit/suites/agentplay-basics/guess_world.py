# SPDX-License-Identifier: MIT
"""Guess the secret number (the guessing-game example, as frozen for agentplay-basics 1.0.0).

Unlike the example, a run that ends before the number is found scores 0 and has no winner."""

import random
from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment


class Guess(Environment):
    name = "guess"
    version = "1"
    rules = "Guess a whole number from 1 to `high`. After each guess you hear higher or lower."

    def reset(self, seed: int) -> None:
        self.high = int(self.config.get("high", 100))
        self.secret = random.Random(seed).randint(1, self.high)
        self.history: List[List[Any]] = []

    def agents(self) -> List[str]:
        return ["player"]

    def done(self) -> bool:
        return bool(self.history) and self.history[-1][1] == "correct"

    def to_act(self) -> List[str]:
        return [] if self.done() else ["player"]

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"high": self.high, "history": [list(h) for h in self.history]}

    def actions(self, agent: str) -> Dict[str, Any]:
        return {"type": "integer", "minimum": 1, "maximum": self.high}

    def check(self, agent: str, action: Any) -> Optional[str]:
        if isinstance(action, bool) or not isinstance(action, int) or not 1 <= action <= self.high:
            return f"guess a whole number from 1 to {self.high}, got {action!r}"
        return None

    def apply(self, agent: str, action: Any) -> None:
        hint = "correct" if action == self.secret else "higher" if action < self.secret else "lower"
        self.history.append([action, hint])

    def outcome(self) -> Dict[str, Any]:
        if not self.done():
            return {"winners": [], "scores": {"player": 0.0}}
        return {"winners": ["player"], "scores": {"player": 1.0 / len(self.history)}}
