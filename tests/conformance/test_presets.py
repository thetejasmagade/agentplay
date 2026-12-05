# SPDX-License-Identifier: MIT
"""SPEC-009 provider presets (ADP-020..024, ADP-028, ADR-0005, ADR-0014).

Every preset runs against a local fake server by overriding `base_url`, so CI needs no keys or
network (ADP-016).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from agentplaykit.core import Agent, ProviderError
from agentplaykit.registry import BUILTINS, Registry

from .fakes import FakeServer, fixture

SRC = Path(__file__).resolve().parents[2] / "src" / "agentplaykit"
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9, "you": "x", "turn": "x"},
    "actions": list(range(9)),
    "rules": "Tic-tac-toe.",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {"steps_left": 10, "seconds_left": 60.0, "cost_left_usd": 1.0},
}
OK = (200, {}, fixture("openai_chat_text.json"))

PRESETS = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "deepseek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "together": ("https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    "huggingface": ("https://router.huggingface.co/v1", "HF_TOKEN"),
    "claude": ("https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"),
    "ollama": ("http://localhost:11434/v1", None),
}
HOSTED = [name for name, (_, key) in PRESETS.items() if key]


def preset(name: str, **config: Any) -> Any:
    registry = Registry(entry_points=lambda group: [])
    entry = registry.find("agent", name)
    assert entry is not None and entry.level == "builtin", name
    cls = registry.load(entry)
    assert issubclass(cls, Agent)
    return cls({"model": "test-model", "retries": 0, **config})


def header(req: Dict[str, Any], name: str) -> Optional[str]:
    return next((v for k, v in req["headers"].items() if k.lower() == name.lower()), None)


# ---------------- ADP-020: the table, defaults only ----------------


@pytest.mark.parametrize("name", sorted(PRESETS))
def test_ADP_020_preset_defaults(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    base_url, key_env = PRESETS[name]
    if key_env:
        monkeypatch.setenv(key_env, "sk-test-" + name)
    agent = preset(name)
    assert agent.kind == name
    assert agent.base_url == base_url
    assert agent.key == ("sk-test-" + name if key_env else None)
    assert agent.capabilities()["tool_calls"] is False  # plain text by default (ADP-017)


def test_ADP_020_every_preset_is_listed_without_importing_it() -> None:
    for name in PRESETS:
        target, description = BUILTINS["agent"][name]
        assert target.startswith("agentplaykit.agents.providers:") and description
    assert "chat_api" in BUILTINS["agent"]  # the generic adapter stays


@pytest.mark.parametrize("name", HOSTED)
def test_ADP_020_overrides_and_provider_name(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers ADP-020, ADP-017: base_url and api_key_env can be overridden; plain text default."""
    monkeypatch.setenv("MY_PROXY_KEY", "sk-proxy-123")
    with FakeServer(OK) as srv:
        reply = preset(name, base_url=srv.url + "/v1", api_key_env="MY_PROXY_KEY").act(
            dict(REQUEST)
        )
        req = srv.requests[0]
    assert req["path"] == "/v1/chat/completions"
    assert header(req, "Authorization") == "Bearer sk-proxy-123"
    assert "tools" not in req["json"]
    assert reply["action"] == 4
    assert reply["meta"]["provider"] == name and reply["meta"]["model"] == "test-model-2026"


def test_ADP_020_null_key_env_sends_no_key_and_provider_can_be_renamed() -> None:
    with FakeServer(OK) as srv:
        reply = preset(
            "openai", base_url=srv.url + "/v1", api_key_env=None, provider="my-gateway"
        ).act(dict(REQUEST))
        req = srv.requests[0]
    assert header(req, "Authorization") is None
    assert reply["meta"]["provider"] == "my-gateway"


def test_ADP_020_model_is_still_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    registry = Registry(entry_points=lambda group: [])
    entry = registry.find("agent", "openai")
    assert entry is not None
    with pytest.raises(ValueError, match='openai adapter needs "model"'):
        registry.load(entry)({})


# ---------------- ADP-021: hosted presets check the key early ----------------


