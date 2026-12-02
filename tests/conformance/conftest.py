# SPDX-License-Identifier: MIT
from __future__ import annotations

from typing import Callable, List

import pytest

from agentplaykit.core import Environment
from agentplaykit.envs.blank import Blank
from agentplaykit.envs.chess import Chess
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe

from .helpers import Counter, Duel

# Every built-in world must pass the SPEC-001 conformance tests.
WORLDS: List[Callable[[], Environment]] = [
    TicTacToe,
    Blank,
    RPS,
    lambda: RPS({"rounds": 5}),
    Chess,
    lambda: Chess({"players": ["a", "b"], "max_moves": 10, "at_limit": "material"}),
    lambda: Blank({"agents": ["a", "b", "c"], "turns": 7}),
    lambda: Counter({"goal": 5}),
    lambda: Duel({"goal": 6}),
]


@pytest.fixture(params=WORLDS, ids=lambda f: f().describe()["name"])
def make_world(request: pytest.FixtureRequest) -> Callable[[], Environment]:
    factory: Callable[[], Environment] = request.param
    return factory
