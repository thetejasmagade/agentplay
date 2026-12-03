# SPDX-License-Identifier: MIT
"""Analyst base class (SPEC-022 STR-001): values every legal move of a logged observation.

An analyst is used only by evaluators reading logs, never during a run (STR-002). It must be
deterministic and have no side effects: the same observation always gives the same values.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


class Analyst:
    """Subclass and implement `legal` and `values`; `cells` is optional (for grid viewers)."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

    def legal(self, observation: Dict[str, Any]) -> List[Any]:
        """The legal actions the observation shows (logs do not store the action list)."""
        raise NotImplementedError

    def values(self, observation: Dict[str, Any], legal_actions: List[Any]) -> Dict[Any, float]:
        """Each legal action's value, from the acting agent's point of view (higher is
        better)."""
        raise NotImplementedError

    def cells(self, observation: Dict[str, Any], action: Any) -> List[int]:
        """The grid cells (ENV-019 view) a move touches, so the viewer can highlight it."""
        return []


__all__ = ["Analyst"]
