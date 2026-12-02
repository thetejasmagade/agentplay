# SPDX-License-Identifier: MIT
"""Agent wrappers: add behaviour to any agent without a new agent class (SPEC-016).

A wrapper sits between the runner and one agent. `before` may change what the agent sees;
`after` may change what it sends back. Wrappers stack: the first in the list is the outermost,
so its `before` runs first and its `after` runs last.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from agentplaykit.core.agent import Agent, AgentError
from agentplaykit.core.plain import PlainDataError, copy_plain, ensure_plain

FIXED = ("agent_id", "step", "actions", "limits")  # WRP-005: a wrapper may not change these
SEEN = ("observation", "rules", "notes", "inbox", "last_error")  # what it may change


class Wrapper:
    """Base class for wrappers (WRP-001). Both hooks return their input unchanged by default."""

    name: str = "wrapper"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

    def reset(self, seed: int, agent_id: str) -> None:  # noqa: B027 (optional hook)
        """Called once per episode, before the agent's first turn (WRP-003)."""

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Return the request the agent should see."""
        return request

    def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
        """Return the reply to send on. `request` is what the agent saw."""
        return reply


def _usage_numbers(reply: Dict[str, Any]) -> Tuple[float, float, Optional[float]]:
    usage = reply.get("usage") or {}
    cost = usage.get("cost_usd")
    number = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
    return (
        float(usage.get("input_tokens") or 0),
        float(usage.get("output_tokens") or 0),
        None if number is None else float(number),
    )


class WrappedAgent(Agent):
    """An agent with a stack of wrappers. It keeps the inner agent's identity (WRP-003)."""

    def __init__(self, inner: Agent, wrappers: Sequence[Tuple[str, Wrapper]]) -> None:
        super().__init__(inner.config)
        self.inner = inner
        self.stack: List[Tuple[str, Wrapper]] = list(wrappers)
        self.kind = inner.kind
        self.model = inner.model
        self.changed_by: Optional[str] = None  # the last wrapper that changed the action

    # ---- identity (WRP-003) ----
    def capabilities(self) -> Dict[str, bool]:
        return self.inner.capabilities()

    def secrets(self) -> List[str]:
        return self.inner.secrets()

    def close(self) -> None:
        self.inner.close()

    def reset(self, seed: int, agent_id: str) -> None:
        self.inner.reset(seed, agent_id)
        for _, wrapper in self.stack:
            wrapper.reset(seed, agent_id)

    def wrap_info(self) -> List[Dict[str, Any]]:
        """The stack as logged in run_start (WRP-010)."""
        return [{"name": name, "config": copy_plain(w.config)} for name, w in self.stack]

    # ---- the hooks (WRP-002, WRP-004..007) ----
    def prepare(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Run every `before` hook in order; return the request the agent will see."""
        seen: Dict[str, Any] = copy_plain(request)
        for name, wrapper in self.stack:
            try:
                changed = wrapper.before(copy_plain(seen))
            except Exception as exc:
                raise AgentError(f'wrapper "{name}" failed: {exc}', code="agent.crashed") from exc
            if not isinstance(changed, dict):
                raise AgentError(f'wrapper "{name}" must return the request as an object')
            for key in FIXED:
                if changed.get(key) != seen.get(key):
                    raise AgentError(f'wrapper "{name}" may not change "{key}" (WRP-005)')
            try:
                ensure_plain(changed, f'request from wrapper "{name}"')
            except PlainDataError as exc:
                raise AgentError(str(exc)) from exc
            seen = changed
        return seen

    def answer(self, seen: Dict[str, Any]) -> Dict[str, Any]:
        """Ask the inner agent with the seen request, then run every `after` hook in reverse."""
        self.changed_by = None
        reply = self.inner.act(copy_plain(seen))
        for name, wrapper in reversed(self.stack):
            before_usage = _usage_numbers(reply) if isinstance(reply, dict) else (0, 0, None)
            before_action = reply.get("action") if isinstance(reply, dict) else None
            try:
                changed = wrapper.after(copy_plain(seen), copy_plain(reply))
            except Exception as exc:
                raise AgentError(f'wrapper "{name}" failed: {exc}', code="agent.crashed") from exc
            if not isinstance(changed, dict) or "action" not in changed:
                raise AgentError(f'wrapper "{name}" must return a reply with an "action"')
            now = _usage_numbers(changed)
            if (
                now[0] < before_usage[0]
                or now[1] < before_usage[1]
                or (before_usage[2] is not None and (now[2] is None or now[2] < before_usage[2]))
            ):
                raise AgentError(f'wrapper "{name}" may not remove usage (WRP-006)')
            if changed.get("action") != before_action:
                self.changed_by = name
            reply = changed
        return reply

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self.answer(self.prepare(request))


def wrap(agent: Agent, wrappers: Sequence[Any]) -> Agent:
    """`agent` with `wrappers` around it (WRP-002). Each item is a Wrapper or (name, Wrapper)."""
    stack: List[Tuple[str, Wrapper]] = []
    for item in wrappers:
        if isinstance(item, tuple):
            name, wrapper = item
        else:
            wrapper = item
            name = getattr(wrapper, "name", None) or type(wrapper).__name__
        if not isinstance(wrapper, Wrapper):
            raise TypeError(f"{wrapper!r} is not a Wrapper")
        stack.append((str(name), wrapper))
    return WrappedAgent(agent, stack) if stack else agent


def seen_changes(request: Dict[str, Any], seen: Dict[str, Any]) -> Dict[str, Any]:
    """The fields of the seen request that differ from the world's request (WRP-010)."""
    return {k: seen.get(k) for k in SEEN if seen.get(k) != request.get(k)}


__all__ = ["Wrapper", "WrappedAgent", "seen_changes", "wrap"]
