# SPDX-License-Identifier: MIT
"""A debate world: agents take turns arguing a topic, and each move is one argument.

Built with the world helpers (SPEC-017): `TurnBased` handles turns and rounds, and
`TextMoves` handles free-text moves. Written for small models, from real runs with qwen2.5:3b
and llama3.2:3b:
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

from typing import Any, Dict, List

from agentplaykit.worlds import TextMoves, TurnBased


class Debate(TurnBased, TextMoves):
    name = "debate"
    version = "2"
    move_name = "argument"
    decided_by = "judge"  # no rule-based winner: a judge decides (ENV-020)

    def sides(self) -> Dict[str, str]:
        default = {"a": "for", "b": "against"}
        return {str(a): str(s) for a, s in (self.config.get("sides") or default).items()}

    def agents(self) -> List[str]:
        return list(self.sides())

    @property
    def rules(self) -> str:  # type: ignore[override]
        return (
            f"This is a debate. Topic: {self.config.get('topic', 'Who is better?')}\n"
            "Agents take turns. On your turn, your action IS your argument, written as plain "
            'text: {"action": "I am better because ..."}. Do not put the argument only in '
            '"say". Defend your side, answer the other side\'s last point, stay on topic, '
            f"and keep it under {self._max()} characters."
        )

    def observe(self, agent: str) -> Dict[str, Any]:
        sides = self.sides()
        return {
            "topic": str(self.config.get("topic", "Who is better?")),
            "your_side": sides.get(agent, ""),
            "other_sides": {a: s for a, s in sides.items() if a != agent},
            "debate_so_far": [{"by": h["by"], "argument": h["move"]} for h in self.history],
            "your_arguments_left": self.moves_left(agent),
        }
