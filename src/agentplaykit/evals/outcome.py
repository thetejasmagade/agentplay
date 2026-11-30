# SPDX-License-Identifier: MIT
"""The built-in `outcome` checker (EVL-009): pass/fail and score from the run's end.

Config:
    agent    the agent to judge (optional)
    expect   "win" (default with an agent), "draw", "lose", or "finished" (default without one:
             passes when the episode ended normally)
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from agentplaykit.core import Evaluator, LogRead, eval_result

EXPECT = ("win", "draw", "lose", "finished")


class OutcomeChecker(Evaluator):
    """Pass/fail and score from the run outcome."""

    name = "outcome"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        self.agent = self.config.get("agent")
        self.expect = self.config.get("expect", "win" if self.agent else "finished")
        if self.expect not in EXPECT:
            raise ValueError(f"unknown expect {self.expect!r}; use one of {', '.join(EXPECT)}")
        if self.expect in ("win", "lose") and not self.agent:
            raise ValueError(f'expect "{self.expect}" needs "agent"')

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        end = log.events[-1] if log.complete and log.events else None
        if end is None:
            return eval_result(self.name, details={"note": "incomplete log: no run_end event"})
        reason = end.get("reason")
        outcome = end.get("outcome")
        winners = list((outcome or {}).get("winners", []))
        scores = dict((outcome or {}).get("scores", {}))
        details = {"reason": reason, "winners": winners, "scores": scores}
        if self.expect == "finished":
            passed = reason == "finished"
        elif outcome is None:
            passed = False
        elif self.expect == "win":
            passed = self.agent in winners
        elif self.expect == "draw":
            passed = not winners
        else:
            passed = bool(winners) and self.agent not in winners
        score = scores.get(self.agent) if self.agent else None
        return eval_result(
            self.name,
            passed,
            float(score) if isinstance(score, (int, float)) else None,
            details,
            evidence=[int(end["seq"])],
        )
