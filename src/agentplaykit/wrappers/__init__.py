# SPDX-License-Identifier: MIT
"""Built-in wrappers (SPEC-016 WRP-012..015): memory, instructions and format_hints.

They work with every agent kind and never call a model. Use them in a scenario:

    agents:
      - id: x
        use: ollama
        config: {model: "qwen2.5:3b"}
        wrap: [memory, {instructions: {text: "Be brief."}}, format_hints]
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from agentplaykit.agents.config import ConfigError
from agentplaykit.core import Wrapper


class Memory(Wrapper):
    """Shows the agent its last `turns` turns (default 10) (WRP-012).

    The memory is added to the request's notes as one line, "Your last turns: [...]", so the
    observation keeps its shape and every agent, scripted ones included, keeps working. Each
    remembered turn has the step, the messages received, the action, what the agent said, its
    reasoning, and why the action was rejected, if it was.
    """

    name = "memory"

    def __init__(self, config: Any = None) -> None:
        super().__init__(config)
        turns = self.config.get("turns", 10)
        if isinstance(turns, bool) or not isinstance(turns, int) or turns < 0:
            raise ConfigError(f"memory turns must be a whole number, got {turns!r}", "turns: 10")
        self.turns = turns
        self.memory: List[Dict[str, Any]] = []

    def reset(self, seed: int, agent_id: str) -> None:
        self.memory = []  # every game starts with an empty memory

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if request.get("last_error") and self.memory and "rejected" not in self.memory[-1]:
            self.memory[-1]["rejected"] = request["last_error"]
        recent = self.memory[-self.turns :] if self.turns else []
        if recent:
            text = "Your last turns: " + json.dumps(recent, ensure_ascii=False)
            request["notes"] = [*(request.get("notes") or []), text]
        return request

    def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
        self.memory.append(
            {
                "step": request.get("step"),
                "messages_received": [
                    {"from": m.get("from"), "text": m.get("text")}
                    for m in request.get("inbox") or []
                    if isinstance(m, dict)
                ],
                "action": reply.get("action"),
                "said": [s.get("text") for s in reply.get("say") or [] if isinstance(s, dict)],
                "reasoning": reply.get("reasoning"),
            }
        )
        return reply


class Instructions(Wrapper):
    """Adds `text` to the request's notes every turn (WRP-013)."""

    name = "instructions"

    def __init__(self, config: Any = None) -> None:
        super().__init__(config)
        text = self.config.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ConfigError(
                "the instructions wrapper needs text",
                'use {instructions: {text: "Send one short message every turn."}}',
            )
        self.text = text.strip()

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        request["notes"] = [*(request.get("notes") or []), self.text]
        return request


def example_reply(actions: Any) -> str:
    """A short valid reply built from the legal actions or their JSON Schema."""

    def from_schema(schema: Dict[str, Any]) -> Any:
        if isinstance(schema.get("examples"), list) and schema["examples"]:
            return schema["examples"][0]
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            return schema["enum"][0]
        kind = schema.get("type")
        if kind == "string":
            return "<your text>"
        if kind in ("integer", "number"):
            return schema.get("minimum", 0)
        if kind == "boolean":
            return True
        if kind == "object":
            props = schema.get("properties") or {}
            keys = schema.get("required") or list(props)
            return {k: from_schema(props.get(k) or {}) for k in keys}
        for key in ("oneOf", "anyOf"):
            if isinstance(schema.get(key), list) and schema[key]:
                return from_schema(schema[key][0])
        return "<your move>"

    if isinstance(actions, list):
        example = actions[0] if actions else "<your move>"
    elif isinstance(actions, dict):
        example = from_schema(actions)
    else:
        example = "<your move>"
    return json.dumps({"action": example}, ensure_ascii=False)


class FormatHints(Wrapper):
    """After a rejected reply, shows what a valid reply looks like (WRP-014)."""

    name = "format_hints"

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if not request.get("last_error"):
            return request
        actions = request.get("actions")
        hint = (
            'Your last reply was rejected. Reply with only a JSON object whose "action" is the '
            f"move itself, for example {example_reply(actions)}."
        )
        if isinstance(actions, list) and actions:
            shown = ", ".join(json.dumps(a, ensure_ascii=False) for a in actions[:10])
            more = " ..." if len(actions) > 10 else ""
            hint += f" Legal actions: {shown}{more}."
        hint += ' Messages go in "say"; they do not replace the action.'
        request["notes"] = [*(request.get("notes") or []), hint]
        return request


__all__ = ["FormatHints", "Instructions", "Memory", "example_reply"]
