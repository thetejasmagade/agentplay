# SPDX-License-Identifier: MIT
"""Environment base class (SPEC-001).

Subclasses implement `reset`, `agents`, `done`, `to_act`, `observe`, `actions`,
`check`, `apply` and `outcome`. The base class provides `step`, which enforces
ENV-004, ENV-011 to ENV-014, so worlds only describe their rules.
"""

from __future__ import annotations

import abc
from typing import Any, Dict, List, Optional


def step_result(
    ok: bool,
    error: Optional[str] = None,
    done: bool = False,
    rewards: Optional[Dict[str, float]] = None,
    info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a StepResult (ENV-010)."""
    return {"ok": ok, "error": error, "done": done, "rewards": rewards or {}, "info": info or {}}


class Environment(abc.ABC):
    """A world agents act in. See specs/SPEC-001-environment.md."""

    name: str = "unnamed"
    version: str = "0"
    rules: str = ""
    simultaneous: bool = False
    chat: bool = True  # SPEC-008 MSG-008: False rejects all messages
    view: Optional[Dict[str, Any]] = None  # ENV-019: drawing hint for viewers (SPEC-012)
    decided_by: Optional[str] = None  # ENV-020: "judge" when no rule-based winner exists
    behaviours: Optional[Dict[str, str]] = None  # ENV-021: label -> definition (SPEC-021)
    analyst: Any = None  # ENV-022: a class that values moves from logs (SPEC-022)
    analysis: Optional[Dict[str, Any]] = None  # ENV-022: blunder_threshold, values, ...
    best_responses: Optional[Dict[str, str]] = None  # ENV-022: opponent move -> its answer

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

    # ---- lifecycle (ENV-001..004) ----
    @abc.abstractmethod
    def reset(self, seed: int) -> None:
        """Start a new episode; all randomness must derive from `seed`."""

    @abc.abstractmethod
    def agents(self) -> List[str]:
        """Agent IDs, fixed for the episode."""

    @abc.abstractmethod
    def done(self) -> bool:
        """True once the episode has ended."""

    # ---- turns (ENV-005, ENV-006) ----
    @abc.abstractmethod
    def to_act(self) -> List[str]:
        """Agents allowed to act now; empty if and only if done."""

    # ---- views (ENV-007..009) ----
    @abc.abstractmethod
    def observe(self, agent: str) -> Dict[str, Any]:
        """What `agent` may see now. Must not change state."""

    @abc.abstractmethod
    def actions(self, agent: str) -> Any:
        """Legal actions for `agent` now: a list, or a JSON Schema dict."""

    # ---- rules, used by step ----
    @abc.abstractmethod
    def check(self, agent: str, action: Any) -> Optional[str]:
        """Return None if `action` is legal, else an error naming the problem and legal choices.

        Must not change state. Exceptions raised here on odd input are treated as
        illegal actions (ENV-014).
        """

    @abc.abstractmethod
    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        """Apply a legal action. May return {"rewards": ..., "info": ...}."""

    @abc.abstractmethod
    def outcome(self) -> Dict[str, Any]:
        """{"winners": [...], "scores": {agent: number}} once done (ENV-015)."""

    # ---- provided ----
    def step(self, agent: str, action: Any) -> Dict[str, Any]:
        """Apply `action` for `agent` (ENV-010..014). Never raises on agent input."""
        if self.done():
            return step_result(False, "the episode is over", done=True)
        if agent not in self.to_act():
            return step_result(False, f"it is not {agent!r}'s turn; to act: {self.to_act()}")
        try:
            error = self.check(agent, action)
        except Exception as exc:  # odd agent input must not crash the world (ENV-014)
            error = f"invalid action {action!r}: {exc}"
        if error is not None:
            return step_result(False, error)
        extra = self.apply(agent, action) or {}
        return step_result(True, None, self.done(), extra.get("rewards"), extra.get("info"))

    def forfeit(self, agent: str) -> Dict[str, Any]:
        """Outcome when `agent` forfeits (RUN-009). Default: everyone else wins."""
        others = [a for a in self.agents() if a != agent]
        return {"winners": others, "scores": {a: 0.0 if a == agent else 1.0 for a in self.agents()}}

    def describe(self) -> Dict[str, Any]:
        """Name, version, rules text, turn mode (ENV-017), and the optional view hint (ENV-019),
        behaviours (ENV-021), analysis and best responses (ENV-022)."""
        description: Dict[str, Any] = {
            "name": self.name,
            "version": self.version,
            "rules": self.rules,
            "simultaneous": self.simultaneous,
            "chat": self.chat,
        }
        if self.view is not None:
            description["view"] = dict(self.view)
        if self.decided_by is not None:
            description["decided_by"] = self.decided_by
        if self.behaviours:
            description["behaviours"] = dict(self.behaviours)
        if self.analysis is not None:
            description["analysis"] = dict(self.analysis)
        if self.best_responses:
            description["best_responses"] = dict(self.best_responses)
        return description
