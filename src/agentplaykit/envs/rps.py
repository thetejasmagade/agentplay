# SPDX-License-Identifier: MIT
"""Rock-paper-scissors: the reference simultaneous-move world.

Both agents choose each round without seeing the other's choice. Config:
    rounds: number of rounds (default 3)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment

MOVES = ["rock", "paper", "scissors"]
BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}


class RPS(Environment):
    name = "rps"
    version = "1"
    simultaneous = True
    best_responses = {"rock": "paper", "paper": "scissors", "scissors": "rock"}  # STR-009
    rules = (
        "Rock-paper-scissors in rounds; both players choose at the same time. Rock beats "
        'scissors, scissors beats paper, paper beats rock. Reply with "rock", "paper" or '
        '"scissors". You see past rounds, never the other player\'s current choice.'
    )

    def reset(self, seed: int) -> None:
        self.history: List[Dict[str, Any]] = []
        self.choices: Dict[str, str] = {}

    def rounds(self) -> int:
        return int(self.config.get("rounds", 3))

    def agents(self) -> List[str]:
        return ["a", "b"]

    def done(self) -> bool:
        return len(self.history) >= self.rounds()

    def to_act(self) -> List[str]:
        return [] if self.done() else [a for a in self.agents() if a not in self.choices]

    def score(self) -> Dict[str, float]:
        return {a: float(sum(h["winner"] == a for h in self.history)) for a in self.agents()}

    def observe(self, agent: str) -> Dict[str, Any]:
        return {
            "you": agent,
            "round": len(self.history) + 1,
            "rounds": self.rounds(),
            "history": [dict(h) for h in self.history],
            "score": self.score(),
            "chosen": agent in self.choices,  # never the other agent's pending choice
        }

    def actions(self, agent: str) -> List[str]:
        return list(MOVES)

    def check(self, agent: str, action: Any) -> Optional[str]:
        return None if action in MOVES else f"unknown move {action!r}; legal moves: {MOVES}"

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self.choices[agent] = action
        if len(self.choices) < len(self.agents()):
            return None
        a, b = self.choices["a"], self.choices["b"]
        winner = "a" if BEATS[a] == b else "b" if BEATS[b] == a else None
        self.history.append({"a": a, "b": b, "winner": winner})
        self.choices = {}
        return {"info": {"round": dict(self.history[-1])}}

    def outcome(self) -> Dict[str, Any]:
        score = self.score()
        best = max(score.values())
        leaders = [a for a in self.agents() if score[a] == best]
        return {"winners": leaders if len(leaders) == 1 else [], "scores": score}
