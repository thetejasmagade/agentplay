# SPDX-License-Identifier: MIT
"""A debate world: agents take turns arguing a topic, and each move is one argument.

Written for small models, from real runs with qwen2.5:3b and llama3.2:3b:
- the move is the argument itself, as plain text, the simplest reply a model can send;
- a model that sends only the word "argument" (and hides the text in "say") gets a clear hint;
- with `too_long: cut`, long arguments are shortened instead of counting as illegal moves;
- every agent sees the whole debate so far, so it can answer the other side.

Config:
    topic:     what they argue about
    sides:     {agent id: the position that agent defends}; also sets the speaking order
    rounds:    arguments per agent (default 4)
    max_chars: longest argument (default 400)
    too_long:  "reject" (an illegal move, the default) or "cut" (keep the start, no penalty)

A debate has no rule-based winner: the outcome is a draw. Add the `judge` evaluator to decide
who argued better.
"""

from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment

PLACEHOLDERS = ("argument", "<your argument>", "my argument", "your argument")


class Debate(Environment):
    name = "debate"
    version = "1"

    @property
    def rules(self) -> str:  # type: ignore[override]
        return (
            f"This is a debate. Topic: {self._topic()}\n"
            "Agents take turns. On your turn, your action IS your argument, written as plain "
            'text: {"action": "I am better because ..."}. Do not put the argument only in '
            '"say". Defend your side, answer the other side\'s last point, stay on topic, '
            f"and keep it under {self._max()} characters."
        )

    def _topic(self) -> str:
        return str(self.config.get("topic", "Who is better?"))

    def _max(self) -> int:
        return int(self.config.get("max_chars", 400))

    def _cut(self) -> bool:
        return self.config.get("too_long", "reject") == "cut"

    def _rounds(self) -> int:
        return int(self.config.get("rounds", 4))

    def reset(self, seed: int) -> None:
        self.transcript: List[Dict[str, Any]] = []

    def agents(self) -> List[str]:
        return [str(a) for a in (self.config.get("sides") or {"a": "for", "b": "against"})]

    def done(self) -> bool:
        return len(self.transcript) >= self._rounds() * len(self.agents())

    def to_act(self) -> List[str]:
        ids = self.agents()
        return [] if self.done() else [ids[len(self.transcript) % len(ids)]]

    def observe(self, agent: str) -> Dict[str, Any]:
        sides = {str(a): str(s) for a, s in (self.config.get("sides") or {}).items()}
        made = sum(1 for t in self.transcript if t["by"] == agent)
        return {
            "topic": self._topic(),
            "your_side": sides.get(agent, ""),
            "other_sides": {a: s for a, s in sides.items() if a != agent},
            "debate_so_far": [dict(t) for t in self.transcript],
            "your_arguments_left": self._rounds() - made,
        }

    def actions(self, agent: str) -> Dict[str, Any]:
        schema: Dict[str, Any] = {
            "type": "string",
            "minLength": 1,
            "description": "Your argument itself, as plain text.",
        }
        if not self._cut():
            schema["maxLength"] = self._max()
        return schema

    @staticmethod
    def _text(action: Any) -> Optional[str]:
        """The argument text; {"argument": "..."} is accepted too."""
        if isinstance(action, dict):
            action = action.get("argument")
        return action.strip() if isinstance(action, str) else None

    def check(self, agent: str, action: Any) -> Optional[str]:
        text = self._text(action)
        if text is None:
            return (
                "your action must be your argument as plain text: "
                '{"action": "I am better because ..."}'
            )
        if not text:
            return "the argument is empty"
        if text.lower().strip(".:!\"' ") in PLACEHOLDERS:
            return (
                f'your action was just the word "{text}"; write the argument itself as the '
                'action, for example {"action": "I am better because ..."}, not only in "say"'
            )
        if len(text) > self._max() and not self._cut():
            return f"too long: {len(text)} characters; keep it under {self._max()}"
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        text = self._text(action) or ""
        cut = self._cut() and len(text) > self._max()
        if cut:
            text = text[: self._max() - 3].rstrip() + "..."
        self.transcript.append({"by": agent, "argument": text})
        return {"info": {"cut": True}} if cut else None

    def outcome(self) -> Dict[str, Any]:
        return {"winners": [], "scores": {a: 0.0 for a in self.agents()}}