@pytest.mark.parametrize("name", HOSTED)
def test_ADP_021_missing_key_fails_before_any_request(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_env = PRESETS[name][1]
    assert key_env
    monkeypatch.delenv(key_env, raising=False)
    with pytest.raises(ValueError, match=f"{key_env} is not set") as exc:
        preset(name)
    assert name in str(exc.value)
    fix = getattr(exc.value, "fix", "")
    assert f"export {key_env}=" in fix and "api_key_env: null" in fix


# ---------------- ADP-020: hosted presets are never free by accident ----------------


@pytest.mark.parametrize("name", [n for n in HOSTED if n != "openrouter"])
def test_ADP_020_hosted_preset_behind_local_proxy_is_not_free(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers ADP-020, ADP-011: a localhost proxy must not turn off the budget caps."""
    monkeypatch.setenv("PROXY_KEY", "sk-proxy")
    with FakeServer(OK) as srv:
        proxied = preset(name, base_url=srv.url + "/v1", api_key_env="PROXY_KEY")
        assert proxied.act(dict(REQUEST))["usage"]["cost_usd"] is None
        free = preset(name, base_url=srv.url + "/v1", api_key_env="PROXY_KEY", local=True)
        assert free.act(dict(REQUEST))["usage"]["cost_usd"] == 0


# ---------------- ADP-022: OpenRouter reports the real cost ----------------


def openrouter_reply(cost: Optional[float]) -> Any:
    data = fixture("openai_chat_text.json")
    if cost is not None:
        data["usage"]["cost"] = cost
    return (200, {}, data)


def test_ADP_022_openrouter_uses_reported_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    with FakeServer(openrouter_reply(0.00042)) as srv:
        reply = preset("openrouter", base_url=srv.url + "/v1").act(dict(REQUEST))
        body = srv.requests[0]["json"]
    assert body["usage"] == {"include": True}
    assert reply["usage"]["cost_usd"] == pytest.approx(0.00042)
    assert reply["usage"]["input_tokens"] == 120 and reply["usage"]["output_tokens"] == 30


def test_ADP_022_explicit_price_wins_and_missing_cost_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    price = {"input_per_mtok": 2.0, "output_per_mtok": 10.0}
    with FakeServer(openrouter_reply(0.5)) as srv:
        priced = preset("openrouter", base_url=srv.url + "/v1", price=price).act(dict(REQUEST))
    assert priced["usage"]["cost_usd"] == pytest.approx((120 * 2.0 + 30 * 10.0) / 1e6)
    with FakeServer(openrouter_reply(None)) as srv:
        unknown = preset("openrouter", base_url=srv.url + "/v1", local=False).act(dict(REQUEST))
    assert unknown["usage"]["cost_usd"] is None  # ADP-011: remote, no price, no reported cost


@pytest.mark.parametrize("bad", [-0.5, float("nan"), float("inf"), "a lot", True, None])
def test_ADP_022_invalid_reported_cost_is_ignored(
    bad: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    data = fixture("openai_chat_text.json")
    data["usage"]["cost"] = bad
    with FakeServer((200, {}, data)) as srv:
        reply = preset("openrouter", base_url=srv.url + "/v1").act(dict(REQUEST))
    assert reply["usage"]["cost_usd"] is None  # ADP-011: hosted, no price, no valid cost


def test_ADP_022_other_presets_do_not_ask_for_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with FakeServer(openrouter_reply(0.5)) as srv:
        reply = preset("openai", base_url=srv.url + "/v1", local=False).act(dict(REQUEST))
        body = srv.requests[0]["json"]
    assert "usage" not in body
    assert reply["usage"]["cost_usd"] is None  # only OpenRouter's reported cost is trusted


# ---------------- ADP-023: OpenRouter attribution is opt-in ----------------


def test_ADP_023_attribution_headers_only_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    with FakeServer(OK) as srv:
        preset("openrouter", base_url=srv.url + "/v1").act(dict(REQUEST))
        preset(
            "openrouter", base_url=srv.url + "/v1", app_name="My Bench", app_url="https://ex.org"
        ).act(dict(REQUEST))
        plain, named = srv.requests
    assert header(plain, "X-Title") is None and header(plain, "HTTP-Referer") is None
    assert header(named, "X-Title") == "My Bench"
    assert header(named, "HTTP-Referer") == "https://ex.org"


# ---------------- ADP-024: Ollama ----------------


def test_ADP_024_ollama_needs_no_key_and_is_free(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeServer(OK) as srv:
        reply = preset("ollama", base_url=srv.url + "/v1").act(dict(REQUEST))
        req = srv.requests[0]
    assert header(req, "Authorization") is None
    assert reply["usage"]["cost_usd"] == 0
    assert reply["meta"]["provider"] == "ollama"


@pytest.mark.parametrize("url", ["http://127.0.0.1:9/v1", "http://no-such-host.invalid:11434/v1"])
def test_ADP_024_ollama_unreachable_names_the_fix(url: str) -> None:
    """Covers ADP-024: connection refused and host not found both name `ollama serve`."""
    agent = preset("ollama", base_url=url)
    with pytest.raises(ProviderError, match="ollama serve"):
        agent.act(dict(REQUEST))


# ---------------- ADP-028: the claude preset follows the endpoint's limits ----------------


def claude(srv: FakeServer, **config: Any) -> Any:
    return preset("claude", base_url=srv.url + "/v1", **config)


def test_ADP_028_constrained_tool_call_is_not_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with FakeServer(OK) as srv:
        claude(srv, constrain=True, tool_calls=True).act(dict(REQUEST))
        preset("openai", base_url=srv.url + "/v1", constrain=True, tool_calls=True).act(
            dict(REQUEST)
        )
        mine, other = (r["json"] for r in srv.requests)
    assert mine["tool_choice"] == "auto"
    assert mine["tools"][0]["function"]["parameters"]["properties"]["action"]["enum"] == list(
        range(9)
    )  # the legal moves still limit the tool's arguments (REL-003)
    assert other["tool_choice"] == {"type": "function", "function": {"name": "act"}}


def test_ADP_028_constrained_schema_is_strict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with FakeServer(OK) as srv:
        claude(srv, constrain=True).act(dict(REQUEST))
        claude(srv).act(dict(REQUEST))
        preset("openai", base_url=srv.url + "/v1", constrain=True).act(dict(REQUEST))
        strict, plain, other = (r["json"] for r in srv.requests)
    fmt = strict["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"]["additionalProperties"] is False
    assert "response_format" not in plain and "tool_choice" not in plain
    assert "strict" not in other["response_format"]["json_schema"]  # only this preset


def test_ADP_028_json_mode_is_refused_with_the_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.agents.config import ConfigError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with pytest.raises(ConfigError) as info:
        preset("claude", json_mode=True)
    assert "json_mode" in str(info.value) and "constrain" in str(info.value.fix)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert preset("openai", json_mode=True).capabilities()["json_mode"] is True


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (401, {"error": {"message": "invalid x-api-key"}}, "ANTHROPIC_API_KEY"),
        (403, {"error": {"message": "forbidden"}}, "Claude Console"),
        (
            400,
            {"error": {"message": "temperature: may only be set to 1 for this model"}},
            "remove temperature",
        ),
        (400, {"error": {"message": "top_p is not supported"}}, "remove top_p"),
    ],
)
def test_ADP_028_errors_name_the_fix(
    status: int, body: Dict[str, Any], expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    with FakeServer((status, {}, body)) as srv:
        with pytest.raises(ProviderError) as info:
            claude(srv, temperature=0.2).act(dict(REQUEST))
        assert srv.requests[0]["json"]["temperature"] == 0.2  # sent only because it was set
    assert expected in str(info.value)
    assert "sk-ant-secret-value" not in str(info.value)


def test_ADP_028_other_bad_requests_keep_the_generic_text(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.agents.providers import claude_hint

    assert claude_hint(400, "messages: n must be 1") is None
    assert claude_hint(500, "overloaded") is None


def test_ADP_028_docs_recommend_the_anthropic_adapter() -> None:
    from agentplaykit.agents.providers import ClaudeAgent

    guide = (SRC.parents[1] / "docs" / "guides" / "models.md").read_text(encoding="utf-8")
    section = guide.split("## `claude`", 1)[1].split("\n## ", 1)[0]
    assert "use: anthropic" in section and "recommended" in section
    assert "use: anthropic" in (ClaudeAgent.__doc__ or "")


# ---------------- packaging (ADP-007) ----------------


def test_ADP_007_presets_use_only_the_standard_library() -> None:
    if not hasattr(sys, "stdlib_module_names"):
        pytest.skip("needs Python 3.10+ for sys.stdlib_module_names")
    allowed = set(sys.stdlib_module_names) | {"agentplaykit"}
    tree = ast.parse((SRC / "agents" / "providers.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods = [node.module]
        else:
            mods = []
        for m in mods:
            assert m.split(".")[0] in allowed, f"providers.py imports {m}"


def test_ADP_025_openai_compat_was_renamed_to_chat_api(tmp_path: Path) -> None:
    from agentplaykit.agents.config import ConfigError
    from agentplaykit.evals.judge import JudgeEvaluator
    from agentplaykit.scenario import check_scenario

    reg = Registry(entry_points=lambda group: [])
    assert "chat_api" in reg.names("agent")
    assert "openai_compat" not in reg.names("agent") and reg.find("agent", "openai_compat") is None

    def scenario(use: str) -> Path:
        path = tmp_path / f"{use}.yaml"
        path.write_text(
            "agentplay: 1\nname: renamed\nworld: {use: tic-tac-toe}\nagents:\n"
            f"  - {{id: x, use: {use}, config: {{base_url: 'http://localhost:1/v1', model: m}}}}\n"
            "  - {id: o, use: scripted/random}\n",
            encoding="utf-8",
        )
        return path

    assert check_scenario(scenario("chat_api"), registry=reg) == []
    (problem,) = check_scenario(scenario("openai_compat"), registry=reg)
    assert problem.field == "agents[0].use"
    assert '"openai_compat" was renamed to "chat_api"' in problem.what
    assert '"use: chat_api"' in problem.fix

    with pytest.raises(ConfigError, match='renamed to "chat_api"') as info:
        JudgeEvaluator({"rubric": "?", "agent": {"use": "openai_compat"}}, registry=reg)
    assert "use: chat_api" in info.value.fix


def test_ADP_025_a_local_agent_may_still_use_the_old_name() -> None:
    reg = Registry(entry_points=lambda group: [])
    reg.register("agent", "openai_compat")(ChatApiAgentForTest)
    entry = reg.find("agent", "openai_compat")
    assert entry is not None and entry.level == "local"


class ChatApiAgentForTest(Agent):
    kind = "mine"

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": request["actions"][0]}
