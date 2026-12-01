# SPDX-License-Identifier: MIT
"""Negotiation: two agents split a pool of items, each valuing the items differently.

Built with the world helpers (SPEC-017): `TurnBased` for turns, `ChoiceMoves` for picking one
move from a list. Each agent sees only its own values. On its turn an agent makes an offer
("I keep 2 books, 0 hats, 1 ball"; the other agent gets the rest), accepts the offer on the
table, or walks away. Talk in "say" to persuade or bluff.

A deal gives each agent the value of its items, out of 10. No deal (walking away, or running
out of rounds) gives both 0. The agent with more value wins; equal values share the win.
"""

import itertools
from typing import Any, Dict, List, Optional

from agentplaykit.worlds import ChoiceMoves, TurnBased

POOL = {"books": 3, "hats": 2, "balls": 1}
# Every way to value the pool at exactly 10 points: books*3 + hats*2 + balls*1 == 10
VALUES = [
    dict(zip(POOL, v))
    for v in itertools.product(range(4), range(6), range(11))
    if v[0] * 3 + v[1] * 2 + v[2] == 10
]


def offer_text(keep: Dict[str, int]) -> str:
    return "offer: I keep " + ", ".join(f"{n} {item}" for item, n in keep.items())


OFFERS = {
    offer_text(dict(zip(POOL, k))): dict(zip(POOL, k))
    for k in itertools.product(*(range(n + 1) for n in POOL.values()))
}


class Negotiation(TurnBased, ChoiceMoves):
    name = "negotiation"
    version = "1"
    players = ["a", "b"]
    rounds = 5
    rules = (
        "Split the items in the pool. You see only your own values. On your turn, make an offer "
        "(you keep what it says, the other agent gets the rest), accept the offer on the table, "
        "or walk away. A deal scores the value of your items out of 10; no deal scores 0."
    )

    def setup(self, seed: int) -> None:
        self.values = {a: self.rng.choice(VALUES) for a in self.agents()}
        self.on_table: Optional[Dict[str, Any]] = None
        self.deal: Optional[Dict[str, Dict[str, int]]] = None

    def legal(self, agent: str) -> List[Any]:
        table = self.on_table and self.on_table["by"] != agent
        return list(OFFERS) + (["accept"] if table else []) + ["walk away"]

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        if move == "walk away":
            self.finish([])
        elif move == "accept" and self.on_table:
            other = self.on_table["by"]
            keep = self.on_table["keep"]
            self.deal = {other: keep, agent: {i: POOL[i] - keep[i] for i in POOL}}
            scores = self.scores()
            self.finish([a for a in scores if scores[a] == max(scores.values())])
        else:
            self.on_table = {"by": agent, "keep": OFFERS[move]}
        return None

    def scores(self) -> Dict[str, float]:
        if not self.deal:
            return {a: 0.0 for a in self.agents()}
        return {
            a: sum(n * self.values[a][i] for i, n in self.deal[a].items()) / 10
            for a in self.agents()
        }

    def observe(self, agent: str) -> Dict[str, Any]:
        table = None
        if self.on_table:
            keep = self.on_table["keep"]
            gets = {i: POOL[i] - keep[i] for i in POOL}
            mine = self.on_table["by"] == agent
            table = {"by": self.on_table["by"], "you_would_get": keep if mine else gets}
        return {
            "pool": dict(POOL),
            "your_values": dict(self.values[agent]),
            "offer_on_table": table,
            "moves_so_far": [{"by": h["by"], "move": h["move"]} for h in self.history],
            "your_moves_left": self.moves_left(agent),
        }

    def outcome(self) -> Dict[str, Any]:
        return {"winners": list(self.winners), "scores": self.scores()}
