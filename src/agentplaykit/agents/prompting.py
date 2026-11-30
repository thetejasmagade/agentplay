# SPDX-License-Identifier: MIT
"""The prompt every model adapter sends, and parsing of model replies (ADP-003, ADP-009).

All model adapters use exactly this text so that comparisons between models are fair.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import AgentError

SYSTEM = """You are an agent acting in a world run by AgentPlay.

Rules of this world:
{rules}

Each turn you receive a JSON message with: "you" (your agent id), "step", "observation" \
(what you can see now), "legal_actions" (a list of legal actions, or a JSON Schema the \
action must match), "inbox" (messages from other agents), "last_error" (why your previous \
action was rejected, if it was), "notes" and "limits".

Reply with only a JSON object and no other text:
{{"action": <one legal action>, "say": [{{"to": "<agent id or *>", "text": "<message>"}}], \
"reasoning": "<one short sentence>"}}
"say" and "reasoning" are optional; use "say" to talk to other agents. If a tool named \
"act" is offered, call it with the same fields instead."""

ACT_DESCRIPTION = "Take your action for this turn, optionally sending messages."
ACT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"description": "One legal action, exactly as listed in legal_actions."},
        "say": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "to": {"description": 'An agent id, a list of ids, or "*" for everyone.'},
                    "text": {"type": "string"},
                },
                "required": ["to", "text"],
            },
        },
        "reasoning": {"type": "string", "description": "One short sentence."},
    },
    "required": ["action"],
}
REPLY_KEYS = ("action", "say", "reasoning")
_FENCED = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def build_prompt(request: Dict[str, Any]) -> Tuple[str, str]:
    """(system, user) text for a Request. Identical for every model adapter."""
    system = SYSTEM.format(rules=request.get("rules") or "(no rules text given)")
    user = json.dumps(
        {
            "you": request.get("agent_id"),
            "step": request.get("step"),
            "observation": request.get("observation"),
            "legal_actions": request.get("actions"),
            "inbox": request.get("inbox", []),
            "last_error": request.get("last_error"),
            "notes": request.get("notes", []),
            "limits": request.get("limits", {}),
        },
        ensure_ascii=False,
    )
    return system, user


def _find_object(text: str) -> Optional[Dict[str, Any]]:
    candidates = [text.strip(), *_FENCED.findall(text)]
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and "action" in value:
            return value
    return None


def normalize_action(action: Any, actions: Any) -> Any:
    """Map e.g. "4" to 4 when the legal list holds 4 and not "4" (small models do this)."""
    if isinstance(actions, list) and action not in actions:
        for legal in actions:
            if str(legal) == str(action):
                return legal
    return action


def reply_from(obj: Dict[str, Any], actions: Any) -> Dict[str, Any]:
    reply = {k: obj[k] for k in REPLY_KEYS if k in obj}
    reply["action"] = normalize_action(reply["action"], actions)
    if "reasoning" in reply and not isinstance(reply["reasoning"], str):
        reply["reasoning"] = json.dumps(reply["reasoning"])
    return reply


def parse_text_reply(text: str, actions: Any) -> Dict[str, Any]:
    """Find the reply in free model text (plain-text mode, ADP-009)."""
    obj = _find_object(text or "")
    if obj is not None and "action" in obj:
        return reply_from(obj, actions)
    token = (text or "").strip().strip("\"'`. \n")
    if isinstance(actions, list):
        legal: List[Any] = [a for a in actions if str(a) == token]
        if legal:
            return {"action": legal[0]}
    snippet = (text or "").strip()[:200]
    raise AgentError(
        f'could not find a JSON reply with an "action" in the model output: {snippet!r}'
    )
