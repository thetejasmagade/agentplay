# SPDX-License-Identifier: MIT
"""A custom checker (SPEC-010): did the seeker find the treasure within `within` moves?

It reads only the run log, like every evaluator.
"""

from typing import Any, Dict

from agentplaykit.core import Evaluator, LogRead


class TreasureChecker(Evaluator):
    name = "treasure"

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        within = int(self.config.get("within", 8))
        for event in log.events:
            if event["type"] == "step_result" and (event.get("info") or {}).get("found"):
                moves = event["step"] + 1
                return {
                    "name": self.name,
                    "passed": moves <= within,
                    "score": float(moves),
                    "details": {"moves": moves, "within": within},
                    "evidence": [event["seq"]],
                }
        return {
            "name": self.name,
            "passed": False,
            "score": None,
            "details": {"moves": None, "within": within, "note": "treasure not found"},
        }
