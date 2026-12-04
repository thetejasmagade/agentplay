# SPDX-License-Identifier: MIT
"""Conformance kit for plugin authors (SPEC-007 CLI-009): `agentplaykit test my_world.py`.

Checks a world against SPEC-001, determinism under seeds and log validity; checks an
agent's replies, capabilities and determinism while it plays a world.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import random
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Type, Union

from agentplaykit.core import (
    Agent,
    AgentError,
    Environment,
    Limits,
    ensure_plain,
    read_log,
    run_episode,
    validate_log,
)

ILLEGAL = "__agentplaykit_illegal__"
GARBAGE: List[Any] = [None, "", -1, 10**9, 1.5, True, [], {}, [0], {"x": 1}, ILLEGAL]
MAX_PLAY = 1000


@dataclass
class Check:
    id: str
    text: str
    ok: bool
    detail: str = ""

    def __str__(self) -> str:
        line = f"{'ok' if self.ok else 'FAIL':<5}{self.id} {self.text}"
        return line + (f": {self.detail}" if self.detail else "")


class _SkippedError(Exception):
    pass


# Short, varied texts for worlds whose move is free text (SPEC-017 WLD-009)
TEXTS = [
    "I agree.",
    "No, I disagree, and here is why: the evidence points the other way.",
    "Let me make an offer: we split it evenly.",
    "Short answer: yes.",
    "This is a longer reply that explains a position in a few clauses, so that worlds which "
    "check length have something to measure.",
]


def illegal_probe(world: Environment, agent: str) -> Any:
    """A value the world must reject: its declared `illegal_example`, a number for worlds whose
    move is free text, else a sentinel string (SPEC-017 WLD-010)."""
    declared = world.describe().get("illegal_example")
    if declared is not None:
        return declared
    actions = world.actions(agent)
    if isinstance(actions, dict) and actions.get("type") == "string":
        return 12345
    return ILLEGAL


def sample(actions: Any, rng: random.Random) -> Tuple[bool, Any]:
    """A random legal-looking action from a list or a simple JSON Schema."""
    if isinstance(actions, list):
        return (True, rng.choice(actions)) if actions else (False, None)
    if isinstance(actions, dict) and actions.get("type") == "string":
        examples = actions.get("examples")
        pool = [e for e in examples if isinstance(e, str)] if isinstance(examples, list) else []
        low, high = int(actions.get("minLength", 0)), actions.get("maxLength")
        pool = pool or [s for s in TEXTS if len(s) >= low and (high is None or len(s) <= int(high))]
        return (True, rng.choice(pool)) if pool else (False, None)
    if isinstance(actions, dict):
        if isinstance(actions.get("enum"), list) and actions["enum"]:
            return True, rng.choice(actions["enum"])
        if actions.get("type") == "integer" and "minimum" in actions and "maximum" in actions:
            return True, rng.randint(int(actions["minimum"]), int(actions["maximum"]))
        if actions.get("type") == "boolean":
            return True, rng.random() < 0.5
    return False, None


class SamplerAgent(Agent):
    """Plays random legal actions, deterministically from its seed."""

    kind = "testkit"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        ok, action = sample(request.get("actions"), self.rng)
        if not ok:
            raise AgentError("cannot sample this action schema")
        return {"action": action}


def _state(w: Environment) -> str:
    return json.dumps(
        {"obs": [w.observe(a) for a in w.agents()], "to_act": w.to_act(), "done": w.done()},
        sort_keys=True,
        default=repr,
    )


def _play(
    w: Environment, rng: random.Random, on_step: Optional[Callable[[], None]] = None
) -> Tuple[List[str], bool]:
    """Random legal play. Returns (state trace, whether every action could be sampled)."""
    trace = [_state(w)]
    for _ in range(MAX_PLAY):
        if w.done():
            break
        agent = w.to_act()[0]
        ok, action = sample(w.actions(agent), rng)
        if not ok:
            return trace, False
        w.step(agent, action)
        trace.append(_state(w))
        if on_step:
            on_step()
    return trace, True


def _run(checks: List[Check], cid: str, text: str, fn: Callable[[], Optional[str]]) -> bool:
    try:
        note = fn()
        checks.append(Check(cid, text, True, note or ""))
        return True
    except _SkippedError as exc:
        checks.append(Check(cid, text, True, f"skipped: {exc}"))
        return True
    except AssertionError as exc:
        checks.append(Check(cid, text, False, str(exc) or "assertion failed"))
    except Exception as exc:  # noqa: BLE001 - every failure becomes a reported check
        checks.append(Check(cid, text, False, f"{type(exc).__name__}: {exc}"))
    return False


def check_world(world_cls: Type[Environment], seeds: int = 5) -> List[Check]:
    checks: List[Check] = []

    def fresh(seed: int = 0) -> Environment:
        w = world_cls()
        w.reset(seed)
        return w

    if not _run(
        checks, "ENV-001", "can be created with no config and reset", lambda: (fresh(), None)[1]
    ):
        return checks

    def env001() -> None:
        w = fresh(1)
        start = _state(w)
        _play(w, random.Random(0))
        w.reset(1)
        assert _state(w) == start, "state after reset differs from a fresh episode"

    def env002() -> None:
        for seed in range(seeds):
            a, b = fresh(seed), fresh(seed)
            assert _play(a, random.Random(seed))[0] == _play(b, random.Random(seed))[0], (
                f"seed {seed}: two episodes with the same actions differ"
            )

    def env003() -> None:
        w = fresh()
        ids = w.agents()
        assert ids and all(isinstance(i, str) and i for i in ids), (
            "agents() must be non-empty strings"
        )
        assert len(set(ids)) == len(ids), "agent ids must be unique"
        _play(w, random.Random(0))
        assert w.agents() == ids, "agents() changed during the episode"

    def env005_006() -> Optional[str]:
        w = fresh(2)
        simultaneous = bool(w.describe().get("simultaneous"))

        def check_turn() -> None:
            assert (w.to_act() == []) == w.done(), "to_act() must be empty exactly when done()"
            if not w.done() and not simultaneous:
                assert len(w.to_act()) == 1, "a sequential world must have one agent to act"

        check_turn()
        _, sampled = _play(w, random.Random(2), check_turn)
        return None if sampled else "partly skipped: actions could not be sampled"

    def env007_009() -> None:
        w = fresh()
        before = _state(w)
        for agent in w.agents():
            ensure_plain(w.observe(agent), "observe")
            acts = w.actions(agent)
            assert isinstance(acts, (list, dict)), (
                "actions() must be a list or a JSON Schema object"
            )
            ensure_plain(acts, "actions")
        assert _state(w) == before, "observe() or actions() changed the state"

    def env010() -> None:
        w = fresh()
        agent = w.to_act()[0]
        ok, action = sample(w.actions(agent), random.Random(0))
        if not ok:
            raise _SkippedError("actions could not be sampled")
        r = w.step(agent, action)
        assert set(r) == {"ok", "error", "done", "rewards", "info"}, (
            f"step() returned keys {sorted(r)}"
        )
        ensure_plain(r, "step")

    def env011() -> None:
        w = fresh()
        before = _state(w)
        r = w.step("__nobody__", ILLEGAL)
        assert r["ok"] is False and r["error"], "an unknown agent must be rejected with an error"
        assert _state(w) == before, "rejecting an unknown agent changed the state"

    def env012() -> None:
        w = fresh()
        agent = w.to_act()[0]
        before = _state(w)
        r = w.step(agent, illegal_probe(w, agent))
        assert r["ok"] is False and r["error"], "an illegal action must be rejected with an error"
        assert _state(w) == before, "an illegal action changed the state"

    def env014() -> None:
        for seed in range(seeds):
            w, rng = fresh(seed), random.Random(seed)
            for _ in range(40):
                agents = w.agents() + ["__nobody__"]
                before = _state(w)
                r = w.step(rng.choice(agents), rng.choice(GARBAGE))
                if not r["ok"]:
                    assert _state(w) == before, f"a rejected step changed the state (seed {seed})"

    def env015() -> Optional[str]:
        w = fresh(3)
        _play(w, random.Random(3))
        if not w.done():
            raise _SkippedError(f"the episode did not end within {MAX_PLAY} random moves")
        out = w.outcome()
        ensure_plain(out, "outcome")
        assert set(out.get("winners", [])) <= set(w.agents()), "winners must be agent ids"
        assert set(out.get("scores", {})) == set(w.agents()), "scores must cover every agent"
        return None

    def env017() -> None:
        d = fresh().describe()
        missing = {"name", "version", "rules", "simultaneous"} - set(d)
        assert not missing, f"describe() lacks {sorted(missing)}"
        ensure_plain(d, "describe")

    def log004() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for seed in range(min(seeds, 3)):
                w = world_cls()
                w.reset(seed)
                agents = {a: SamplerAgent() for a in w.agents()}
                path = Path(tmp) / f"{seed}.jsonl"
                r = run_episode(world_cls(), agents, seed=seed, log_path=path)
                assert r.reason != "world_error", f"seed {seed}: {r.error}"
                problems = validate_log(path)
                assert not problems, f"seed {seed}: {problems[0]}"

    _run(checks, "ENV-001", "reset discards earlier state", env001)
    _run(checks, "ENV-002", f"deterministic under {seeds} seeds", env002)
    _run(checks, "ENV-003", "agents are fixed, unique, non-empty", env003)
    _run(checks, "ENV-005", "to_act is empty exactly when done; turn mode respected", env005_006)
    _run(checks, "ENV-007", "observe and actions are plain data and change nothing", env007_009)
    _run(checks, "ENV-010", "step returns ok, error, done, rewards, info", env010)
    _run(checks, "ENV-011", "an agent out of turn is rejected without change", env011)
    _run(checks, "ENV-012", "an illegal action is rejected without change", env012)
    _run(checks, "ENV-014", "step never raises on odd agent input", env014)
    _run(checks, "ENV-015", "outcome names winners and scores every agent", env015)
    _run(checks, "ENV-017", "describe has name, version, rules, simultaneous", env017)
    _run(checks, "LOG-004", "episodes write logs that validate", log004)
    return checks


def check_agent(
    agent_cls: Type[Agent], world_cls: Type[Environment], seeds: int = 3
) -> List[Check]:
    checks: List[Check] = []
    try:
        agent_cls({})
    except Exception as exc:  # noqa: BLE001
        checks.append(
            Check(
                "AGT-001",
                "can be created",
                False,
                f"could not create it with an empty config: {exc}",
            )
        )
        return checks

    actions: Dict[int, List[List[Any]]] = {}
    with tempfile.TemporaryDirectory() as tmp:

        def play(seed: int, n: int) -> Path:
            w = world_cls()
            w.reset(seed)
            seats = {a: agent_cls({}) for a in w.agents()}
            path = Path(tmp) / f"{seed}-{n}.jsonl"
            run_episode(world_cls(), seats, seed=seed, log_path=path)
            actions.setdefault(seed, []).append(
                [e["action"] for e in read_log(path).events if e["type"] == "action"]
            )
            return path

        def agt001() -> None:
            for seed in range(seeds):
                evs = read_log(play(seed, 1)).events
                errors = [e["message"] for e in evs if e["type"] == "agent_error"]
                assert not errors, f"seed {seed}: {errors[0]}"
                rejected = [e["error"] for e in evs if e["type"] == "step_result" and not e["ok"]]
                assert not rejected, f"seed {seed}: illegal action: {rejected[0]}"

        def agt006() -> None:
            caps = agent_cls({}).capabilities()
            assert isinstance(caps, dict) and {"tool_calls", "vision", "json_mode"} <= set(caps), (
                "capabilities() must name tool_calls, vision and json_mode"
            )
            assert all(isinstance(v, bool) for v in caps.values()), (
                "capability values must be booleans"
            )

        def agt007() -> None:
            for seed in range(seeds):
                if seed not in actions:
                    play(seed, 1)
                play(seed, 2)
                first, second = actions[seed][0], actions[seed][-1]
                assert first == second, f"seed {seed}: two runs chose different actions"

        def log004() -> None:
            for path in Path(tmp).glob("*.jsonl"):
                problems = validate_log(path)
                assert not problems, f"{path.name}: {problems[0]}"

        _run(checks, "AGT-001", f"replies with legal actions in {world_cls.name}", agt001)
        _run(checks, "AGT-006", "declares capabilities", agt006)
        _run(checks, "AGT-007", "deterministic under the same seed", agt007)
        _run(checks, "LOG-004", "its episodes write logs that validate", log004)
    return checks


def load_classes(path: Union[str, Path]) -> List[Tuple[type, str]]:
    """Public Environment and Agent subclasses defined in a file, in order."""
    path = Path(path).resolve()
    name = "agentplaykit_test_" + hashlib.sha1(str(path).encode()).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    found: List[Tuple[type, str]] = []
    for value in vars(module).values():
        if (
            not isinstance(value, type)
            or value.__module__ != name
            or value.__name__.startswith("_")
        ):
            continue
        if inspect.isabstract(value):
            continue
        if issubclass(value, Environment):
            found.append((value, "world"))
        elif issubclass(value, Agent):
            found.append((value, "agent"))
    return found


def resolve_world(world: str) -> Type[Environment]:
    from agentplaykit.registry import REGISTRY

    if world.endswith(".py") or ".py:" in world:
        cls = REGISTRY.load(REGISTRY.file_entry("env", world))
    else:
        entry = REGISTRY.find("env", world)
        if entry is None:
            raise ValueError(f'unknown world "{world}"; run `agentplaykit env list`')
        cls = REGISTRY.load(entry)
    if not (isinstance(cls, type) and issubclass(cls, Environment)):
        raise ValueError(f"{world} is not a world")
    return cls


def check_file(path: Union[str, Path], world: str = "blank", seeds: int = 5) -> List[Check]:
    checks: List[Check] = []
    for cls, kind in load_classes(path):
        if kind == "world":
            checks += check_world(cls, seeds)
        else:
            checks += check_agent(cls, resolve_world(world), seeds)
    return checks


# ---------------- the sloppy model (SPEC-018 SCF-007..011) ----------------

MISTAKES = (
    "word_only",
    "too_long",
    "prose",
    "wrong_key",
    "fenced",
    "wrong_type",
    "empty",
    "repeat",
    "ambiguous",
)
HINT_WORDS = ("legal", "example", "like", "valid", "must be", "send", "use ", "reply", "{")


class SloppyModel(Agent):
    """A test double that writes raw model text, sometimes with the mistakes small models make,
    and reads it with the same parser as real model agents (SCF-007, SCF-008).

    Config: `mistakes` (a list from MISTAKES; default all), `rate` (default 0.5),
    `recover_after` (default 2: after that many mistakes in a row it sends a valid move),
    `constrain` (true: constrained output, so only the `repeat` mistake is left, REL-015) and
    `strict_replies` (read replies without the lenient readings, REL-008).
    """

    kind = "sloppy"
    constrains = True

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        mistakes = list(self.config.get("mistakes") or MISTAKES)
        unknown = [m for m in mistakes if m not in MISTAKES]
        if unknown:
            raise ValueError(f"unknown mistakes {unknown}; use some of {', '.join(MISTAKES)}")
        self.constrain = bool(self.config.get("constrain", False))
        self.strict = bool(self.config.get("strict_replies", False))
        if self.constrain:  # constrained output cannot have format mistakes (REL-015)
            mistakes = [m for m in mistakes if m == "repeat"]
        self.mistakes = mistakes
        self.rate = float(self.config.get("rate", 0.5))
        self.recover_after = int(self.config.get("recover_after", 2))
        self.reset(0, "sloppy")

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)
        self.streak = 0
        self.previous: Any = None
        self.last_mistake: Optional[str] = None

    def text(self, mistake: Optional[str], move: Any, actions: Any) -> str:
        """The raw text a model with this mistake would write."""
        if mistake == "word_only":
            word = self.rng.choice(["argument", "move", "answer"])
            return json.dumps({"action": word, "say": [{"to": "*", "text": str(move)}]})
        if mistake == "too_long":
            limit = actions.get("maxLength") if isinstance(actions, dict) else None
            target = 2 * int(limit) if limit else 2000
            unit = f"{move} "
            return json.dumps({"action": (unit * (target // max(1, len(unit)) + 1)).strip()})
        if mistake == "prose":
            return f"I think I will play {move}, because it looks like a good idea."
        if mistake == "wrong_key":
            return json.dumps({"move": move})
        if mistake == "fenced":
            fenced = json.dumps({"action": move})
            return f"Sure! Here is my move:\n```json\n{fenced}\n```\nGood luck!"
        if mistake == "wrong_type":
            if isinstance(move, bool) or not isinstance(move, (int, float)):
                return json.dumps({"action": 42})
            return json.dumps({"action": str(move)})
        if mistake == "empty":
            return json.dumps({"action": ""})
        if mistake == "ambiguous":
            others = [a for a in actions if a != move] if isinstance(actions, list) else []
            if others:
                return f"Either {move} or {self.rng.choice(others)} would work here."
            return "I am not sure what to play here."
        if mistake == "repeat" and self.previous is not None:
            return json.dumps({"action": self.previous})
        return json.dumps({"action": move})

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        from agentplaykit.agents.prompting import parse_text_reply

        actions = request.get("actions")
        ok, move = sample(actions, self.rng)
        if not ok:
            move = "move"
        mistake = None
        if self.mistakes and self.streak < self.recover_after and self.rng.random() < self.rate:
            mistake = self.rng.choice(self.mistakes)
            self.streak += 1
        else:
            self.streak = 0
        self.last_mistake = mistake
        reply = parse_text_reply(self.text(mistake, move, actions), actions, self.strict)
        self.previous = reply.get("action")
        reply["usage"] = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        reply["meta"] = {
            **(reply.get("meta") or {}),
            "provider": "testkit",
            "model": "sloppy",
            "mode": "text",
        }
        return reply

    def capabilities(self) -> Dict[str, bool]:
        caps = super().capabilities()
        if self.constrain:
            caps["constrained"] = True
        return caps


@dataclass
class SloppyResult:
    """How a world coped with one kind of mistake (SCF-010, SCF-011)."""

    mistake: str
    games: int
    finished: int
    forfeits: int
    failed: int
    errors: List[str]
    unhelpful: List[str]

    def __str__(self) -> str:
        line = f"{self.mistake:<11} {self.finished} finished, {self.forfeits} forfeits"
        if self.failed:
            line += f", {self.failed} failed"
        for error in self.unhelpful[:3]:
            line += f'\n            error: "{error}"  <- does not say what a valid move looks like'
        return line


def helpful(error: str) -> bool:
    """Whether an error text tells the model what a valid move looks like (SCF-010)."""
    lowered = error.lower()
    return any(word in lowered for word in HINT_WORDS)


def run_with_sloppy_models(
    world: Union[Type[Environment], Callable[[], Environment]],
    mistakes: Optional[List[str]] = None,
    seeds: int = 5,
    rate: float = 0.5,
    limits: Optional[Limits] = None,
) -> List[SloppyResult]:
    """Play `world` against sloppy models for each mistake, and report what happened (SCF-011).

    `world` is a world class, or a function that returns a new world.
    """
    results: List[SloppyResult] = []
    with tempfile.TemporaryDirectory() as tmp:
        for mistake in mistakes or list(MISTAKES):
            finished = forfeits = failed = 0
            errors: List[str] = []
            for seed in range(seeds):
                w = world()
                w.reset(seed)
                agents: Dict[str, Agent] = {
                    a: SloppyModel({"mistakes": [mistake], "rate": rate}) for a in w.agents()
                }
                log = Path(tmp) / f"{mistake}-{seed}.jsonl"
                result = run_episode(
                    world(), agents, seed=seed, log_path=log, limits=limits or Limits()
                )
                finished += result.reason == "finished"
                forfeits += result.reason == "forfeit"
                failed += result.reason in ("world_error", "aborted")
                for event in read_log(log).events:
                    error = event.get("error") if event["type"] == "step_result" else None
                    if error and not event["ok"] and error not in errors:
                        errors.append(str(error))
            results.append(
                SloppyResult(
                    mistake,
                    seeds,
                    finished,
                    forfeits,
                    failed,
                    errors,
                    [e for e in errors if not helpful(e)],
                )
            )
    return results
