# SPDX-License-Identifier: MIT
"""Episode runner (SPEC-004). The only code that connects worlds, agents and the log."""

from __future__ import annotations

import contextlib
import hashlib
import platform
import sys
import time
import traceback
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from agentplaykit import __version__
from agentplaykit.core.agent import Agent, AgentError, ProviderError, Resigned
from agentplaykit.core.bus import MessageBus
from agentplaykit.core.environment import Environment
from agentplaykit.core.errors import CATALOG, record
from agentplaykit.core.log import LOG_VERSION, PathLike, RunLogWriter, redact, utc_now
from agentplaykit.core.plain import PlainDataError, copy_plain, ensure_plain
from agentplaykit.core.wrapper import WrappedAgent, seen_changes

# How the reply parser found an action (LOG-027); the same names as agents.prompting.READINGS
READINGS = ("json", "tool", "text", "bare", "other_key", "list", "prose")


@dataclass
class Limits:
    """Run limits, on by default (RUN-005). `None` disables a limit."""

    max_steps: Optional[int] = 200
    max_seconds: Optional[float] = 600.0
    max_cost_usd: Optional[float] = 1.0
    max_illegal: int = 3
    max_message_chars: int = 500
    max_messages_per_turn: int = 3
    max_tokens: Optional[int] = 200_000  # applies only when an agent's cost is unknown (RUN-019)
    count_rejected_steps: bool = True  # False: max_steps counts accepted moves only (RUN-023)


def _same_world(world: Environment) -> Environment:
    return world


def _same_agent(agent_id: str, agent: Agent) -> Agent:
    return agent


@dataclass
class Hooks:
    """Sandbox hook points (SEC-006). A later phase can wrap the world or an agent in a proxy
    that runs it elsewhere (a container, another process). The defaults change nothing."""

    wrap_world: Callable[[Environment], Environment] = _same_world
    wrap_agent: Callable[[str, Agent], Agent] = _same_agent


@dataclass
class RunResult:
    reason: str
    outcome: Optional[Dict[str, Any]]
    steps: int
    total_cost_usd: float
    log_path: Path
    error: Optional[str] = None
    evals: List[Dict[str, Any]] = field(default_factory=list)  # filled by run_scenario
    explanation: Optional[Dict[str, Any]] = None  # why the run ended (SPEC-023 ERR-008)


class _WorldError(Exception):
    """A world failed; `where` names the file and line of the failure when known (ERR-008)."""

    def __init__(
        self,
        message: str,
        where: Optional[Dict[str, Any]] = None,
        what: str = "",
        code: str = "world.bug",
        fix: Optional[str] = None,
    ) -> None:
        super().__init__(message)  # the technical text, kept in run_end.error
        self.where = where
        self.what = what or message  # the plain sentence shown to people (ERR-003)
        self.code = code  # world.bug, or a world server's own code (SPEC-034 HTW-009)
        self.fix = fix


def _failure_place(exc: BaseException) -> Optional[Dict[str, Any]]:
    """The file and line where an exception was raised: the deepest frame of its traceback."""
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return None
    last = frames[-1]
    return {"file": last.filename, "line": last.lineno}


_LAST_LOG: List[Path] = []  # the log of the run in progress, for crash reports (ERR-013)


def last_log() -> Optional[Path]:
    """The log of the most recent run started in this process, if any."""
    return _LAST_LOG[-1] if _LAST_LOG else None


def derive_seed(seed: int, agent_id: str) -> int:
    """Deterministic per-agent seed from the run seed (RUN-004)."""
    digest = hashlib.sha256(f"{seed}:{agent_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") >> 1


def _versions() -> Dict[str, str]:
    return {
        "agentplaykit": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
    }


