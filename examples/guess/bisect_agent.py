# SPDX-License-Identifier: MIT
"""A complete new agent in under 30 lines: always guess the middle of what is left."""

from typing import Any, Dict

from agentplaykit.core import Agent


class Bisect(Agent):
    kind = "scripted"

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        low, high = 1, obs["high"]
        for guess, hint in obs["history"]:
            if hint == "higher":
                low = guess + 1
            elif hint == "lower":
                high = guess - 1
        return {"action": (low + high) // 2}
