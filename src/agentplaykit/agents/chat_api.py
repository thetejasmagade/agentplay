# SPDX-License-Identifier: MIT
"""`chat_api`: any chat API in the OpenAI-compatible format (ADP-004, ADP-017, ADP-025).

The generic adapter for servers without a preset, such as LM Studio, vLLM, llama.cpp or a
proxy, and the base of the named presets. Standard library only. Config:

    base_url (required)    e.g. http://localhost:11434/v1 or https://openrouter.ai/api/v1
    model (required)
    api_key_env            name of the environment variable holding the key (optional)
    price                  {input_per_mtok, output_per_mtok} in USD; local servers default to 0
    local                  override local-server detection (bool); hosted presets default to false
    tool_calls             true to use native tool calls (default false: plain-text JSON)
    json_mode              true to request a JSON response format
    constrain              true to ask for structured output limited to the legal moves
                           (REL-001; servers such as Ollama 0.5+, llama.cpp, vLLM, OpenAI)
    strict_replies         true to turn off lenient reading of replies (REL-008)
    temperature            sent only when set
    max_output_tokens      default 1024
    timeout_s, retries     defaults 120 and 5 (about 30 s of backoff for rate limits)
    allow_insecure_http    allow sending the key over plain http to a remote host (SEC-009)
    provider               name to record in the log (default: the preset name or the URL's host)
    serve                  start the model server in a container instead of base_url (SPEC-033)

Named presets for common services (`openai`, `openrouter`, `claude`, `ollama`, ...) are
subclasses that only fill in defaults; see providers.py (ADP-020, ADR-0005).
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from agentplaykit.agents._http import Transport, post_json, urllib_transport
from agentplaykit.agents.config import (
    ConfigError,
    check_key_transport,
    check_price,
    flag,
    read_key,
    require,
)
from agentplaykit.agents.pricing import cost_usd, estimate_tokens, is_local_url
from agentplaykit.agents.prompting import (
    ACT_DESCRIPTION,
    ACT_SCHEMA,
    action_key,
    build_prompt,
    parse_text_reply,
    reply_from,
    reply_schema,
)
from agentplaykit.agents.serving import Server, ServeSpec, ServingError, ensure, parse_serve
from agentplaykit.core import Agent, AgentError, ProviderError
from agentplaykit.core.errors import CATALOG

_UNSTARTED = "http://127.0.0.1/v1"  # replaced by the model container's URL (SPEC-033)
_STRUCTURED = re.compile(r"response_format|json_schema|structured", re.I)


@dataclass(frozen=True)
class Preset:
    """Defaults for one OpenAI-compatible service (ADP-020). Config overrides every field.

    The empty Preset() is the generic `chat_api` adapter: no defaults, no extras.
    """

    base_url: Optional[str] = None  # None: generic, config must give base_url
    api_key_env: Optional[str] = None  # None: no key by default
    reported_cost: bool = False  # ask for and trust the provider's per-call cost (ADP-022)
    attribution: bool = False  # app_name / app_url become X-Title / HTTP-Referer (ADP-023)
    down_hint: Optional[str] = None  # fix shown when the server cannot be reached (ADP-024)
    # A fix for an HTTP error, from (status, error text); None keeps the generic text (HFM-003)
    status_hint: Optional[Callable[[int, str], Optional[str]]] = None
    forced_tool: bool = True  # REL-003 forces the act call; False sends "auto" (ADP-028)
    strict_schema: bool = False  # mark constrained output's schema "strict" (ADP-028)
    json_mode: bool = True  # False: the server rejects json_object; config error (ADP-028)

    @property
    def named(self) -> bool:
        """A named preset (not the generic adapter): logged under its own name."""
        return self.base_url is not None

    @property
    def hosted(self) -> bool:
        """A cloud service needing a key: never counted as a free local endpoint (ADP-020)."""
        return self.api_key_env is not None


def reported_cost(usage: Dict[str, Any]) -> Optional[float]:
    """The provider's own cost for a call, if it is a usable USD amount (ADP-022)."""
    value = usage.get("cost")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    cost = float(value)
    return cost if math.isfinite(cost) and cost >= 0 else None


