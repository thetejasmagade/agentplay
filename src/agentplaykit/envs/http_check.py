# SPDX-License-Identifier: MIT
"""`agentplaykit test <url>`: check a world server against the protocol and SPEC-001 (HTW-020)."""

from __future__ import annotations

import json
import random
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from agentplaykit.envs.http_world import Client, WorldServerError, validate
from agentplaykit.testkit import Check

MAX_STEPS = 500
NOT_A_MOVE = {"__not_a_move__": True}


def _legal(actions: Any, rng: random.Random) -> Tuple[bool, Any]:
    """A legal action from a list, or from a schema's enum; (False, None) when unknown."""
    if isinstance(actions, list) and actions:
        return True, rng.choice(actions)
    if isinstance(actions, dict) and isinstance(actions.get("enum"), list) and actions["enum"]:
        return True, rng.choice(actions["enum"])
    return False, None


class _Session:
    def __init__(self, client: Client, seed: int, config: Dict[str, Any]) -> None:
        self.client = client
        data = client.request("POST", "/sessions", {"seed": seed, "config": config})
        validate("session", data, "POST /sessions")
        self.id = str(data["session"])
        self.agents: List[str] = list(data["agents"])
        self.state: Dict[str, Any] = dict(data["state"])
        self.describe = data["describe"]

    def observe(self, agent: str) -> Dict[str, Any]:
        path = f"/sessions/{quote(self.id)}/observe?agent={quote(agent)}"
        data = self.client.request("GET", path)
        validate("observe", data, "GET /sessions/{s}/observe")
        return dict(data)

    def step(self, agent: str, action: Any, turn: Optional[int] = None) -> Dict[str, Any]:
        body = {
            "agent": agent,
            "action": action,
            "turn": self.state["turn"] if turn is None else turn,
        }
        data = self.client.request("POST", f"/sessions/{quote(self.id)}/step", body)
        validate("step", data, "POST /sessions/{s}/step")
        self.state = dict(data["state"])
        return dict(data["result"])

    def delete(self) -> None:
        self.client.request("DELETE", f"/sessions/{quote(self.id)}")


def _play(session: _Session, seed: int) -> List[Any]:
    """Random legal moves until done; the trace of everything seen."""
    rng = random.Random(seed)
    trace: List[Any] = []
    for _ in range(MAX_STEPS):
        if session.state["done"]:
            trace.append(("outcome", session.state["outcome"]))
            break
        agent = session.state["to_act"][0]
        view = session.observe(agent)
        trace.append(("observe", agent, view["observation"], view["actions"]))
        known, action = _legal(view["actions"], rng)
        if not known:
            trace.append(("stop", "actions are a schema without an enum"))
            break
        trace.append(("step", agent, action, session.step(agent, action)))
    return trace


def check_server(url: str, config: Optional[Dict[str, Any]] = None, seeds: int = 3) -> List[Check]:
    """One Check per rule, with the requirement ID (HTW-020)."""
    world_config = dict(config or {})
    client = Client(url, {})
    checks: List[Check] = []

    def run(cid: str, text: str, fn: Callable[[], str]) -> bool:
        try:
            detail = fn()
        except WorldServerError as exc:
            checks.append(Check(cid, text, False, exc.what))
            return False
        except Exception as exc:  # a broken answer the schema let through
            checks.append(Check(cid, text, False, f"{type(exc).__name__}: {exc}"))
            return False
        checks.append(Check(cid, text, True, detail))
        return True

    def handshake() -> str:
        hello = client.handshake()
        return f"{hello['name']} {hello['version']}, protocol {hello['protocol']}"

    if not run("HTW-002", "the handshake names protocol 1", handshake):
        return checks

    def schema() -> str:
        s = _Session(client, 0, world_config)
        if not s.state["to_act"] and not s.state["done"]:
            raise WorldServerError("to_act is empty but done is false (ENV-005)")
        s.delete()
        return f"agents {', '.join(s.agents)}"

    if not run("HTW-003", "a session's answers follow the protocol schema", schema):
        return checks

    def deterministic() -> str:
        for seed in range(seeds):
            a, b = _Session(client, seed, world_config), _Session(client, seed, world_config)
            ta, tb = _play(a, seed), _play(b, seed)
            a.delete()
            b.delete()
            if json.dumps(ta, sort_keys=True) != json.dumps(tb, sort_keys=True):
                raise WorldServerError(f"seed {seed}: two sessions with the same moves differ")
        return f"{seeds} seeds"

    run("HTW-005", "same seed and moves give the same game (ENV-002)", deterministic)

    def ends() -> str:
        for seed in range(seeds):
            s = _Session(client, seed, world_config)
            trace = _play(s, seed)
            s.delete()
            if trace and trace[-1][0] == "stop":
                return "not played: " + str(trace[-1][1])
            if not trace or trace[-1][0] != "outcome":
                raise WorldServerError(f"seed {seed}: not done after {MAX_STEPS} moves")
        return "every game ends with winners and scores (ENV-015)"

    run("HTW-005", "random legal moves reach an outcome", ends)

    def observe_pure() -> str:
        s = _Session(client, 1, world_config)
        agent = s.state["to_act"][0] if s.state["to_act"] else s.agents[0]
        first, second = s.observe(agent), s.observe(agent)
        s.delete()
        if first != second:
            raise WorldServerError("observing twice gave different answers (ENV-009)")
        return ""

    run("HTW-005", "observe does not change the state (ENV-009)", observe_pure)

    def illegal() -> str:
        s = _Session(client, 2, world_config)
        if s.state["done"]:
            return "the game starts done"
        agent = s.state["to_act"][0]
        before, turn = s.observe(agent), s.state["turn"]
        bad = s.step(agent, NOT_A_MOVE)
        after = s.observe(agent)
        stale = s.step(agent, _legal(before["actions"], random.Random(0))[1], turn=turn + 7)
        again = s.observe(agent)
        s.delete()
        if bad["ok"] or not bad["error"]:
            raise WorldServerError("an illegal move was accepted, or had no error (ENV-012)")
        if stale["ok"]:
            raise WorldServerError("a step with a stale turn was accepted (HTW-004)")
        if not (before == after == again) or s.state["turn"] != turn:
            raise WorldServerError("a refused step changed the state")
        return ""

    run("HTW-004", "illegal and stale steps are refused and change nothing", illegal)

    def wrong_turn() -> str:
        s = _Session(client, 3, world_config)
        if s.state["done"] or len(s.agents) < 2:
            s.delete()
            return "one agent: nothing to check"
        waiting = [a for a in s.agents if a not in s.state["to_act"]]
        if not waiting:
            s.delete()
            return "everyone acts at once"
        view = s.observe(s.state["to_act"][0])
        result = s.step(waiting[0], _legal(view["actions"], random.Random(0))[1])
        s.delete()
        if result["ok"]:
            raise WorldServerError(f"{waiting[0]} moved out of turn (ENV-011)")
        return ""

    run("HTW-005", "only an agent in to_act may move (ENV-011)", wrong_turn)

    def independent() -> str:
        a, b = _Session(client, 4, world_config), _Session(client, 4, world_config)
        if a.state["done"]:
            return ""
        agent = b.state["to_act"][0]
        before = b.observe(agent)
        _play(a, 4)
        after = b.observe(agent)
        a.delete()
        b.delete()
        if before != after:
            raise WorldServerError("playing one session changed another")
        return ""

    run("HTW-020", "sessions do not affect each other", independent)
    return checks


__all__ = ["check_server"]
