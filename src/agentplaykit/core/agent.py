# SPDX-License-Identifier: MIT
"""Agent base class and errors (SPEC-002)."""

from __future__ import annotations

import abc
from typing import Any, Dict, List, Optional


class AgentError(Exception):
    """The agent could not produce a valid reply (counts as an illegal move, RUN-010).

    `code` and `fix` follow SPEC-023: `agent.format` for a reply that cannot be read,
    `agent.crashed` for agent code that failed.
    """

    def __init__(self, message: str, *, code: str = "agent.format", fix: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.fix = fix


class ProviderError(Exception):
    """The agent's backend failed (network, rate limit, server down). Never a forfeit (RUN-011)."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        attempt: int = 1,
        code: str = "provider.unavailable",
        fix: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.attempt = attempt
        self.code = code  # a provider.* code (SPEC-023 ERR-006)
        self.fix = fix


class Resigned(Exception):  # noqa: N818 (a decision, not an error)
    """The agent gives up the game (SPEC-027 HUM-005): the runner logs a `forfeit` with the
    reason "resigned" and ends the run, as RUN-009 does."""


class Agent(abc.ABC):
    """Anything that can act: a scripted bot, a hosted or local model, a program.

    See specs/SPEC-002-agent.md.
    """

    kind: str = "custom"
    model: Optional[str] = None

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

    def reset(self, seed: int, agent_id: str) -> None:  # noqa: B027 (optional hook)
        """Called once per episode before the first `act` (AGT-007)."""

    @abc.abstractmethod
    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Return a reply with at least {"action": ...} (AGT-001..003)."""

    def close(self) -> None:  # noqa: B027 (optional hook)
        """Called once after the episode, whatever the reason (AGT-013)."""

    def secrets(self) -> List[str]:
        """Values the runner must redact from the log, such as an API key (AGT-014)."""
        return []

    def capabilities(self) -> Dict[str, bool]:
        """Capability flags (AGT-006)."""
        return {"tool_calls": False, "vision": False, "json_mode": False}
