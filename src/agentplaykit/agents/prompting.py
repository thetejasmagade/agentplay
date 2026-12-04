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


def reply_schema(actions: Any) -> Dict[str, Any]:
    """The reply's JSON Schema for constrained output (REL-002): `reasoning` first, then an
    `action` limited to the legal actions (a list) or matching their schema, then `say`."""
    if isinstance(actions, list) and actions:
        action: Dict[str, Any] = {"enum": list(actions)}
    elif isinstance(actions, dict):
        action = dict(actions)
    else:
        action = {}
    action["description"] = ACT_SCHEMA["properties"]["action"]["description"]
    return {
        "type": "object",
        "properties": {
            "reasoning": ACT_SCHEMA["properties"]["reasoning"],
            "action": action,
            "say": ACT_SCHEMA["properties"]["say"],
        },
        "required": ["action"],
        "additionalProperties": False,
    }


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


OTHER_KEYS = ("move", "answer", "choice", "play")  # REL-006: the move under another key
LENIENT = ("other_key", "list", "prose")
READINGS = ("json", "tool", "text", "bare", *LENIENT)  # REL-009


def action_key(obj: Dict[str, Any], strict: bool = False) -> Optional[str]:
    """The key holding the action: `action`, else (lenient) exactly one of OTHER_KEYS or
    `action` in other letter case."""
    if "action" in obj:
        return "action"
    if strict:
        return None
    keys = [k for k in obj if k in OTHER_KEYS or k.lower() == "action"]
    return keys[0] if len(keys) == 1 else None


def _objects(text: str) -> List[Tuple[Dict[str, Any], bool]]:
    """Every JSON object in the text, with whether it is the whole text."""
    found: List[Tuple[Dict[str, Any], bool]] = []
    try:
        whole = json.loads(text.strip())
    except ValueError:
        whole = None
    if isinstance(whole, dict):
        found.append((whole, True))
    for candidate in _FENCED.findall(text):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append((value, False))
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append((value, False))
    return found


def normalize_action(action: Any, actions: Any) -> Any:
    """Map e.g. "4" to 4 when the legal list holds 4 and not "4" (small models do this)."""
    if isinstance(actions, list) and action not in actions:
        for legal in actions:
            if str(legal) == str(action):
                return legal
    return action


def _is_legal(action: Any, actions: List[Any]) -> bool:
    return any(str(a) == str(action) for a in actions)


def reply_from(
    obj: Dict[str, Any], actions: Any, read: str = "json", strict: bool = False
) -> Dict[str, Any]:
    """The reply in a JSON object. `meta.read` says how the action was found (REL-009)."""
    key = action_key(obj, strict) or "action"
    reply = {k: obj[k] for k in REPLY_KEYS if k in obj and k != "action"}
    action = obj[key]
    if key != "action":
        read = "other_key"
    if (
        not strict
        and isinstance(actions, list)
        and isinstance(action, list)
        and len(action) == 1
        and action not in actions
        and _is_legal(action[0], actions)
    ):  # REL-006: a list of one legal move
        action, read = action[0], ("list" if read != "other_key" else read)
    reply["action"] = normalize_action(action, actions)
    if "reasoning" in reply and not isinstance(reply["reasoning"], str):
        reply["reasoning"] = json.dumps(reply["reasoning"])
    reply["meta"] = {"read": read}
    return reply


def _words(move: Any) -> str:
    """A legal move as it may appear in prose: chess check marks dropped (REL-006)."""
    text = str(move)
    return text.rstrip("+#") or text


def _named(text: str, actions: List[Any]) -> List[Any]:
    """The legal actions the text names as whole words, letter case ignored, in order."""
    named = []
    for move in actions:
        word = _words(move)
        pattern = r"(?<![\w-])" + re.escape(word) + r"[+#]?(?![\w-])"
        if word.strip() and re.search(pattern, text, re.I):
            named.append(move)
    return named


def parse_text_reply(text: str, actions: Any, strict: bool = False) -> Dict[str, Any]:
    """Find the reply in free model text (plain-text mode, ADP-009, REL-006).

    In order: a JSON object with `action` (the whole text, else one inside it), a reply that is
    only a legal move, then, unless `strict`, a JSON object with the move under another key, and
    prose that names exactly one legal move. `meta.read` says which (REL-009).
    """
    text = text or ""
    objects = _objects(text)
    for obj, whole in objects:
        if "action" in obj:
            return reply_from(obj, actions, "json" if whole else "text", strict)
    token = text.strip().strip("\"'`. \n")
    if isinstance(actions, list):
        legal: List[Any] = [a for a in actions if str(a) == token]
        if legal:
            return {"action": legal[0], "meta": {"read": "bare"}}
    if not strict:
        for obj, _whole in objects:
            if action_key(obj) is not None:
                return reply_from(obj, actions, "other_key", strict)
        if not objects and isinstance(actions, list):
            named = _named(text, actions)
            if len(named) == 1:
                return {"action": named[0], "meta": {"read": "prose"}}
            if len(named) > 1:  # REL-007
                shown = [json.dumps(m, ensure_ascii=False) for m in named[:6]]
                listed = ("both " if len(shown) == 2 else "") + ", ".join(shown[:-1])
                listed += " and " + shown[-1]
                example = json.dumps({"action": named[0]}, ensure_ascii=False)
                raise AgentError(f"your reply names {listed}; reply like {example}")
    snippet = text.strip()[:200]
    raise AgentError(
        f'could not find a JSON reply with an "action" in the model output: {snippet!r}'
    )