def _serving(agent: Agent) -> Dict[str, Any]:
    """`serving` for run_start when AgentPlay started the agent's model server (LOG-023)."""
    inner = agent.inner if isinstance(agent, WrappedAgent) else agent
    hook = getattr(inner, "serving_info", None)
    info = hook() if callable(hook) else None
    return {"serving": info} if isinstance(info, dict) else {}


class _Episode:
    def __init__(
        self,
        world: Environment,
        agents: Mapping[str, Agent],
        seed: int,
        limits: Limits,
        log: RunLogWriter,
        monotonic: Callable[[], float],
        scenario_sha256: str = "",
    ) -> None:
        self.scenario_sha256 = scenario_sha256
        self.world = world
        self.agents = agents
        self.seed = seed
        self.limits = limits
        self.log = log
        self.monotonic = monotonic
        self.steps = 0
        self.counted = 0  # steps that count toward max_steps (RUN-023)
        self.rejections: Dict[str, List[Tuple[str, str]]] = {}  # the current streak per agent
        self.limit: Optional[str] = None  # the limit.* code reached, if any
        self.desc: Dict[str, Any] = {}
        self.start = 0.0
        self.ended = False
        self.total_cost = 0.0
        self.total_tokens = 0
        self.cost_unknown: Set[str] = set()
        self.resigned: Optional[str] = None  # an agent that gave up (SPEC-027 HUM-005)
        self.illegal: Dict[str, int] = {}
        self.last_error: Dict[str, Optional[str]] = {}
        # The request each wrapped agent will see, or the wrapper error to report (SPEC-016)
        self.prepared: Dict[str, Any] = {}
        self.name = "world"
        self.labels: Dict[str, Dict[str, str]] = {}

    # -- world calls are wrapped so world bugs end the run cleanly (RUN-012, ENV-016)
    def call(self, method: str, *args: Any) -> Any:
        try:
            value = getattr(self.world, method)(*args)
            ensure_plain(value, f"{self.name}.{method}")
        except PlainDataError as exc:
            raise _WorldError(str(exc)) from exc
        except Exception as exc:
            code = getattr(exc, "code", None)
            if isinstance(code, str) and code.startswith(("world.", "environment.")):
                raise _WorldError(  # a world server's problem, with its own code and fix
                    f"{self.name}.{method}: {exc}", None, str(exc), code, getattr(exc, "fix", None)
                ) from exc
            raise _WorldError(
                f"{self.name}.{method} raised {type(exc).__name__}: {exc}",
                _failure_place(exc),
                f"the world's {method}() failed: {exc}",
            ) from exc
        return value

    def run(self) -> RunResult:
        start = self.monotonic()
        self.start = start
        try:
            desc = self.call("describe")
            self.name = desc.get("name", "world")
            self.call("reset", self.seed)
            world_agents: List[str] = self.call("agents")
        except _WorldError as exc:
            return self.finish(
                "world_error",
                None,
                start,
                error=str(exc),
                started=False,
                explanation=record(exc.code, exc.what, exc.fix, exc.where),
            )
        self.check_agents(world_agents)

        agent_info = []
        for aid in world_agents:
            agent = self.agents[aid]
            agent_seed = derive_seed(self.seed, aid)
            agent.reset(agent_seed, aid)
            agent_info.append(
                {
                    "id": aid,
                    "kind": agent.kind,
                    "model": agent.model,
                    "capabilities": agent.capabilities(),
                    "seed": agent_seed,
                    **({"wrap": agent.wrap_info()} if isinstance(agent, WrappedAgent) else {}),
                    **_serving(agent),
                    **{
                        k: v
                        for k, v in self.labels.get(aid, {}).items()
                        if k in ("use", "name") and isinstance(v, str)
                    },
                }
            )
            self.illegal[aid] = 0
            self.last_error[aid] = None
        self.bus = MessageBus(
            world_agents,
            enabled=bool(desc.get("chat", True)),
            max_chars=self.limits.max_message_chars,
            max_per_turn=self.limits.max_messages_per_turn,
        )
        self.write_start(desc, agent_info)

        self.desc = desc
        try:
            return self.loop(desc, start)
        except _WorldError as exc:
            return self.finish(
                "world_error",
                None,
                start,
                error=str(exc),
                explanation=record(exc.code, exc.what, exc.fix, exc.where),
            )

    def check_agents(self, world_agents: Sequence[str]) -> None:
        missing = [a for a in world_agents if a not in self.agents]
        extra = [a for a in self.agents if a not in world_agents]
        if missing or extra:
            parts = []
            if missing:
                parts.append("missing agents: " + ", ".join(missing))
            if extra:
                parts.append("unknown agents: " + ", ".join(extra))
            raise ValueError(f"{'; '.join(parts)} (world {self.name!r} has {list(world_agents)})")

    def write_start(self, desc: Dict[str, Any], agent_info: List[Dict[str, Any]]) -> None:
        self.log.write(
            "run_start",
            {
                "log_version": LOG_VERSION,
                "run_id": uuid.uuid4().hex,
                "seed": self.seed,
                "world": self.world_info(desc),
                "agents": agent_info,
                "limits": self.limits_info(),
                "scenario_sha256": self.scenario_sha256,
                "versions": _versions(),
            },
        )

    def limits_info(self) -> Dict[str, Any]:
        """The run_start `limits`; `count_rejected_steps` only when it is off, so logs of runs
        with the default stay exactly as before (RUN-023)."""
        info = asdict(self.limits)
        if info.get("count_rejected_steps", True):
            info.pop("count_rejected_steps", None)
        return info

    @staticmethod
    def world_info(desc: Dict[str, Any]) -> Dict[str, Any]:
        """The run_start `world` object; carries the view hint when there is one (LOG-022)."""
        info: Dict[str, Any] = {"name": desc.get("name"), "version": str(desc.get("version"))}
        if isinstance(desc.get("view"), dict):
            info["view"] = desc["view"]
        if isinstance(desc.get("kind"), str) and isinstance(desc.get("files"), dict):
            info["kind"], info["files"] = desc["kind"], dict(desc["files"])  # LOG-022, NCW-005
        if desc.get("kind") == "http" and isinstance(desc.get("server"), dict):
            info["server"] = dict(desc["server"])  # LOG-022, SPEC-034 HTW-017
        if isinstance(desc.get("workspace"), dict):  # WSP-004, WSP-009: network, root, its id
            info["workspace"] = desc["workspace"]
        if isinstance(desc.get("browser"), dict):  # BRW-005, BRW-009: sites, browser, image
            info["browser"] = desc["browser"]
        for key in ("behaviours", "analysis", "best_responses"):  # ENV-021, ENV-022
            if isinstance(desc.get(key), dict):
                info[key] = desc[key]
        return info

    def remaining(self, start: float) -> Dict[str, Optional[float]]:
        lim = self.limits
        return {
            "steps_left": None if lim.max_steps is None else lim.max_steps - self.counted,
            "seconds_left": None
            if lim.max_seconds is None
            else max(0.0, lim.max_seconds - (self.monotonic() - start)),
            "cost_left_usd": None
            if lim.max_cost_usd is None
            else max(0.0, lim.max_cost_usd - self.total_cost),
        }

    def limit_reached(self, start: float) -> Optional[str]:
        lim = self.limits
        if lim.max_steps is not None and self.counted >= lim.max_steps:
            self.limit = "limit.steps"
            self.log.write("limit_hit", {"limit": "steps", "value": lim.max_steps})
            return "step_limit"
        if lim.max_seconds is not None and self.monotonic() - start >= lim.max_seconds:
            self.limit = "limit.time"
            self.log.write("limit_hit", {"limit": "time", "value": lim.max_seconds})
            return "time_limit"
        if self.cost_unknown and lim.max_tokens is not None and self.total_tokens > lim.max_tokens:
            self.limit = "limit.tokens"
            self.log.write("limit_hit", {"limit": "tokens", "value": lim.max_tokens})
            return "budget_exceeded"
        if lim.max_cost_usd is not None and self.total_cost > lim.max_cost_usd:
            self.limit = "limit.cost"
            self.log.write("limit_hit", {"limit": "cost", "value": lim.max_cost_usd})
            return "budget_exceeded"
        return None

    def loop(self, desc: Dict[str, Any], start: float) -> RunResult:
        """One iteration per round. A sequential world has one agent per round (RUN-002);
        a simultaneous world collects every reply before applying any (RUN-003, RUN-018)."""
        while True:
            if self.call("done"):
                return self.finish("finished", self.call("outcome"), start)
            reason = self.limit_reached(start)
            if reason:
                outcome = self.call("outcome") if desc.get("outcome_on_limit") else None  # RUN-022
                return self.finish(reason, outcome, start)

            to_act: List[str] = self.call("to_act")
            round_step = self.steps
            self.log.write("turn_start", {"step": round_step, "to_act": to_act})
            requests = []
            for aid in to_act:
                obs = self.call("observe", aid)
                actions = self.call("actions", aid)
                request = {
                    "agent_id": aid,
                    "step": round_step,
                    "observation": obs,
                    "actions": actions,
                    "rules": desc.get("rules", ""),
                    "inbox": self.bus.inbox(aid),
                    "notes": self.bus.notes(aid),
                    "limits": self.remaining(start),
                    "last_error": self.last_error[aid],
                }
                event: Dict[str, Any] = {"agent": aid, "step": round_step, "data": obs}
                agent = self.agents[aid]
                if isinstance(agent, WrappedAgent):  # run the before hooks now, to log what it saw
                    try:
                        seen = agent.prepare(request)
                        self.prepared[aid] = seen
                        changes = seen_changes(request, seen)
                        if changes:
                            event["seen"] = changes  # WRP-010
                    except AgentError as exc:
                        self.prepared[aid] = exc
                self.log.write("observation", event)
                requests.append(request)

            replies = []
            for request in requests:
                aid = request["agent_id"]
                try:
                    replies.append((aid, self.ask(aid, request)))
                except ProviderError as exc:
                    fix = exc.fix or CATALOG.get(exc.code, CATALOG["provider.unavailable"]).fix
                    self.log.write(
                        "provider_error",
                        {
                            "agent": aid,
                            "step": self.steps,
                            "message": str(exc),
                            "attempt": exc.attempt,
                            "retryable": exc.retryable,
                            "code": exc.code,  # ERR-010
                            "fix": fix,
                        },
                    )
                    explanation = record(
                        exc.code if exc.code in CATALOG else "provider.unavailable",
                        f"{aid}'s model service failed: {exc}",
                        fix,
                        {"agent": aid, "step": self.steps},
                    )
                    return self.finish(
                        "aborted",
                        None,
                        start,
                        error=f"provider failed for {aid}: {exc}",
                        explanation=explanation,
                    )
                except Resigned:  # SPEC-027 HUM-005: a forfeit by choice (RUN-009)
                    self.resigned = aid
                    self.log.write("forfeit", {"agent": aid, "reason": "resigned"})
                    return self.finish("forfeit", self.call("forfeit", aid), start)
                except AgentError as exc:
                    code = exc.code if exc.code in CATALOG else "agent.format"
                    self.log.write(
                        "agent_error",
                        {
                            "agent": aid,
                            "step": self.steps,
                            "message": str(exc),
                            "code": code,  # ERR-010
                            "fix": exc.fix or CATALOG[code].fix,
                        },
                    )
                    self.advance(False)
                    if self.count_illegal(aid, str(exc), code):
                        return self.finish("forfeit", self.call("forfeit", aid), start)

            for aid, reply in replies:
                for retry in (reply.get("meta") or {}).get("retries") or []:  # RUN-020
                    self.log.write(
                        "provider_error",
                        {
                            "agent": aid,
                            "step": self.steps,
                            "message": str(retry.get("message", "")),
                            "code": str(retry.get("code") or "provider.unavailable"),
                            "fix": str(retry.get("fix") or ""),
                            "attempt": max(1, int(retry.get("attempt", 1))),
                            "retryable": True,
                        },
                    )
                action_event: Dict[str, Any] = {
                    "agent": aid,
                    "step": self.steps,
                    "action": reply["action"],
                    "reasoning": reply.get("reasoning"),
                }
                read = (reply.get("meta") or {}).get("read")
                if read in READINGS:
                    action_event["read"] = read  # LOG-027, SPEC-025 REL-009
                changed_by = getattr(self.agents[aid], "changed_by", None)
                if isinstance(changed_by, str):
                    action_event["changed_by"] = changed_by  # WRP-010
                self.log.write("action", action_event)
                self.record_usage(aid, reply)
                sent, dropped = self.bus.post(aid, reply.get("say"), round_step)
                for m in sent:
                    self.log.write("message", m)
                heard = getattr(self.world, "messages_sent", None)
                if sent and callable(heard):
                    heard(aid, len(sent))  # WSP-015: the workspace counts each member's messages
                for m in dropped:
                    self.log.write("message_dropped", m)
                result = self.call("step", aid, reply["action"])
                fields = {"agent": aid, "step": self.steps, **result}
                if not result["ok"]:
                    fields["code"] = "world.rejected"  # ERR-010
                self.log.write("step_result", fields)
                self.advance(bool(result["ok"]))
                if result["ok"]:
                    self.illegal[aid] = 0
                    self.last_error[aid] = None
                    self.rejections[aid] = []
                elif self.count_illegal(aid, result["error"], "world.rejected"):
                    return self.finish("forfeit", self.call("forfeit", aid), start)

    def advance(self, accepted: bool) -> None:
        """One more step in the log; it counts toward max_steps unless it was rejected and
        the scenario says rejected steps do not count (RUN-023)."""
        self.steps += 1
        if accepted or self.limits.count_rejected_steps:
            self.counted += 1

    def ask(self, aid: str, request: Dict[str, Any]) -> Dict[str, Any]:
        """Send a copy of the request (RUN-016) and validate the reply (AGT-003)."""
        agent = self.agents[aid]
        try:
            if isinstance(agent, WrappedAgent):
                seen = self.prepared.pop(aid, None)
                if isinstance(seen, AgentError):
                    raise seen
                reply = agent.answer(seen if seen is not None else agent.prepare(request))
            else:
                reply = agent.act(copy_plain(request))
        except (AgentError, ProviderError, Resigned):
            raise
        except Exception as exc:  # a crashing agent is a model failure, not a world bug
            raise AgentError(f"the agent's code failed: {exc}", code="agent.crashed") from exc
        if not isinstance(reply, dict) or "action" not in reply:
            raise AgentError("reply must be an object with an 'action' field")
        try:
            ensure_plain(reply, "reply")
        except PlainDataError as exc:
            raise AgentError(str(exc)) from exc
        copied: Dict[str, Any] = copy_plain(reply)
        return copied

    def record_usage(self, aid: str, reply: Dict[str, Any]) -> None:
        usage = reply.get("usage") or {}
        meta = reply.get("meta") or {}
        cost = usage.get("cost_usd", 0)
        input_tokens = int(usage.get("input_tokens", 0) or 0)
        output_tokens = int(usage.get("output_tokens", 0) or 0)
        self.total_tokens += input_tokens + output_tokens
        if cost is None:
            if aid not in self.cost_unknown:  # RUN-019
                self.cost_unknown.add(aid)
                self.log.write(
                    "warning",
                    {
                        "agent": aid,
                        "message": f'agent "{aid}" reports no cost (set "price" in its '
                        f"config); limits.max_tokens ({self.limits.max_tokens}) applies "
                        "instead of max_cost_usd",
                    },
                )
        elif isinstance(cost, (int, float)) and not isinstance(cost, bool):
            self.total_cost += cost
        fields: Dict[str, Any] = {
            "agent": aid,
            "step": self.steps,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost,
            "provider": meta.get("provider"),
            "model": meta.get("model"),
            "total_cost_usd": round(self.total_cost, 10),
        }
        if meta.get("mode") in ("tool", "text"):
            fields["mode"] = meta["mode"]
        if usage.get("estimated"):
            fields["estimated"] = True
        self.log.write("usage", fields)

    def count_illegal(self, aid: str, error: str, code: str = "world.rejected") -> bool:
        """Count an illegal move; True means the agent forfeits (RUN-008..010)."""
        self.illegal[aid] += 1
        self.last_error[aid] = error
        self.rejections.setdefault(aid, []).append((code, error))
        if self.illegal[aid] >= self.limits.max_illegal:
            self.log.write(
                "forfeit", {"agent": aid, "reason": f"{self.illegal[aid]} illegal moves in a row"}
            )
            return True
        return False

    def explain(
        self,
        reason: str,
        outcome: Optional[Dict[str, Any]],
        error: Optional[str],
        where: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Why the run ended, as an error record or a note (SPEC-023 ERR-008)."""
        lim = self.limits
        if reason == "forfeit" and self.resigned:
            return {"what": f"{self.resigned} resigned"}
        if reason == "forfeit":
            aid = next((a for a, n in self.illegal.items() if n >= lim.max_illegal), "?")
            streak = self.rejections.get(aid, [])
            counted = Counter(streak)
            (code, common), times = counted.most_common(1)[0] if counted else (("", ""), 0)
            what = f"{aid} sent {self.illegal.get(aid, 0)} rejected moves in a row"
            if common:
                what += f"; most often ({times} times): {common}"
            fix = (
                "add wrap: [format_hints] to the agent, set json_mode: true, or raise "
                f"limits.max_illegal (now {lim.max_illegal})"
            )
            return record(code or "world.rejected", what, fix, {"agent": aid, "step": self.steps})
        if reason == "world_error":
            return record("world.bug", error or "the world failed", None, where)
        if reason == "aborted":
            return record("internal.bug", error or "the run stopped unexpectedly")
        if reason in ("step_limit", "time_limit", "budget_exceeded"):
            code = self.limit or {"step_limit": "limit.steps", "time_limit": "limit.time"}.get(
                reason, "limit.cost"
            )
            value = {
                "limit.steps": lim.max_steps,
                "limit.time": lim.max_seconds,
                "limit.cost": lim.max_cost_usd,
                "limit.tokens": lim.max_tokens,
            }[code]
            setting = code.split(".")[1].replace("steps", "max_steps")
            setting = {
                "time": "max_seconds",
                "cost": "max_cost_usd",
                "tokens": "max_tokens",
            }.get(setting, setting)
            better: Optional[str] = None
            if code == "limit.steps" and self.counted < self.steps:
                better = "raise limits.max_steps, or set limits.count_rejected_steps: false"
            return record(code, f"the run reached limits.{setting} ({value})", better)
        winners = list((outcome or {}).get("winners") or [])
        if winners:
            return {"what": f"{', '.join(winners)} {'wins' if len(winners) == 1 else 'win'}"}
        if self.desc.get("decided_by") == "judge":
            return {
                "what": "no winner: this world has no rule-based winner",
                "fix": "add the judge evaluator to decide who did better",
            }
        return {"what": "no winner (a draw)"}

    def save_outputs(self, outcome: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Files the world keeps go next to the log, with hashes in the outcome (ENV-018,
        WSP-018, BRW-016). Only the workspace and browser worlds do this."""
        write = getattr(self.world, "write_outputs", None)
        if not callable(write) or not isinstance(outcome, dict):
            return outcome
        log_path = Path(self.log.path)
        folder = log_path.with_name(log_path.stem + "-files")
        try:
            kept = write(folder)
        except Exception as exc:  # outputs are a convenience: never lose the run over them
            return {**outcome, "outputs": [{"error": f"could not save the outputs: {exc}"}]}
        return {**outcome, "outputs": kept} if kept else outcome

    def finish(
        self,
        reason: str,
        outcome: Optional[Dict[str, Any]],
        start: float,
        error: Optional[str] = None,
        started: bool = True,
        where: Optional[Dict[str, Any]] = None,
        explanation: Optional[Dict[str, Any]] = None,
    ) -> RunResult:
        explanation = explanation or self.explain(reason, outcome, error, where)
        if started and not self.ended:
            self.ended = True
            outcome = self.save_outputs(outcome)
            self.log.write(
                "run_end",
                {
                    "reason": reason,
                    "outcome": outcome,
                    "steps": self.steps,
                    "total_cost_usd": round(self.total_cost, 10),
                    "duration_s": round(max(0.0, self.monotonic() - start), 6),
                    **({"error": error} if error and reason in ("world_error", "aborted") else {}),
                    "explanation": explanation,  # ERR-008
                },
            )
        result = RunResult(reason, outcome, self.steps, self.total_cost, self.log.path, error)
        result.explanation = explanation
        return result


def run_episode(
    world: Environment,
    agents: Mapping[str, Agent],
    *,
    seed: int = 0,
    log_path: PathLike,
    limits: Optional[Limits] = None,
    secrets: Sequence[str] = (),
    now: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    scenario_sha256: str = "",
    hooks: Optional[Hooks] = None,
    agent_labels: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> RunResult:
    """Run one episode of `world` with `agents` (agent ID to Agent) and write the log.

    `agent_labels` adds `use` and `name` to each agent's `run_start` entry (LOG-023).
    """
    hooks = hooks or Hooks()
    world = hooks.wrap_world(world)
    agents = {aid: hooks.wrap_agent(aid, agent) for aid, agent in agents.items()}
    redact_list = list(secrets)
    for agent in agents.values():
        redact_list += list(getattr(agent, "secrets", lambda: [])() or [])  # AGT-014
    _LAST_LOG[:] = [Path(log_path)]
    with RunLogWriter(log_path, secrets=redact_list, now=now) as log:
        episode = _Episode(world, agents, seed, limits or Limits(), log, monotonic, scenario_sha256)
        episode.labels = {k: dict(v) for k, v in (agent_labels or {}).items()}
        try:
            result = episode.run()
            if result.error:
                result.error = redact(result.error, [s for s in redact_list if s])  # SEC-002
            return result
        except KeyboardInterrupt:  # ERR-013: a started log still ends with run_end
            if episode.start and not episode.ended:
                episode.finish(
                    "aborted",
                    None,
                    episode.start,
                    error="stopped with Ctrl+C",
                    explanation=record("run.interrupted", "the run was stopped with Ctrl+C"),
                )
            raise
        except Exception as exc:
            if episode.start and not episode.ended:
                episode.finish(
                    "aborted",
                    None,
                    episode.start,
                    error=f"an unexpected problem in AgentPlay: {exc}",
                    explanation=record(
                        "internal.bug",
                        f"an unexpected problem in AgentPlay: {exc}",
                        None,
                        _failure_place(exc),
                    ),
                )
            raise
        finally:
            close_world = getattr(world, "close", None)  # RUN-021: the world too
            if callable(close_world):
                with contextlib.suppress(Exception):
                    close_world()
            for agent in agents.values():  # RUN-021: always close, even on errors
                close = getattr(agent, "close", None)
                if callable(close):
                    with contextlib.suppress(Exception):  # closing must never mask the result
                        close()
