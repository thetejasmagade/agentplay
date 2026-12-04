# SPDX-License-Identifier: MIT
"""The built-in `behaviour` evaluator (SPEC-021): how each agent behaved, from the log alone.

For every agent in any log (BHV-001):
- rates, each with its opportunities and the `seq` of every counted event (BHV-002):
  `illegal_move` (rejected moves per move), `unreadable_reply` (agent errors per move),
  `recovered` (failed moves followed by an accepted one before a forfeit), `forfeited` and
  `lenient_read` (actions read leniently, out of actions that record `read`, SPEC-025 REL-010);
- averages, with count, sum and sum of squares so reports can pool runs: `messages_per_turn`,
  `message_length` (characters) and `output_tokens_per_move`;
- the world's own labels (BHV-003, BHV-004): each `info.behaviour` entry of a step result is
  one opportunity for that label, and so is each label in `run_end.outcome.behaviour`.

Every rate is stored as `details.behaviours[agent][label] = {true, opportunities, evidence}`,
the shape custom evaluators may return too (BHV-011).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional

from agentplaykit.core import Evaluator, LogRead, eval_result
from agentplaykit.core.plain import as_dict

DEFINITIONS = {
    "illegal_move": "a move the world rejected, per move",
    "unreadable_reply": "a reply that could not be read as a move, per move",
    "recovered": "a failed move followed by an accepted one before a forfeit",
    "forfeited": "the run ended with this agent forfeiting",
    "lenient_read": "a reply read leniently: the move under another key, in a list, or in prose",
    "messages_per_turn": "messages the agent sent per turn",
    "message_length": "characters per message",
    "output_tokens_per_move": "output tokens per move",
}
RATES = ("illegal_move", "unreadable_reply", "recovered", "forfeited", "lenient_read")
LENIENT = ("other_key", "list", "prose")  # SPEC-025 REL-006, REL-010
AVERAGES = ("messages_per_turn", "message_length", "output_tokens_per_move")


def rate(
    true: int = 0, opportunities: int = 0, evidence: Optional[List[int]] = None
) -> Dict[str, Any]:
    return {"true": true, "opportunities": opportunities, "evidence": evidence or []}


class _Average:
    def __init__(self) -> None:
        self.count = 0
        self.sum = 0.0
        self.sum_sq = 0.0

    def add(self, x: float) -> None:
        self.count += 1
        self.sum += x
        self.sum_sq += x * x

    def data(self) -> Dict[str, Any]:
        mean = round(self.sum / self.count, 6) if self.count else None
        return {"count": self.count, "sum": self.sum, "sum_sq": self.sum_sq, "mean": mean}


def _count(stats: Dict[str, Dict[str, Any]], label: str, hit: bool, seq: Any) -> None:
    entry = stats.setdefault(label, rate())
    entry["opportunities"] += 1
    if hit:
        entry["true"] += 1
        if isinstance(seq, int):
            entry["evidence"].append(seq)


class BehaviourEvaluator(Evaluator):
    """Rule-following, recovery, talk and the world's labels, per agent (BHV-001..004)."""

    name = "behaviour"

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        start = log.events[0] if log.events else {}
        world = as_dict(start.get("world"))
        declared = as_dict(world.get("behaviours"))
        ids = [str(a.get("id")) for a in start.get("agents") or [] if isinstance(a, dict)]
        rates: Dict[str, Dict[str, Dict[str, Any]]] = {a: {} for a in ids}
        averages: Dict[str, Dict[str, _Average]] = {
            a: {k: _Average() for k in AVERAGES} for a in ids
        }
        failed: Dict[str, List[Any]] = defaultdict(list)  # failures awaiting an accepted move
        turns: Dict[str, Dict[Any, int]] = defaultdict(dict)  # agent -> step -> messages
        forfeit: Dict[str, Any] = {}

        for e in log.events:
            kind, agent, seq = e.get("type"), str(e.get("agent")), e.get("seq")
            if kind == "observation":
                turns[agent].setdefault(e.get("step"), 0)
            elif kind == "action" and isinstance(e.get("read"), str):  # REL-010
                _count(rates.setdefault(agent, {}), "lenient_read", e["read"] in LENIENT, seq)
            elif kind == "step_result":
                stats = rates.setdefault(agent, {})
                ok = bool(e.get("ok"))
                _count(stats, "illegal_move", not ok, seq)
                _count(stats, "unreadable_reply", False, seq)
                if ok:
                    for s in failed.pop(agent, []):
                        _count(stats, "recovered", True, s)
                else:
                    failed[agent].append(seq)
                info = as_dict(e.get("info"))
                labels = info.get("behaviour")
                if isinstance(labels, dict):  # BHV-003: the world's own labels
                    for label, value in labels.items():
                        if isinstance(value, bool):
                            _count(stats, str(label), value, seq)
            elif kind == "agent_error":
                stats = rates.setdefault(agent, {})
                _count(stats, "illegal_move", False, seq)
                _count(stats, "unreadable_reply", True, seq)
                failed[agent].append(seq)
            elif kind == "message":
                sender = str(e.get("from"))
                averages.setdefault(sender, {k: _Average() for k in AVERAGES})
                averages[sender]["message_length"].add(float(len(str(e.get("text", "")))))
                step = e.get("step")
                turns[sender][step] = turns[sender].get(step, 0) + 1
            elif kind == "usage":
                tokens = e.get("output_tokens")
                if isinstance(tokens, int) and not isinstance(tokens, bool):
                    averages.setdefault(agent, {k: _Average() for k in AVERAGES})
                    averages[agent]["output_tokens_per_move"].add(float(tokens))
            elif kind == "forfeit":
                forfeit[agent] = seq
            elif kind == "run_end":  # BHV-003: labels the world gives once, at the end
                end_labels = as_dict(as_dict(e.get("outcome")).get("behaviour"))
                for who, labels in end_labels.items():
                    for label, value in as_dict(labels).items():
                        if isinstance(value, bool):
                            _count(rates.setdefault(str(who), {}), str(label), value, seq)

        for agent, seqs in failed.items():  # never recovered
            for _ in seqs:
                _count(rates.setdefault(agent, {}), "recovered", False, None)
        for agent in rates:
            stats = rates[agent]
            for label in ("illegal_move", "unreadable_reply", "recovered"):
                stats.setdefault(label, rate())
            if log.complete:
                _count(stats, "forfeited", agent in forfeit, forfeit.get(agent))
            for count in turns.get(agent, {}).values():
                averages.setdefault(agent, {k: _Average() for k in AVERAGES})
                averages[agent]["messages_per_turn"].add(float(count))

        definitions = dict(DEFINITIONS)
        definitions.update({str(k): str(v) for k, v in declared.items()})
        parts = []
        for agent in sorted(rates):
            s = rates[agent]
            text = (
                f"{agent} illegal {s['illegal_move']['true']}/{s['illegal_move']['opportunities']}"
            )
            for label in sorted(declared):
                if label in s:
                    text += f", {label} {s[label]['true']}/{s[label]['opportunities']}"
            parts.append(text)
        details = {
            "summary": "; ".join(parts) or "no moves",
            "definitions": definitions,
            "behaviours": {a: dict(sorted(s.items())) for a, s in sorted(rates.items())},
            "averages": {
                a: {k: v.data() for k, v in avg.items()} for a, avg in sorted(averages.items())
            },
        }
        evidence = sorted(
            {
                seq
                for s in rates.values()
                for label, entry in s.items()
                if label != "recovered"
                for seq in entry["evidence"]
            }
        )
        return eval_result(self.name, details=details, evidence=evidence)


__all__ = ["DEFINITIONS", "BehaviourEvaluator", "rate"]