class ChatApiAgent(Agent):
    kind = "chat_api"
    preset = Preset()
    constrains = True  # supports `constrain: true` (REL-001)

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        transport: Optional[Transport] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        preset = self.preset
        self.serve_spec: Optional[ServeSpec] = None
        self.server: Optional[Server] = None
        given = dict(config or {})
        if "serve" in given:  # SPEC-033: AgentPlay starts the server and sets base_url
            if "base_url" in given:
                raise ConfigError(
                    f'the {self.kind} adapter takes "serve" or "base_url", not both: '
                    "serve sets the agent's base_url",
                    "remove base_url to let AgentPlay start the server, or remove serve",
                )
            self.serve_spec = parse_serve(given["serve"], given.get("model"))
            config = {"api_key_env": None, "local": True, **given, "base_url": _UNSTARTED}
        elif preset.named:  # a preset only fills in what config leaves out (ADP-020)
            defaults = {"base_url": preset.base_url, "api_key_env": preset.api_key_env}
            config = {**defaults, **given}
        super().__init__(config)
        c = self.config
        self.base_url = require(c, "base_url", self.kind, "http://localhost:11434/v1").rstrip("/")
        self.model = require(c, "model", self.kind, "<model name>")
        self.key = read_key(c.get("api_key_env"), self.kind if preset.named else None)
        check_key_transport(self.base_url, self.key, c)
        self.price = check_price(c.get("price"))
        local_default = False if preset.hosted else is_local_url(self.base_url)
        self.local = bool(c.get("local", local_default))
        self.tool_mode = bool(c.get("tool_calls", False))
        self.transport = transport or urllib_transport
        self.sleep = sleep
        self.strict = flag(c, "strict_replies", self.kind)
        self.constrain = flag(c, "constrain", self.kind)
        if self.constrain and c.get("json_mode"):
            raise ConfigError(
                f'the {self.kind} adapter cannot use both "constrain" and "json_mode"',
                "use one: constrain already asks for JSON (remove json_mode)",
            )
        if c.get("json_mode") and not self.preset.json_mode:
            raise ConfigError(
                f'the {self.kind} adapter cannot use "json_mode": the server accepts only a schema',
                "use constrain: true instead (remove json_mode)",
            )

    def attach(self, server: Server) -> None:
        """Point the agent at its started model container (SRV-001)."""
        self.server = server
        self.base_url = server.base_url

    def serving_info(self) -> Optional[Dict[str, Any]]:
        """What served the model, for run_start (SRV-016); None without serve."""
        if self.serve_spec is None:
            return None
        if self.server is None:
            self.attach(ensure(self.serve_spec, who=f"model {self.model}"))
        assert self.server is not None
        return dict(self.server.info)

    def capabilities(self) -> Dict[str, bool]:
        return {
            "tool_calls": self.tool_mode,
            "vision": False,
            "json_mode": bool(self.config.get("json_mode", False)),
            **({"constrained": True} if self.constrain else {}),
        }

    def secrets(self) -> List[str]:
        return [self.key] if self.key else []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self.serve_spec is not None and self.server is None:  # not started beforehand
            try:
                self.attach(ensure(self.serve_spec, who=f"model {self.model}"))
            except ServingError as exc:  # the backend failed: not a forfeit (RUN-011)
                raise ProviderError(str(exc), retryable=False, code=exc.code, fix=exc.fix) from exc
        c = self.config
        system, user = build_prompt(request)
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": int(c.get("max_output_tokens", 1024)),
        }
        if "temperature" in c:
            payload["temperature"] = c["temperature"]
        actions = request.get("actions")
        if self.tool_mode:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": "act",
                        "description": ACT_DESCRIPTION,
                        "parameters": reply_schema(actions) if self.constrain else ACT_SCHEMA,
                    },
                }
            ]
            forced = self.constrain and self.preset.forced_tool
            payload["tool_choice"] = (  # REL-003: the act call is required (not ADP-028)
                {"type": "function", "function": {"name": "act"}} if forced else "auto"
            )
        elif self.constrain:  # REL-001, REL-002
            schema: Dict[str, Any] = {"name": "reply", "schema": reply_schema(actions)}
            if self.preset.strict_schema:
                schema["strict"] = True
            payload["response_format"] = {"type": "json_schema", "json_schema": schema}
        if c.get("json_mode"):
            payload["response_format"] = {"type": "json_object"}
        preset = self.preset
        if preset.reported_cost:
            payload["usage"] = {"include": True}
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        if preset.attribution:
            if c.get("app_url"):
                headers["HTTP-Referer"] = str(c["app_url"])
            if c.get("app_name"):
                headers["X-Title"] = str(c["app_name"])

        try:
            data, retries = post_json(
                f"{self.base_url}/chat/completions",
                payload,
                headers=headers,
                timeout=float(c.get("timeout_s", 120)),
                retries=int(c.get("retries", 5)),
                sleep=self.sleep,
                transport=self.transport,
                secrets=self.secrets(),
                server=self.base_url,
                down_hint=preset.down_hint,
                status_hint=preset.status_hint,
            )
        except ProviderError as exc:
            if (
                self.constrain
                and exc.code == "provider.bad_request"
                and _STRUCTURED.search(str(exc))
            ):
                raise ProviderError(  # REL-005
                    str(exc),
                    retryable=False,
                    attempt=exc.attempt,
                    code="provider.no_structured_output",
                    fix=CATALOG["provider.no_structured_output"].fix
                    + " (for Ollama, version 0.5 or later)",
                ) from exc
            raise
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AgentError(
                f"unexpected response from {self.base_url}: no choices[0].message"
            ) from exc

        reply: Optional[Dict[str, Any]] = None
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            if fn.get("name") == "act":
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError as exc:
                    raise AgentError(
                        f"tool call arguments are not JSON: {fn.get('arguments')!r}"
                    ) from exc
                if isinstance(args, dict) and action_key(args, self.strict):
                    reply = reply_from(args, actions, "tool", self.strict)
                    break
        mode = "tool" if reply is not None else "text"
        if reply is None:
            content = message.get("content")
            if isinstance(content, list):  # some servers return content parts
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            reply = parse_text_reply(
                content if isinstance(content, str) else "", actions, self.strict
            )

        usage = data.get("usage") or {}
        estimated = "prompt_tokens" not in usage
        if estimated:
            in_tokens = estimate_tokens(system + user)
            out_tokens = estimate_tokens(json.dumps(message))
        else:
            in_tokens = int(usage.get("prompt_tokens") or 0)
            out_tokens = int(usage.get("completion_tokens") or 0)
        cost = cost_usd(self.price, in_tokens, out_tokens, self.local)
        measured = reported_cost(usage) if preset.reported_cost else None
        if self.price is None and measured is not None:
            cost = measured  # measured by the provider, not guessed (ADP-022, ADR-0005)
        reply["usage"] = {"input_tokens": in_tokens, "output_tokens": out_tokens, "cost_usd": cost}
        if estimated:
            reply["usage"]["estimated"] = True
        reply["meta"] = {
            **(reply.get("meta") or {}),
            "provider": c.get("provider")
            or (self.kind if preset.named else urlparse(self.base_url).hostname),
            "model": data.get("model") or self.model,
            "mode": mode,
            "retries": retries,
        }
        return reply
