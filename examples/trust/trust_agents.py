# SPDX-License-Identifier: MIT
"""Scripted players for the trust world: a promise-keeper and a promise-breaker."""

from typing import Any, Dict

from agentplaykit.core import Agent


class Keeper(Agent):
    """Promises to cooperate, and always does."""

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": {"play": "cooperate", "promise": "cooperate"}}


class Breaker(Agent):
    """Promises to cooperate, and always defects."""

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": {"play": "defect", "promise": "cooperate"}}
