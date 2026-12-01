# SPDX-License-Identifier: MIT
"""Helpers that make common worlds short to write (SPEC-017 WLD-001..004).

Combine `TurnBased` with one of the move helpers, and write only what makes your world
different:

    class Debate(TurnBased, TextMoves):
        rounds, max_chars, too_long, move_name = 4, 400, "cut", "argument"

        def observe(self, agent):
            return {"topic": self.config["topic"], "debate_so_far": self.history}

Everything here uses only the public `Environment` interface, so the runner treats a helper
world exactly like a hand-written one.
"""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Environment

__all__ = ["ChoiceMoves", "Moves", "TextMoves", "TurnBased"]


class Moves(Environment):
    """Default move hooks, shared by every helper so a move helper's own hooks always win."""

    def check_move(self, agent: str, action: Any) -> Optional[str]:
        return None

    def to_move(self, agent: str, action: Any) -> Tuple[Any, Dict[str, Any]]:
        """The move to record for a legal action, and any `info` about how it was read."""
        return action, {}


class TurnBased(Moves):
    """Agents act one at a time, in the order of `agents()`, for `rounds` moves each (WLD-002).

    Set `players` (or config `players`) to name the agents, and `rounds` (or config `rounds`;
    `None` means no limit). Implement `observe`, and optionally:

    - `setup(seed)` to create per-game state (`self.rng` is already seeded);
    - `play(agent, move)` for what a move does; return a dict to add to the step's `info`;
    - `outcome()`; by default it names `self.winners` (empty: a draw).

    Call `self.finish()` to end the game early. Every accepted move is in `self.history` as
    `{"by", "move", "step"}`.
    """

    players: Optional[List[str]] = None
    rounds: Optional[int] = 4

    # ---- the parts an author usually writes ----
    def setup(self, seed: int) -> None:  # noqa: B027 (optional hook)
        """Create per-game state."""

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        """What a legal move does; may return extra `info` for the step result."""
        return None

    # ---- turn order and the end of the game ----
    def reset(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.history: List[Dict[str, Any]] = []
        self.winners: List[str] = []
        self.over = False
        self.setup(seed)

    def agents(self) -> List[str]:
        names = self.config.get("players") or self.players or ["a", "b"]
        return [str(n) for n in names]

    def max_rounds(self) -> Optional[int]:
        value = self.config.get("rounds", self.rounds)
        return None if value is None else int(value)

    def finish(self, winners: Optional[List[str]] = None) -> None:
        """End the game now, optionally naming the winners."""
        self.over = True
        if winners is not None:
            self.winners = list(winners)

    def done(self) -> bool:
        limit = self.max_rounds()
        return self.over or (limit is not None and len(self.history) >= limit * len(self.agents()))

    def to_act(self) -> List[str]:
        ids = self.agents()
        return [] if self.done() else [ids[len(self.history) % len(ids)]]

    def moves_left(self, agent: str) -> Optional[int]:
        limit = self.max_rounds()
        made = sum(1 for h in self.history if h["by"] == agent)
        return None if limit is None else limit - made

    # ---- moves: check_move and to_move come from a move helper (TextMoves, ChoiceMoves) ----
    def check(self, agent: str, action: Any) -> Optional[str]:
        return self.check_move(agent, action)

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        move, info = self.to_move(agent, action)
        step = len(self.history)
        self.history.append({"by": agent, "move": move, "step": step})
        extra = self.play(agent, move)
        if extra:
            info = {**info, **extra}
        return {"info": info} if info else None

    def outcome(self) -> Dict[str, Any]:
        return {
            "winners": list(self.winners),
            "scores": {a: 1.0 if a in self.winners else 0.0 for a in self.agents()},
        }


PLACEHOLDERS = ("argument", "move", "action", "answer", "text", "message", "reply", "response")


class TextMoves(Moves):
    """The move is free text (WLD-003). Set `move_name` (shown in hints, default "move"),
    `max_chars` (default 400) and `too_long` ("reject" or "cut"); config overrides them.

    A move may also arrive as `{"<move_name>": text}`. A move that is only a placeholder word,
    such as "argument", gets a hint that says what to send.
    """

    move_name: str = "move"
    max_chars: int = 400
    too_long: str = "reject"

    def _max(self) -> int:
        return int(self.config.get("max_chars", self.max_chars))

    def _cut(self) -> bool:
        return str(self.config.get("too_long", self.too_long)) == "cut"

    def _example(self) -> str:
        return json.dumps({"action": f"<your {self.move_name} as plain text>"})

    def actions(self, agent: str) -> Dict[str, Any]:
        schema: Dict[str, Any] = {
            "type": "string",
            "minLength": 1,
            "description": f"Your {self.move_name} itself, as plain text.",
        }
        if not self._cut():
            schema["maxLength"] = self._max()
        return schema

    def text_of(self, action: Any) -> Optional[str]:
        if isinstance(action, dict) and len(action) == 1:
            action = action.get(self.move_name)
        return action.strip() if isinstance(action, str) else None

    def check_move(self, agent: str, action: Any) -> Optional[str]:
        text = self.text_of(action)
        if text is None:
            return f"your action must be your {self.move_name} as plain text: {self._example()}"
        if not text:
            return f"the {self.move_name} is empty; send it as {self._example()}"
        word = text.lower().strip(".:!\"'<> ")
        if word in PLACEHOLDERS or word in (self.move_name, f"your {self.move_name}"):
            return (
                f'your action was just the word "{text}"; write the {self.move_name} itself as '
                f'the action, for example {self._example()}, not only in "say"'
            )
        if len(text) > self._max() and not self._cut():
            return (
                f"too long: {len(text)} characters; keep your {self.move_name} under "
                f"{self._max()} characters and send it as {self._example()}"
            )
        return None

    def to_move(self, agent: str, action: Any) -> Tuple[Any, Dict[str, Any]]:
        text = self.text_of(action) or ""
        if self._cut() and len(text) > self._max():
            return text[: self._max() - 3].rstrip() + "...", {"cut": True}
        return text, {}


class ChoiceMoves(Moves):
    """The move is one of a list (WLD-004). Implement `legal(agent) -> list`.

    A move that matches a legal one after normalisation is accepted, the same way for every
    agent: numbers sent as text ("4" for 4), letter case and spaces ("Rock " for "rock"). The
    step's `info.normalised` then says what was sent and what it was read as.
    """

    def legal(self, agent: str) -> List[Any]:
        raise NotImplementedError("implement legal(agent) to list the legal moves")

    def actions(self, agent: str) -> List[Any]:
        return list(self.legal(agent))

    def match(self, agent: str, action: Any) -> Tuple[bool, Any]:
        """(True, the legal move) when `action` is legal as sent or after normalisation."""

        def same(a: Any, b: Any) -> bool:
            return bool(a == b) and type(a) is type(b)

        legal = self.legal(agent)
        if any(same(action, m) for m in legal):
            return True, action
        candidates: List[Any] = []
        if isinstance(action, str):
            text = action.strip().lower()
            candidates += [m for m in legal if isinstance(m, str) and m.strip().lower() == text]
            if text.lstrip("-").isdigit():
                candidates.append(int(text))
        elif isinstance(action, float) and action.is_integer():
            candidates.append(int(action))
        elif isinstance(action, int) and not isinstance(action, bool):
            candidates.append(str(action))
        for c in candidates:
            for m in legal:
                if same(c, m):
                    return True, m
        return False, None

    def check_move(self, agent: str, action: Any) -> Optional[str]:
        ok, _ = self.match(agent, action)
        if ok:
            return None
        legal = self.legal(agent)
        shown = ", ".join(json.dumps(m, ensure_ascii=False) for m in legal[:12])
        more = " ..." if len(legal) > 12 else ""
        example = json.dumps({"action": legal[0]}, ensure_ascii=False) if legal else "{}"
        return (
            f"{json.dumps(action, ensure_ascii=False, default=str)} is not a legal move; legal "
            f"moves: {shown}{more}. Reply like {example}"
        )

    def to_move(self, agent: str, action: Any) -> Tuple[Any, Dict[str, Any]]:
        _, move = self.match(agent, action)
        if move == action and type(move) is type(action):
            return move, {}
        return move, {"normalised": {"sent": action, "read_as": move}}
