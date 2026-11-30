# SPDX-License-Identifier: MIT
"""Message bus between agents (SPEC-008)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

Message = Dict[str, Any]


class MessageBus:
    """Validates, orders and delivers messages. The runner logs what `post` returns."""

    def __init__(
        self,
        agents: Sequence[str],
        *,
        enabled: bool = True,
        max_chars: int = 500,
        max_per_turn: int = 3,
    ) -> None:
        self.agents = list(agents)
        self.enabled = enabled
        self.max_chars = max_chars
        self.max_per_turn = max_per_turn
        self._pos = {a: i for i, a in enumerate(self.agents)}
        self._pending: Dict[str, List[Tuple[Tuple[int, int, int], Message]]] = {
            a: [] for a in self.agents
        }
        self._notes: Dict[str, List[str]] = {a: [] for a in self.agents}
        self._counter = 0

    def post(self, sender: str, say: Any, step: int) -> Tuple[List[Message], List[Message]]:
        """Queue a sender's `say` list. Returns (sent messages, dropped messages)."""
        sent: List[Message] = []
        dropped: List[Message] = []
        if say is None or say == []:
            return sent, dropped
        items = say if isinstance(say, list) else [say]
        for index, item in enumerate(items):
            to = item.get("to") if isinstance(item, dict) else None
            text = item.get("text") if isinstance(item, dict) else None
            recipients, reason = self._check(sender, index, item, to, text)
            if reason is not None:
                cut = text[: self.max_chars] if isinstance(text, str) else None
                dropped.append(
                    {"from": sender, "to": to, "text": cut, "step": step, "reason": reason}
                )
                self._notes[sender].append(f"message dropped: {reason}")
                continue
            message = {"from": sender, "to": to, "text": text, "step": step}
            for r in recipients:
                self._counter += 1
                key = (step, self._pos[sender], self._counter)
                self._pending[r].append((key, dict(message)))
            sent.append(message)
        return sent, dropped

    def _check(
        self, sender: str, index: int, item: Any, to: Any, text: Any
    ) -> Tuple[List[str], Optional[str]]:
        if not self.enabled:
            return [], "this world does not allow messages"
        if index >= self.max_per_turn:
            return [], f"more than {self.max_per_turn} messages in one turn"
        if not isinstance(item, dict) or not isinstance(text, str) or to is None:
            return [], 'each message needs "to" and a "text" string'
        if len(text) > self.max_chars:
            return [], f"message longer than {self.max_chars} characters"
        if to == "*":
            return [a for a in self.agents if a != sender], None
        targets = [to] if isinstance(to, str) else to
        if (
            not isinstance(targets, list)
            or not targets
            or not all(isinstance(t, str) for t in targets)
        ):
            return [], '"to" must be an agent id, a list of ids, or "*"'
        for t in targets:
            if t == sender:
                return [], "cannot send a message to yourself"
            if t not in self._pos:
                return [], f'unknown recipient "{t}"'
        return list(dict.fromkeys(targets)), None

    def inbox(self, agent: str) -> List[Message]:
        """Messages for `agent` in stable order (MSG-004); each is delivered once."""
        pending = sorted(self._pending.get(agent, []), key=lambda p: p[0])
        self._pending[agent] = []
        return [m for _, m in pending]

    def notes(self, agent: str) -> List[str]:
        out = self._notes.get(agent, [])
        self._notes[agent] = []
        return out
