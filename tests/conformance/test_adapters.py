# SPDX-License-Identifier: MIT
"""SPEC-009 Adapters conformance (ADP-001..019) and M4 runner rules (RUN-019..021)."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.anthropic_agent import AnthropicAgent
from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.agents.command import CommandAgent
from agentplaykit.agents.http_agent import HttpAgent
from agentplaykit.agents.prompting import build_prompt, parse_text_reply
from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import AgentError, Limits, ProviderError, read_log, run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.registry import Registry
from agentplaykit.scenario import load_scenario, run_scenario

from .fakes import (
    FakeAnthropicClient,
    FakeConnectionError,
    FakeServer,
    FakeStatusError,
    counting_sleep,
    fixture,
    iter_lines,
)
from .helpers import Counter, Scripted, events

SRC = Path(__file__).resolve().parents[2] / "src" / "agentplaykit"
TIC_TAC_TOE_REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9, "you": "x", "turn": "x"},
    "actions": list(range(9)),
    "rules": TicTacToe.rules,
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {"steps_left": 10, "seconds_left": 60.0, "cost_left_usd": 1.0},
}
OK = (200, {}, fixture("openai_chat_text.json"))


def oc(url: str, **config: Any) -> ChatApiAgent:
    slept, sleep = counting_sleep()
    agent = ChatApiAgent({"base_url": url + "/v1", "model": "test-model", **config}, sleep=sleep)
    agent.slept = slept  # type: ignore[attr-defined]
    return agent


# ---------------- neutrality ----------------


def test_ADP_001_core_names_no_vendor() -> None:
    vendors = ("openai", "anthropic", "claude", "gemini", "ollama", "mistral", "llama")
    for path in (SRC / "core").rglob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        assert not [v for v in vendors if v in text], path


def test_ADP_002_003_identical_prompts_for_every_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers ADP-002, ADP-003."""
    with FakeServer(OK) as srv:
        oc(srv.url).act(dict(TIC_TAC_TOE_REQUEST))
        sent = srv.requests[0]["json"]["messages"]
    client = FakeAnthropicClient(fixture("anthropic_text.json"))
    AnthropicAgent({"model": "m"}, client=client).act(dict(TIC_TAC_TOE_REQUEST))
    system, user = build_prompt(TIC_TAC_TOE_REQUEST)
    assert sent == [{"role": "system", "content": system}, {"role": "user", "content": user}]
    assert client.calls[0]["system"] == system
    assert client.calls[0]["messages"] == [{"role": "user", "content": user}]


# ---------------- parsing (ADP-009 plain-text mode) ----------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ('{"action": 4}', 4),
        ('Sure!\n```json\n{"action": 2, "reasoning": "x"}\n```', 2),
        ('I think {"action": 7} is best', 7),
        ("4", 4),
        ('{"action": "4"}', 4),  # a string that names a legal int action
    ],
)
def test_ADP_009_text_replies_parsed(text: str, expected: Any) -> None:
    assert parse_text_reply(text, list(range(9)))["action"] == expected


def test_ADP_009_unparseable_text_is_agent_error() -> None:
    with pytest.raises(AgentError, match="could not find"):
        parse_text_reply("I would like to play the corner please", list(range(9)))


# ---------------- chat_api (ADP-004, 008..012) ----------------


def test_ADP_004_chat_api_plays_a_full_game_against_a_local_server(tmp_path: Path) -> None:
    """Covers ADP-004, LOG-021 (mode, estimated)."""

    def handler(req: Dict[str, Any]) -> Any:
        legal = json.loads(req["json"]["messages"][1]["content"])["legal_actions"]
        return (
            200,
            {},
            {
                "model": "local-llm",
                "choices": [{"message": {"content": json.dumps({"action": legal[0]})}}],
            },
        )

    log = tmp_path / "r.jsonl"
    with FakeServer(handler=handler) as srv:
        r = run_episode(TicTacToe(), {"x": oc(srv.url), "o": RandomAgent()}, seed=1, log_path=log)
    assert r.reason == "finished"
    u = [e for e in events(log) if e["type"] == "usage" and e["agent"] == "x"][0]
    assert u["model"] == "local-llm" and u["provider"] == "127.0.0.1" and u["mode"] == "text"
    assert u["cost_usd"] == 0 and u["estimated"] is True  # local, and no usage in the response


