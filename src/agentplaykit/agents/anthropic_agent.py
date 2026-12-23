# SPDX-License-Identifier: MIT
"""Claude models through the official Anthropic SDK (ADP-005, ADP-018).

The SDK is installed with agentplaykit (ADR-0014). Config:

    model (required)       a Claude model id
    api_key_env            env var holding the key (default: the SDK's own credential lookup)
    price                  {input_per_mtok, output_per_mtok} in USD (no built-in prices)
    tool_calls             default true (tool_choice auto; text is parsed as a fallback)
    max_output_tokens      default 16000
    temperature, top_p     sent only when set (some models reject them)
    timeout_s, retries     defaults 600 and 5
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from agentplaykit.agents._http import (
    Failure,
    call_with_retries,
    provider_fix,
    retry_after,
    scrub,
)
from agentplaykit.agents.config import ConfigError, check_price, flag, read_key, require
from agentplaykit.agents.pricing import cost_usd
from agentplaykit.agents.prompting import (
    ACT_DESCRIPTION,
    ACT_SCHEMA,
    action_key,
    build_prompt,
    parse_text_reply,
    reply_from,
)
from agentplaykit.core import Agent, AgentError
from agentplaykit.core.errors import clean, status_code


class AnthropicAgent(Agent):
    kind = "anthropic"

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(config)
        c = self.config
        self.strict = flag(c, "strict_replies", self.kind)
        self.model = require(c, "model", "anthropic", "<Claude model id>")
        self.key = read_key(c.get("api_key_env"))
        self.price = check_price(c.get("price"))
        self.sleep = sleep
        if client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise ImportError(  # installed by default; missing only after --no-deps (ADP-007)
                    "the anthropic adapter needs the Anthropic SDK: pip install anthropic"
                ) from exc
            kwargs: Dict[str, Any] = {"max_retries": 0, "timeout": float(c.get("timeout_s", 600))}
            if self.key:
                kwargs["api_key"] = self.key
            try:
                client = anthropic.Anthropic(**kwargs)
            except Exception as exc:  # e.g. no credentials found
                raise ConfigError(
                    f"cannot create the Anthropic client: {exc}",
                    "set api_key_env to the variable holding your key (e.g. ANTHROPIC_API_KEY)",
                ) from exc
        self.client = client

    def capabilities(self) -> Dict[str, bool]:
        return {
            "tool_calls": bool(self.config.get("tool_calls", True)),
            "vision": False,
            "json_mode": False,
        }

    def secrets(self) -> List[str]:
        return [self.key] if self.key else []

    def _classify(self, exc: BaseException) -> Optional[Failure]:
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            text = getattr(exc, "message", None) or str(exc)
            headers = getattr(getattr(exc, "response", None), "headers", None) or {}
            retryable = status in (408, 409, 429) or status >= 500
            code = status_code(status, str(text))  # 529 "overloaded" is provider.unavailable
            fix = provider_fix(code, "https://api.anthropic.com/v1", {"model": self.model})
            return Failure(
                retryable,
                scrub(f"{status} from the Anthropic API: {clean(text)}", self.secrets()),
                retry_after(headers),
                code=code,
                fix=fix,
            )
        name = type(exc).__name__
        if "authentication method" in str(exc).lower():  # the SDK found no credentials (ADP-018)
            return Failure(
                False,
                "the Anthropic SDK found no credentials: no ANTHROPIC_API_KEY and no sign-in",
                code="provider.auth",
                fix="set ANTHROPIC_API_KEY, sign in with `ant auth login`, or set api_key_env to "
                "the variable that holds your key",
            )
        if "Timeout" in name:
            return Failure(
                True,
                scrub(f"no response from the Anthropic API: {exc}", self.secrets()),
                code="provider.timeout",
            )
        if "Connection" in name:
            return Failure(
                True,
                scrub(f"cannot reach the Anthropic API: {exc}", self.secrets()),
                code="provider.unreachable",
            )
        return None

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        c = self.config
        system, user = build_prompt(request)
        kwargs: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(c.get("max_output_tokens", 16000)),
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if c.get("tool_calls", True):
            kwargs["tools"] = [
                {"name": "act", "description": ACT_DESCRIPTION, "input_schema": ACT_SCHEMA}
            ]
            kwargs["tool_choice"] = {
                "type": "auto"
            }  # forced tool choice is rejected by some models
        for key in ("temperature", "top_p"):
            if key in c:
                kwargs[key] = c[key]

        response, retries = call_with_retries(
            lambda: self.client.messages.create(**kwargs),
            self._classify,
            retries=int(c.get("retries", 5)),
            sleep=self.sleep,
        )
        if getattr(response, "stop_reason", None) == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details is not None else None
            raise AgentError(f"the model refused (category: {category or 'unspecified'})")

        actions = request.get("actions")
        reply: Optional[Dict[str, Any]] = None
        texts: List[str] = []
        for block in getattr(response, "content", None) or []:
            kind = getattr(block, "type", None)
            if kind == "tool_use" and getattr(block, "name", None) == "act":
                data = getattr(block, "input", None)
                if isinstance(data, dict) and action_key(data, self.strict):
                    reply = reply_from(data, actions, "tool", self.strict)
                    break
            elif kind == "text":
                texts.append(getattr(block, "text", ""))
        mode = "tool" if reply is not None else "text"
        if reply is None:
            reply = parse_text_reply("\n".join(texts), actions, self.strict)

        usage = getattr(response, "usage", None)
        in_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        out_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        reply["usage"] = {
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "cost_usd": cost_usd(self.price, in_tokens, out_tokens, local=False),
        }
        reply["meta"] = {
            **(reply.get("meta") or {}),
            "provider": "anthropic",
            "model": getattr(response, "model", None) or self.model,
            "mode": mode,
            "retries": retries,
        }
        return reply
