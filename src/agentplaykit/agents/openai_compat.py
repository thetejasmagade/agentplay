# SPDX-License-Identifier: MIT
"""Any OpenAI-compatible chat endpoint (ADP-004, ADP-017).

Works with OpenAI, OpenRouter and local servers such as Ollama, LM Studio, vLLM and
llama.cpp. Standard library only. Config:

    base_url (required)    e.g. http://localhost:11434/v1 or https://openrouter.ai/api/v1
    model (required)
    api_key_env            name of the environment variable holding the key (optional)
    price                  {input_per_mtok, output_per_mtok} in USD; local servers default to 0
    local                  override local-server detection (bool)
    tool_calls             true to use native tool calls (default false: plain-text JSON)
    json_mode              true to request a JSON response format
    temperature            sent only when set
    max_output_tokens      default 1024
    timeout_s, retries     defaults 120 and 5 (about 30 s of backoff for rate limits)
    allow_insecure_http    allow sending the key over plain http to a remote host (SEC-009)
    provider               name to record in the log (default: the URL's host)
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from agentplaykit.agents._http import Transport, post_json, urllib_transport
from agentplaykit.agents.config import check_key_transport, check_price, read_key, require
from agentplaykit.agents.pricing import cost_usd, estimate_tokens, is_local_url
from agentplaykit.agents.prompting import (
    ACT_DESCRIPTION,
    ACT_SCHEMA,
    build_prompt,
    parse_text_reply,
    reply_from,
)
from agentplaykit.core import Agent, AgentError


class OpenAICompatAgent(Agent):
    kind = "openai_compat"

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        transport: Optional[Transport] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(config)
        c = self.config
        self.base_url = require(c, "base_url", "openai_compat", "http://localhost:11434/v1").rstrip(
            "/"
        )
        self.model = require(c, "model", "openai_compat", "<model name>")
        self.key = read_key(c.get("api_key_env"))
        check_key_transport(self.base_url, self.key, c)
        self.price = check_price(c.get("price"))
        self.local = bool(c.get("local", is_local_url(self.base_url)))
        self.tool_mode = bool(c.get("tool_calls", False))
        self.transport = transport or urllib_transport
        self.sleep = sleep

    def capabilities(self) -> Dict[str, bool]:
        return {
            "tool_calls": self.tool_mode,
            "vision": False,
            "json_mode": bool(self.config.get("json_mode", False)),
        }

    def secrets(self) -> List[str]:
        return [self.key] if self.key else []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        c = self.config
        system, user = build_prompt(request)
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": int(c.get("max_output_tokens", 1024)),
        }
        if "temperature" in c:
            payload["temperature"] = c["temperature"]
        if self.tool_mode:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": "act",
                        "description": ACT_DESCRIPTION,
                        "parameters": ACT_SCHEMA,
                    },
                }
            ]
            payload["tool_choice"] = "auto"
        if c.get("json_mode"):
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}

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
        )
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AgentError(
                f"unexpected response from {self.base_url}: no choices[0].message"
            ) from exc

        actions = request.get("actions")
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
                if isinstance(args, dict) and "action" in args:
                    reply = reply_from(args, actions)
                    break
        mode = "tool" if reply is not None else "text"
        if reply is None:
            content = message.get("content")
            if isinstance(content, list):  # some servers return content parts
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            reply = parse_text_reply(content if isinstance(content, str) else "", actions)

        usage = data.get("usage") or {}
        estimated = "prompt_tokens" not in usage
        if estimated:
            in_tokens = estimate_tokens(system + user)
            out_tokens = estimate_tokens(json.dumps(message))
        else:
            in_tokens = int(usage.get("prompt_tokens") or 0)
            out_tokens = int(usage.get("completion_tokens") or 0)
        reply["usage"] = {
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "cost_usd": cost_usd(self.price, in_tokens, out_tokens, self.local),
        }
        if estimated:
            reply["usage"]["estimated"] = True
        reply["meta"] = {
            "provider": c.get("provider") or urlparse(self.base_url).hostname,
            "model": data.get("model") or self.model,
            "mode": mode,
            "retries": retries,
        }
        return reply