def test_ADP_008_request_shape_and_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_KEY", "sk-test-abcdef")
    with FakeServer(OK) as srv:
        reply = oc(srv.url, api_key_env="TEST_KEY", temperature=0.2, max_output_tokens=50).act(
            dict(TIC_TAC_TOE_REQUEST)
        )
        req = srv.requests[0]
    assert req["path"] == "/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer sk-test-abcdef"
    body = req["json"]
    assert (body["model"], body["temperature"], body["max_tokens"]) == ("test-model", 0.2, 50)
    assert "tools" not in body  # plain text is the default (ADP-017)
    assert reply["action"] == 4 and reply["say"] == [{"to": "*", "text": "center!"}]
    assert reply["reasoning"] == "center is strongest"


def test_ADP_008_config_errors_are_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match='needs "model"'):
        ChatApiAgent({"base_url": "http://localhost:1/v1"})
    with pytest.raises(ValueError, match='needs "base_url"'):
        ChatApiAgent({"model": "m"})
    monkeypatch.delenv("MISSING_KEY", raising=False)
    with pytest.raises(ValueError, match="MISSING_KEY is not set") as exc:
        ChatApiAgent(
            {"base_url": "https://api.example.com/v1", "model": "m", "api_key_env": "MISSING_KEY"}
        )
    assert "export MISSING_KEY" in getattr(exc.value, "fix", "")


def test_ADP_009_017_tool_mode(tmp_path: Path) -> None:
    with FakeServer((200, {}, fixture("openai_chat_tool.json"))) as srv:
        agent = oc(srv.url, tool_calls=True)
        reply = agent.act(dict(TIC_TAC_TOE_REQUEST))
        body = srv.requests[0]["json"]
    assert agent.capabilities()["tool_calls"] is True
    assert body["tools"][0]["function"]["name"] == "act"
    assert reply["action"] == 0 and reply["meta"]["mode"] == "tool"


def test_ADP_010_usage_and_meta() -> None:
    with FakeServer(OK) as srv:
        reply = oc(srv.url).act(dict(TIC_TAC_TOE_REQUEST))
    assert reply["usage"]["input_tokens"] == 120 and reply["usage"]["output_tokens"] == 30
    assert reply["meta"]["model"] == "test-model-2026"


