# SPDX-License-Identifier: MIT
"""Small worlds and agents used by the conformance tests."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from agentplaykit.core import Agent, AgentError, Environment, ProviderError, read_log


class Counter(Environment):
    """One agent; never ends unless `goal` is set. Legal action: "inc"."""

    name = "counter"
    version = "1"

    def reset(self, seed: int) -> None:
        self.n = 0

    def agents(self) -> List[str]:
        return ["a"]

    def done(self) -> bool:
        goal = self.config.get("goal")
        return goal is not None and self.n >= goal

    def to_act(self) -> List[str]:
        return [] if self.done() else ["a"]

    def observe(self, agent: str) -> Dict[str, Any]:
        return {"n": self.n}

    def actions(self, agent: str) -> List[Any]:
        return ["inc"]

    def check(self, agent: str, action: Any) -> Optional[str]:
        return None if action == "inc" else f"unknown action {action!r}; legal: ['inc']"

    def apply(self, agent: str, action: Any) -> None:
        self.n += 1

    def outcome(self) -> Dict[str, Any]:
        return {"winners": ["a"], "scores": {"a": float(self.n)}}


class Duel(Counter):
    """Two agents taking turns; first to reach `goal` increments."""

    name = "duel"

    def reset(self, seed: int) -> None:
        self.n = 0
        self.turn = 0

    def agents(self) -> List[str]:
        return ["a", "b"]

    def to_act(self) -> List[str]:
        return [] if self.done() else [self.agents()[self.turn % 2]]

    def apply(self, agent: str, action: Any) -> None:
        self.n += 1
        self.turn += 1

    def outcome(self) -> Dict[str, Any]:
        last = self.agents()[(self.turn - 1) % 2]
        return {"winners": [last], "scores": {a: float(a == last) for a in self.agents()}}


class Scripted(Agent):
    """Replies with the given actions in order, then repeats the last one."""

    kind = "test"

    def __init__(self, *actions: Any, **reply_extra: Any) -> None:
        self.actions = list(actions) or ["inc"]
        self.extra = reply_extra
        self.requests: List[Dict[str, Any]] = []
        self.reset_calls: List[Any] = []

    def reset(self, seed: int, agent_id: str) -> None:
        self.reset_calls.append((seed, agent_id))
        self._it: Iterator[Any] = itertools.chain(self.actions, itertools.repeat(self.actions[-1]))

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.requests.append(request)
        return {"action": next(self._it), **self.extra}


class Raising(Agent):
    def __init__(self, exc: Callable[[], Exception]) -> None:
        self.exc = exc

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        raise self.exc()


def provider_down() -> Exception:
    return ProviderError("503 from endpoint", retryable=False)


def bad_output() -> Exception:
    return AgentError("could not parse a move")


def events(path: Path) -> List[Dict[str, Any]]:
    return read_log(path).events


def types(path: Path) -> List[str]:
    return [e["type"] for e in events(path)]


def last(path: Path, type_: str) -> Dict[str, Any]:
    return [e for e in events(path) if e["type"] == type_][-1]


def raw_lines(path: Path) -> List[str]:
    return path.read_text(encoding="utf-8").split("\n")


def dumps(x: Any) -> str:
    return json.dumps(x, sort_keys=True)
