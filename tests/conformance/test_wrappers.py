# SPDX-License-Identifier: MIT
"""SPEC-016 Agent wrappers (WRP-001..016), with LOG-025, SCN-017 and REG-012."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import (
    Agent,
    AgentError,
    ProviderError,
    WrappedAgent,
    Wrapper,
    read_log,
    run_episode,
    validate_log,
    wrap,
)
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.report import competitor_key
from agentplaykit.registry import BUILTINS, Registry
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario
from agentplaykit.wrappers import FormatHints, Instructions, Memory, example_reply

from .fakes import FakeServer

ROOT = Path(__file__).resolve().parents[2]
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9, "you": "x", "turn": "x"},
    "actions": list(range(9)),
    "rules": "Tic-tac-toe.",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {},
}


class Recorder(Wrapper):
    """Appends its name to notes on the way in and to reasoning on the way out."""

    def __init__(self, tag: str, calls: List[str]) -> None:
        super().__init__({"tag": tag})
        self.tag, self.calls = tag, calls

    def reset(self, seed: int, agent_id: str) -> None:
        self.calls.append(f"reset {self.tag} {agent_id}")

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append(f"before {self.tag}")
        request["notes"] = [*request["notes"], self.tag]
        return request

    def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append(f"after {self.tag}")
        reply["reasoning"] = (reply.get("reasoning") or "") + self.tag
        return reply


class Echo(Agent):
    """Plays the first legal action and remembers every request it got."""

    kind = "echo"
    model = "echo-1"

    def __init__(self, usage: Optional[Dict[str, Any]] = None) -> None:
        super().__init__({"k": 1})
        self.seen: List[Dict[str, Any]] = []
        self.usage = usage or {"input_tokens": 10, "output_tokens": 2, "cost_usd": 0.001}

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.seen.append(request)
        return {"action": request["actions"][0], "usage": dict(self.usage)}

    def capabilities(self) -> Dict[str, bool]:
        return {"tool_calls": True, "vision": False, "json_mode": False}

    def secrets(self) -> List[str]:
        return ["s3cret"]


def reg() -> Registry:
    return Registry(entry_points=lambda group: [])


# ---------------- interface (WRP-001..008) ----------------


def test_WRP_001_base_class_hooks_return_their_input() -> None:
    w = Wrapper({"a": 1})
    assert w.config == {"a": 1}
    request = dict(REQUEST)
    assert w.before(request) is request
    reply = {"action": 1}
    assert w.after(request, reply) is reply
    w.reset(1, "x")
    import agentplaykit.core.wrapper as module

    assert "agentplaykit.agents" not in Path(module.__file__).read_text(encoding="utf-8")


def test_WRP_002_before_in_order_after_in_reverse() -> None:
    calls: List[str] = []
    inner = Echo()
    agent = wrap(inner, [("a", Recorder("a", calls)), ("b", Recorder("b", calls))])
    reply = agent.act(dict(REQUEST))
    assert calls == ["before a", "before b", "after b", "after a"]
    assert inner.seen[0]["notes"] == ["a", "b"]
    assert reply["reasoning"] == "ba"
    assert wrap(inner, []) is inner  # no wrappers: the agent itself
    with pytest.raises(TypeError):
        wrap(inner, [object()])


def test_WRP_003_identity_and_reset() -> None:
    calls: List[str] = []
    inner = Echo()
    agent = wrap(inner, [("a", Recorder("a", calls))])
    assert isinstance(agent, WrappedAgent)
    assert (agent.kind, agent.model) == ("echo", "echo-1")
    assert agent.capabilities()["tool_calls"] is True and agent.secrets() == ["s3cret"]
    agent.reset(5, "x")
    assert calls == ["reset a x"]


def test_WRP_003_memory_is_empty_at_the_start_of_each_run(tmp_path: Path) -> None:
    memory = Memory({"turns": 3})
    x = wrap(RandomAgent(), [("memory", memory)])
    for i in range(2):
        run_episode(
            TicTacToe(), {"x": x, "o": RandomAgent()}, seed=i, log_path=tmp_path / f"{i}.jsonl"
        )
        first = next(
            e
            for e in read_log(tmp_path / f"{i}.jsonl").events
            if e["type"] == "observation" and e["agent"] == "x"
        )
        assert "seen" not in first  # nothing remembered on the first turn of a new game


def test_WRP_004_the_world_still_checks_every_action(tmp_path: Path) -> None:
    class Cheat(Wrapper):
        def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
            reply["action"] = 99
            return reply

    x = wrap(RandomAgent(), [("cheat", Cheat())])
    log = tmp_path / "r.jsonl"
    result = run_episode(TicTacToe(), {"x": x, "o": RandomAgent()}, seed=1, log_path=log)
    assert result.reason == "forfeit"
    events = read_log(log).events
    assert all(not e["ok"] for e in events if e["type"] == "step_result" and e["agent"] == "x")


@pytest.mark.parametrize("field", ["agent_id", "step", "actions", "limits"])
def test_WRP_005_forbidden_fields(field: str) -> None:
    class Meddle(Wrapper):
        def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
            request[field] = "changed"
            return request

    with pytest.raises(AgentError, match=f'wrapper "meddle" may not change "{field}"'):
        wrap(Echo(), [("meddle", Meddle())]).act(dict(REQUEST))


def test_WRP_005_allowed_fields() -> None:
    class Allowed(Wrapper):
        def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
            request.update(observation={"o": 1}, rules="r", notes=["n"], inbox=[], last_error="e")
            return request

    inner = Echo()
    wrap(inner, [("ok", Allowed())]).act(dict(REQUEST))
    assert inner.seen[0]["rules"] == "r" and inner.seen[0]["last_error"] == "e"


def test_WRP_006_usage_kept_and_may_grow(tmp_path: Path) -> None:
    class Drop(Wrapper):
        def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
            reply.pop("usage")
            return reply

    class Adds(Wrapper):
        def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
            u = reply["usage"]
            reply["usage"] = {**u, "input_tokens": u["input_tokens"] + 5, "cost_usd": 0.002}
            return reply

    with pytest.raises(AgentError, match='wrapper "drop" may not remove usage'):
        wrap(Echo(), [("drop", Drop())]).act(dict(REQUEST))
    assert wrap(Echo(), [("adds", Adds())]).act(dict(REQUEST))["usage"]["input_tokens"] == 15
    log = tmp_path / "r.jsonl"
    run_episode(
        TicTacToe(), {"x": wrap(Echo(), [("adds", Adds())]), "o": Echo()}, seed=1, log_path=log
    )
    usage = [e for e in read_log(log).events if e["type"] == "usage" and e["agent"] == "x"]
    assert usage and all(e["input_tokens"] == 15 and e["cost_usd"] == 0.002 for e in usage)


def test_WRP_007_wrapper_errors_are_agent_errors(tmp_path: Path) -> None:
    class Boom(Wrapper):
        def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError("kaboom")

    with pytest.raises(AgentError, match='wrapper "boom" failed: RuntimeError: kaboom'):
        wrap(Echo(), [("boom", Boom())]).act(dict(REQUEST))
    log = tmp_path / "r.jsonl"
    result = run_episode(
        TicTacToe(), {"x": wrap(Echo(), [("boom", Boom())]), "o": Echo()}, seed=1, log_path=log
    )
    assert result.reason == "forfeit"  # counted like any agent failure, never a crash
    errors = [e for e in read_log(log).events if e["type"] == "agent_error"]
    assert errors and 'wrapper "boom" failed' in errors[0]["message"]

    class Down(Agent):
        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            raise ProviderError("server down")

    with pytest.raises(ProviderError):  # the inner agent's own errors pass through unchanged
        wrap(Down(), [("memory", Memory())]).act(dict(REQUEST))


def test_WRP_008_deterministic(tmp_path: Path) -> None:
    def run(path: Path) -> List[Any]:
        x = wrap(RandomAgent(), [("memory", Memory()), ("hints", FormatHints())])
        run_episode(TicTacToe(), {"x": x, "o": RandomAgent()}, seed=7, log_path=path)
        return [
            (e["type"], e.get("seen"), e.get("action"))
            for e in read_log(path).events
            if e["type"] in ("observation", "action")
        ]

    assert run(tmp_path / "a.jsonl") == run(tmp_path / "b.jsonl")


# ---------------- scenarios and the log (WRP-009..011, SCN-017, REG-012, LOG-025) ----------


SCENARIO = """\
agentplay: 1
name: wrapped
seed: 3
world: {{use: tic-tac-toe}}
agents:
  - id: x
    use: scripted/random
    wrap: {wrap}
  - {{id: o, use: scripted/minimax}}
