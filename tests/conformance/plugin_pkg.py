# SPDX-License-Identifier: MIT
"""A fake third-party plugin module, loaded through fake entry points."""

from typing import Any, Dict

from agentplaykit.core import Agent
from agentplaykit.envs.blank import Blank


class World(Blank):
    name = "plug"


class Bot(Agent):
    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": "pass"}