def test_ADP_011_cost_from_price_local_free_remote_unknown() -> None:
    price = {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    with FakeServer(OK) as srv:
        assert oc(srv.url).act(dict(TIC_TAC_TOE_REQUEST))["usage"]["cost_usd"] == 0
        priced = oc(srv.url, price=price).act(dict(TIC_TAC_TOE_REQUEST))["usage"]["cost_usd"]
        assert priced == pytest.approx((120 * 2.0 + 30 * 10.0) / 1e6)
        remote = ChatApiAgent(
            {"base_url": srv.url + "/v1", "model": "m", "local": False}, sleep=lambda s: None
        )
        assert remote.act(dict(TIC_TAC_TOE_REQUEST))["usage"]["cost_usd"] is None


def test_ADP_012_retry_after_honored_and_reported(tmp_path: Path) -> None:
    """Covers ADP-012, AGT-010, AGT-015."""
    rate_limited = (429, {"Retry-After": "2"}, {"error": {"message": "slow down"}})
    with FakeServer(rate_limited, OK) as srv:
        agent = oc(srv.url, retries=2)
        reply = agent.act(dict(TIC_TAC_TOE_REQUEST))
    assert agent.slept == [2.0]  # type: ignore[attr-defined]
    assert reply["meta"]["retries"] == [
        {
            "attempt": 1,
            "message": f"429 from {srv.url}/v1/chat/completions: slow down",
            "code": "provider.rate_limited",  # SPEC-023 ERR-006
            "fix": "wait a minute and try again, run fewer games at once, or raise the agent's "
            "retries",
        }
    ]


def test_ADP_012_exponential_backoff_then_provider_error() -> None:
    """Covers ADP-012, AGT-010."""
    with FakeServer((503, {}, {"error": "busy"})) as srv:
        agent = oc(srv.url, retries=2)
        with pytest.raises(ProviderError) as exc:
            agent.act(dict(TIC_TAC_TOE_REQUEST))
    assert exc.value.retryable is True and exc.value.attempt == 3
    slept = agent.slept  # type: ignore[attr-defined]
    assert len(slept) == 2 and 1.0 <= slept[0] <= 1.5 and 2.0 <= slept[1] <= 2.5


def test_ADP_012_client_errors_are_not_retried() -> None:
    with FakeServer((401, {}, {"error": {"message": "bad key"}})) as srv:
        agent = oc(srv.url, retries=3, api_key_env=None)
        with pytest.raises(ProviderError, match="401") as exc:
            agent.act(dict(TIC_TAC_TOE_REQUEST))
    assert exc.value.retryable is False and agent.slept == []  # type: ignore[attr-defined]


def test_ADP_012_server_down_message_has_the_fix() -> None:
    agent = ChatApiAgent({"base_url": "http://127.0.0.1:9/v1", "model": "m", "retries": 0})
    with pytest.raises(ProviderError, match=r"is the server at http://127\.0\.0\.1:9/v1 running\?"):
        agent.act(dict(TIC_TAC_TOE_REQUEST))


def test_ADP_014_key_never_in_log_or_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers ADP-014, AGT-014."""
    key = "sk-live-very-secret-123"
    monkeypatch.setenv("TEST_KEY", key)

    def echo(req: Dict[str, Any]) -> Any:  # a hostile server echoing the auth header back
        return (
            400,
            {},
            {"error": {"message": f"bad request with {req['headers']['Authorization']}"}},
        )

    log = tmp_path / "r.jsonl"
    with FakeServer(handler=echo) as srv:
        agent = oc(srv.url, api_key_env="TEST_KEY")
        with pytest.raises(ProviderError) as exc:
            agent.act(dict(TIC_TAC_TOE_REQUEST))
        assert key not in str(exc.value)
        run_episode(Counter({"goal": 1}), {"a": agent}, seed=1, log_path=log)  # type: ignore[dict-item]
    assert key not in log.read_text(encoding="utf-8")
    assert agent.secrets() == [key]


# ---------------- anthropic (ADP-005, 018) ----------------


def test_ADP_005_018_anthropic_tool_use() -> None:
    client = FakeAnthropicClient(fixture("anthropic_tool_use.json"))
    agent = AnthropicAgent({"model": "claude-test-model"}, client=client)
    reply = agent.act(dict(TIC_TAC_TOE_REQUEST))
    call = client.calls[0]
    assert call["model"] == "claude-test-model" and call["tool_choice"] == {"type": "auto"}
    assert "temperature" not in call and call["tools"][0]["name"] == "act"
    assert reply["action"] == 2 and reply["say"] == [{"to": "o", "text": "your move"}]
    assert reply["usage"] == {"input_tokens": 300, "output_tokens": 50, "cost_usd": None}
    assert reply["meta"] == {
        "provider": "anthropic",
        "model": "claude-test-model",
        "mode": "tool",
        "retries": [],
        "read": "tool",
    }


def test_ADP_018_text_fallback_price_and_refusal() -> None:
    price = {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    agent = AnthropicAgent(
        {"model": "m", "price": price}, client=FakeAnthropicClient(fixture("anthropic_text.json"))
    )
    reply = agent.act(dict(TIC_TAC_TOE_REQUEST))
    assert reply["action"] == 6 and reply["meta"]["mode"] == "text"
    assert reply["usage"]["cost_usd"] == pytest.approx((280 * 2 + 20 * 10) / 1e6)
    refusing = AnthropicAgent(
        {"model": "m"}, client=FakeAnthropicClient(fixture("anthropic_refusal.json"))
    )
    with pytest.raises(AgentError, match="refused.*cyber"):
        refusing.act(dict(TIC_TAC_TOE_REQUEST))


def test_ADP_018_missing_credentials_are_a_provider_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No key and no sign-in: the run is aborted with provider.auth, never a forfeit (RUN-011)."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))  # no ant auth login credentials either
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    agent = AnthropicAgent({"model": "claude-opus-5-5", "retries": 0})  # the real SDK client
    log = tmp_path / "r.jsonl"
    result = run_episode(TicTacToe(), {"x": agent, "o": RandomAgent()}, seed=1, log_path=log)
    events = read_log(log).events
    assert result.reason == "aborted"
    assert not any(e["type"] == "forfeit" for e in events)
    assert not any(e["type"] == "agent_error" for e in events)
    explanation = events[-1]["explanation"]
    assert explanation["code"] == "provider.auth"
    fix = explanation["fix"]
    assert "ANTHROPIC_API_KEY" in fix and "ant auth login" in fix and "api_key_env" in fix


def test_ADP_012_anthropic_errors_classified() -> None:
    slept, sleep = counting_sleep()
    client = FakeAnthropicClient(
        FakeStatusError(429, "rate limited", {"retry-after": "3"}), fixture("anthropic_text.json")
    )
    reply = AnthropicAgent({"model": "m"}, client=client, sleep=sleep).act(
        dict(TIC_TAC_TOE_REQUEST)
    )
    assert slept == [3.0] and reply["meta"]["retries"][0]["attempt"] == 1
    bad = AnthropicAgent(
        {"model": "m"}, client=FakeAnthropicClient(FakeStatusError(400, "bad model")), sleep=sleep
    )
    with pytest.raises(ProviderError) as exc:
        bad.act(dict(TIC_TAC_TOE_REQUEST))
    assert exc.value.retryable is False
    down = AnthropicAgent(
        {"model": "m", "retries": 1},
        client=FakeAnthropicClient(FakeConnectionError("dns")),
        sleep=sleep,
    )
    with pytest.raises(ProviderError) as exc:
        down.act(dict(TIC_TAC_TOE_REQUEST))
    assert exc.value.retryable is True and exc.value.attempt == 2


def test_ADP_007_missing_sdk_names_the_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(ImportError, match=r"pip install anthropic$"):
        AnthropicAgent({"model": "m"})


def test_ADP_005_anthropic_sdk_is_a_core_dependency() -> None:
    """ADP-005, ADR-0014: a plain install brings the SDK; the old extra still resolves."""
    text = (SRC.parents[1] / "pyproject.toml").read_text(encoding="utf-8")

    def names(key: str) -> List[str]:
        found = re.search(rf"^{key} = \[(.*?)\]", text, re.M | re.S)
        assert found, key
        return [
            re.split(r"[<>=;\[ ]", d, maxsplit=1)[0]
            for d in re.findall(r'"([^"]+)"', found.group(1))
        ]

    core = names("dependencies")
    assert "anthropic" in core
    assert names("anthropic") == ["anthropic"]  # the extra adds nothing new
    assert "mcp" not in core and "transformers" not in core  # the others stay extras


def test_ADP_007_core_and_generic_adapters_work_without_the_sdk() -> None:
    """ADP-007: the SDK is imported only by the anthropic adapter."""
    code = (
        "import sys; sys.modules['anthropic'] = None\n"
        "import agentplaykit.core, agentplaykit.scenario, agentplaykit.cli.main\n"
        "from agentplaykit.agents import chat_api, command, http_agent, providers\n"
        "print('ok')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "ok"


def test_ADP_007_generic_adapters_use_only_the_standard_library() -> None:
    allowed = (
        set(sys.stdlib_module_names) | {"agentplaykit"}
        if hasattr(sys, "stdlib_module_names")
        else None
    )
    if allowed is None:
        pytest.skip("needs Python 3.10+ for sys.stdlib_module_names")
    for name in ("chat_api", "command", "http_agent", "prompting", "_http", "pricing"):
        tree = ast.parse((SRC / "agents" / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else (
                    [node.module]
                    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
                    else []
                )
            )
            for m in mods:
                assert m.split(".")[0] in allowed, f"{name}.py imports {m}"


# ---------------- command (ADP-004, 015) ----------------

AGENT_PROGRAM = textwrap.dedent(
    """
    import json, os, sys
    turns = 0
    for line in sys.stdin:
        req = json.loads(line)
        turns += 1
        if req["observation"].get("hang"):
            import time; time.sleep(30)
        if req["observation"].get("die"):
            print("bye", file=sys.stderr); sys.exit(3)
        print(json.dumps({"action": req["actions"][0], "reasoning": f"turn {turns} seed {os.environ['AGENTPLAYKIT_SEED']}"}), flush=True)
    """
)


@pytest.fixture
def program(tmp_path: Path) -> List[str]:
    path = tmp_path / "agent.py"
    path.write_text(AGENT_PROGRAM, encoding="utf-8")
    return [sys.executable, str(path)]


def test_ADP_004_command_agent_keeps_one_process(program: List[str], tmp_path: Path) -> None:
    """Covers ADP-004, AGT-013."""
    log = tmp_path / "r.jsonl"
    agent = CommandAgent({"command": program})
    r = run_episode(TicTacToe(), {"x": agent, "o": RandomAgent()}, seed=4, log_path=log)
    assert r.reason == "finished"
    reasons = [e["reasoning"] for e in events(log) if e["type"] == "action" and e["agent"] == "x"]
    assert reasons[0].startswith("turn 1 seed ") and reasons[1].startswith("turn 2 ")
    assert agent.process is None  # closed after the episode (RUN-021)


def test_ADP_015_command_timeout_and_crash(program: List[str]) -> None:
    agent = CommandAgent({"command": program, "timeout_s": 0.5})
    agent.reset(1, "x")
    with pytest.raises(AgentError, match=r"no reply within 0\.5 s"):
        agent.act({**TIC_TAC_TOE_REQUEST, "observation": {"hang": True}})
    with pytest.raises(AgentError, match=r"exited with code 3.*bye"):
        agent.act({**TIC_TAC_TOE_REQUEST, "observation": {"die": True}})
    assert agent.act(dict(TIC_TAC_TOE_REQUEST))["action"] == 0  # restarted
    agent.close()


def test_ADP_015_command_needs_a_list_and_reports_missing_program() -> None:
    with pytest.raises(ValueError, match='needs "command"'):
        CommandAgent({})
    agent = CommandAgent({"command": ["definitely-not-a-program-xyz"]})
    with pytest.raises(ProviderError, match="cannot start"):
        agent.act(dict(TIC_TAC_TOE_REQUEST))


# ---------------- http (ADP-004) ----------------


def test_ADP_004_http_agent() -> None:
    with FakeServer(
        handler=lambda req: (
            200,
            {},
            {
                "action": req["json"]["actions"][-1],
                "usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.001},
            },
        )
    ) as srv:
        reply = HttpAgent({"url": srv.url + "/act"}).act(dict(TIC_TAC_TOE_REQUEST))
        assert srv.requests[0]["json"]["agent_id"] == "x"
    assert reply["action"] == 8 and reply["usage"]["cost_usd"] == 0.001
    with FakeServer((200, {}, {"nope": 1})) as srv, pytest.raises(AgentError, match="action"):
        HttpAgent({"url": srv.url}).act(dict(TIC_TAC_TOE_REQUEST))


# ---------------- mcp (ADP-019) ----------------

MCP_SERVER = textwrap.dedent(
    """
    import json
    from mcp.server.mcpserver import MCPServer
    server = MCPServer("test-agent")

    @server.tool()
    def act(request: dict) -> str:
        return json.dumps({"action": request["actions"][0], "reasoning": "first legal move"})

    server.run("stdio")
    """
)


@pytest.mark.skipif(sys.version_info < (3, 10), reason="MCP SDK needs Python 3.10+")
def test_ADP_019_mcp_agent(tmp_path: Path) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from agentplaykit.agents.mcp_agent import McpAgent

    server = tmp_path / "server.py"
    server.write_text(MCP_SERVER, encoding="utf-8")
    reply = McpAgent({"command": [sys.executable, str(server)], "timeout_s": 30}).act(
        dict(TIC_TAC_TOE_REQUEST)
    )
    assert reply["action"] == 0 and reply["reasoning"] == "first legal move"


# ---------------- runner rules for adapters ----------------


def test_RUN_019_unknown_cost_warns_and_token_cap_applies(tmp_path: Path) -> None:
    """Covers RUN-019, LOG-020, LOG-021 (tokens limit)."""
    log = tmp_path / "r.jsonl"
    usage = {"input_tokens": 400, "output_tokens": 100, "cost_usd": None}
    r = run_episode(
        Counter(),
        {"a": Scripted("inc", usage=usage)},
        seed=1,
        log_path=log,
        limits=Limits(max_tokens=1200),
    )
    assert (r.reason, r.steps) == ("budget_exceeded", 3)
    types = [e["type"] for e in events(log)]
    assert types.count("warning") == 1
    assert [e for e in events(log) if e["type"] == "limit_hit"][0]["limit"] == "tokens"


def test_RUN_020_retries_logged_before_the_action(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    meta = {"retries": [{"attempt": 1, "message": "429 slow down"}]}
    run_episode(Counter({"goal": 1}), {"a": Scripted("inc", meta=meta)}, seed=1, log_path=log)
    types = [e["type"] for e in events(log)]
    assert types.index("provider_error") == types.index("action") - 1
    e = [e for e in events(log) if e["type"] == "provider_error"][0]
    assert (e["attempt"], e["retryable"], e["message"]) == (1, True, "429 slow down")


def test_RUN_021_agents_closed_even_on_world_error(tmp_path: Path) -> None:
    """Covers RUN-021, AGT-013."""
    closed: List[str] = []

    class Closing(Scripted):
        def close(self) -> None:
            closed.append("yes")

    class Buggy(Counter):
        def apply(self, agent: str, action: Any) -> None:
            raise RuntimeError("boom")

    r = run_episode(Buggy(), {"a": Closing()}, seed=1, log_path=tmp_path / "r.jsonl")
    assert r.reason == "world_error" and closed == ["yes"]


# ---------------- M4 exit criteria ----------------


def test_M4_exit_same_scenario_scripted_or_model_by_one_line(tmp_path: Path) -> None:
    reg = Registry(entry_points=lambda g: [])
    base = "agentplay: 1\nname: swap\nseed: 3\nworld: {use: tic-tac-toe}\nagents:\n  - {id: o, use: scripted/random}\n"

    def handler(req: Dict[str, Any]) -> Any:
        legal = json.loads(req["json"]["messages"][1]["content"])["legal_actions"]
        return (
            200,
            {},
            {
                "model": "m",
                "choices": [{"message": {"content": json.dumps({"action": legal[-1]})}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    with FakeServer(handler=handler) as srv:
        lines = {
            "bot": "  - {id: x, use: scripted/minimax}\n",
            "model": f"  - {{id: x, use: chat_api, config: {{base_url: '{srv.url}/v1', model: m}}}}\n",
        }
        for kind, line in lines.items():
            path = tmp_path / f"{kind}.yaml"
            path.write_text(
                base + line + f"log: {{path: {tmp_path / kind}.jsonl}}\n", encoding="utf-8"
            )
            assert (
                run_scenario(load_scenario(path, registry=reg), registry=reg).reason == "finished"
            )
    model_usage = [
        e
        for e in iter_lines(tmp_path / "model.jsonl")
        if e["type"] == "usage" and e["agent"] == "x"
    ]
    assert model_usage[0]["model"] == "m" and model_usage[0]["input_tokens"] == 10


def test_M4_exit_budget_cap_marks_log(tmp_path: Path) -> None:
    usage = {"prompt_tokens": 100_000, "completion_tokens": 10_000}
    price = {"input_per_mtok": 3.0, "output_per_mtok": 15.0}  # 0.45 USD per call
    with FakeServer((200, {}, {**fixture("openai_chat_no_usage.json"), "usage": usage})) as srv:
        agent = oc(srv.url, price=price)
        r = run_episode(
            Counter(),
            {"a": agent},
            seed=1,
            log_path=tmp_path / "r.jsonl",
            limits=Limits(max_cost_usd=1.0),
        )  # type: ignore[dict-item]
    # "4" is not a legal Counter action, but each call still costs money
    assert r.reason in ("budget_exceeded", "forfeit")
    log = read_log(tmp_path / "r.jsonl").events
    assert log[-1]["total_cost_usd"] == pytest.approx(r.total_cost_usd)
    r2 = run_episode(
        Counter(),
        {"a": Scripted("inc", usage={"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.6})},
        seed=1,
        log_path=tmp_path / "b.jsonl",
    )
    assert (
        r2.reason == "budget_exceeded"
        and read_log(tmp_path / "b.jsonl").events[-1]["reason"] == "budget_exceeded"
    )


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def test_examples_command_agent_and_llm_scenario(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from agentplaykit.cli.main import main

    monkeypatch.chdir(EXAMPLES.parent)
    out = tmp_path / "c.jsonl"
    assert main(["play", "examples/command-agent/scenario.yaml", "--out", str(out)]) == 0
    assert capsys.readouterr().out.startswith("finished")
    assert main(["check", "examples/tic-tac-toe-llm/scenario.yaml"]) == 0


def test_ADP_013_scripted_bots_are_free_and_deterministic(tmp_path: Path) -> None:
    from agentplaykit.agents.scripted import MinimaxTicTacToe

    logs = []
    for i in range(2):
        path = tmp_path / f"{i}.jsonl"
        run_episode(
            TicTacToe(), {"x": MinimaxTicTacToe(), "o": RandomAgent()}, seed=11, log_path=path
        )
        logs.append([e.get("action") for e in events(path) if e["type"] == "action"])
        assert read_log(path).events[-1]["total_cost_usd"] == 0
    assert logs[0] == logs[1]


def test_AGT_010_default_is_five_retries_with_about_30_seconds_of_backoff() -> None:
    with FakeServer((429, {}, {"error": {"message": "rate limited"}})) as srv:
        agent = oc(srv.url)  # no "retries" in config
        with pytest.raises(ProviderError, match="429") as exc:
            agent.act(dict(TIC_TAC_TOE_REQUEST))
    slept = agent.slept  # type: ignore[attr-defined]
    assert exc.value.attempt == 6 and len(slept) == 5
    assert 31.0 <= sum(slept) <= 33.5  # 1 + 2 + 4 + 8 + 16 seconds, plus jitter
    for name in ("chat_api.py", "anthropic_agent.py", "http_agent.py"):
        text = (SRC / "agents" / name).read_text(encoding="utf-8")
        assert '"retries", 5' in text, f"{name} must default to 5 retries"