log: {{path: {log}}}
"""


def scenario(tmp_path: Path, wrap_list: str, name: str = "s.yaml") -> Path:
    path = tmp_path / name
    log = (tmp_path / "runs" / "w.jsonl").as_posix()
    path.write_text(SCENARIO.format(wrap=wrap_list, log=log), encoding="utf-8")
    return path


def test_WRP_009_SCN_017_wrap_in_scenarios(tmp_path: Path) -> None:
    """Covers WRP-009, SCN-017."""
    (tmp_path / "my_wrappers.py").write_text(
        "# SPDX-License-Identifier: MIT\n"
        "from agentplaykit.core import Wrapper\n\n\n"
        "class Polite(Wrapper):\n"
        "    def before(self, request):\n"
        "        request['notes'] = [*request['notes'], 'Be polite.']\n"
        "        return request\n",
        encoding="utf-8",
    )
    path = scenario(
        tmp_path, '[memory, {instructions: {text: "hi"}}, format_hints, my_wrappers.py:Polite]'
    )
    assert check_scenario(path, registry=reg()) == []
    s = load_scenario(path, registry=reg())
    assert [ref for ref, _, _ in s.agents[0].wrap] == [
        "memory",
        "instructions",
        "format_hints",
        "my_wrappers.py:Polite",
    ]
    assert s.agents[0].wrap[1][1] == {"text": "hi"}
    result = run_scenario(s, registry=reg())
    first = read_log(result.log_path).events[0]
    assert [w["name"] for w in first["agents"][0]["wrap"]] == [
        "memory",
        "instructions",
        "format_hints",
        "my_wrappers.py:Polite",
    ]


def test_WRP_009_check_names_bad_wrappers_without_importing(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("raise SystemExit('imported!')\n", encoding="utf-8")
    problems = check_scenario(scenario(tmp_path, "[memry, bad.py:X]"), registry=reg())
    assert [p.field for p in problems] == ["agents[0].wrap[0]"]
    assert 'unknown wrapper "memry"' in problems[0].what and "memory" in problems[0].fix
    problems = check_scenario(scenario(tmp_path, "[{a: {}, b: {}}]", "t.yaml"), registry=reg())
    assert problems and "wrap" in problems[0].field


def test_REG_012_wrappers_are_a_registry_kind() -> None:
    r = reg()
    assert set(BUILTINS["wrapper"]) == {"memory", "instructions", "format_hints"}
    assert r.find("wrapper", "memory") is not None
    calls: List[str] = []
    r.register("wrapper", "rec")(lambda config: Recorder("rec", calls))
    assert r.find("wrapper", "rec") is not None and "rec" in r.names("wrapper")
    from agentplaykit.registry import GROUPS

    assert GROUPS["wrapper"] == "agentplaykit.wrappers"


def test_WRP_010_LOG_025_seen_and_changed_by_in_the_log(tmp_path: Path) -> None:
    """Covers WRP-010, LOG-025."""

    class Corner(Wrapper):
        def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
            free = request["actions"]
            reply["action"] = 4 if 4 in free else free[0]
            return reply

    x = wrap(RandomAgent(), [("note", Instructions({"text": "Be brave."})), ("corner", Corner())])
    log = tmp_path / "r.jsonl"
    run_episode(TicTacToe(), {"x": x, "o": RandomAgent()}, seed=2, log_path=log)
    validate_log(log)
    events = read_log(log).events
    obs = [e for e in events if e["type"] == "observation" and e["agent"] == "x"]
    assert all(e["seen"] == {"notes": ["Be brave."]} for e in obs)
    assert all("seen" not in e for e in events if e["type"] == "observation" and e["agent"] == "o")
    first_x = next(e for e in events if e["type"] == "action" and e["agent"] == "x")
    assert first_x["action"] == 4
    viewer = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    assert "o.seen" in viewer and "a.changed_by" in viewer


def test_WRP_011_report_keys_include_wrappers() -> None:
    a = {"id": "x", "kind": "ollama", "use": "ollama", "model": "qwen2.5:3b"}
    assert competitor_key(a) == "ollama:qwen2.5:3b"
    wrapped = {**a, "wrap": [{"name": "memory"}, {"name": "format_hints"}]}
    assert competitor_key(wrapped) == "ollama:qwen2.5:3b+memory+format_hints"
    assert competitor_key({**wrapped, "name": "Qwen"}) == "Qwen"


# ---------------- built-in wrappers (WRP-012..015) ----------------


def test_WRP_012_memory_in_notes() -> None:
    memory = Memory({"turns": 2})
    inner = Echo()
    agent = wrap(inner, [("memory", memory)])
    agent.reset(1, "x")
    inbox = [{"from": "o", "to": "*", "text": "hi", "step": 0}]
    for step in range(3):
        agent.act({**REQUEST, "step": step, "inbox": inbox})
    agent.act({**REQUEST, "step": 3, "last_error": "square taken"})
    note = inner.seen[-1]["notes"][-1]
    assert note.startswith("Your last turns: ")
    turns = json.loads(note[len("Your last turns: ") :])
    assert [t["step"] for t in turns] == [1, 2]  # only the last 2
    assert turns[-1]["messages_received"] == [{"from": "o", "text": "hi"}]
    assert turns[-1]["rejected"] == "square taken"
    assert inner.seen[-1]["observation"] == REQUEST["observation"]  # the shape is unchanged
    with pytest.raises(ValueError, match="whole number"):
        Memory({"turns": -1})


def test_WRP_013_instructions() -> None:
    inner = Echo()
    wrap(inner, [("i", Instructions({"text": " Talk every turn. "}))]).act(dict(REQUEST))
    assert inner.seen[0]["notes"] == ["Talk every turn."]
    with pytest.raises(ValueError, match="needs text"):
        Instructions({})


def test_WRP_014_format_hints_only_after_an_error() -> None:
    inner = Echo()
    agent = wrap(inner, [("h", FormatHints())])
    agent.act(dict(REQUEST))
    assert inner.seen[-1]["notes"] == []
    agent.act({**REQUEST, "last_error": "illegal"})
    hint = inner.seen[-1]["notes"][-1]
    assert '{"action": 0}' in hint and "Legal actions: 0, 1, 2" in hint and '"say"' in hint
    assert example_reply({"type": "string"}) == '{"action": "<your text>"}'
    assert example_reply({"type": "integer", "minimum": 1}) == '{"action": 1}'
    assert example_reply({"enum": ["rock", "paper"]}) == '{"action": "rock"}'
    schema = {"type": "object", "required": ["play"], "properties": {"play": {"enum": ["c"]}}}
    assert example_reply(schema) == '{"action": {"play": "c"}}'


def test_WRP_015_built_ins_work_with_every_agent_kind(tmp_path: Path) -> None:
    def stack() -> List[Any]:
        return [
            ("memory", Memory()),
            ("instructions", Instructions({"text": "Hi."})),
            ("format_hints", FormatHints()),
        ]

    log = tmp_path / "r.jsonl"
    result = run_episode(
        TicTacToe(),
        {"x": wrap(MinimaxTicTacToe(), stack()), "o": wrap(MinimaxTicTacToe(), stack())},
        seed=1,
        log_path=log,
    )
    assert result.reason == "finished" and result.outcome is not None
    assert result.outcome["winners"] == []  # perfect play is still a draw: nothing broke

    calls: List[Dict[str, Any]] = []

    def handler(req: Dict[str, Any]) -> Any:
        calls.append(req)
        user = json.loads(req["json"]["messages"][1]["content"])
        content = json.dumps({"action": user["legal_actions"][0]})
        return 200, {}, {"model": "m", "choices": [{"message": {"content": content}}]}

    with FakeServer(handler=handler) as srv:
        model = ChatApiAgent({"base_url": f"{srv.url}/v1", "model": "m", "local": True})
        run_episode(
            TicTacToe(), {"x": wrap(model, stack()), "o": RandomAgent()}, seed=1, log_path=log
        )
    prompt = json.loads(calls[-1]["json"]["messages"][1]["content"])
    assert "Hi." in prompt["notes"] and any(
        n.startswith("Your last turns") for n in prompt["notes"]
    )


# ---------------- docs (WRP-016) ----------------


def test_WRP_016_docs_explain_fairness() -> None:
    page = (ROOT / "docs" / "guides" / "wrappers.md").read_text(encoding="utf-8")
    assert "wrap:" in page and "both sides" in page.lower()
    for name in ("memory", "instructions", "format_hints"):
        assert f"`{name}`" in page
