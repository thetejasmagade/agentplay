# SPDX-License-Identifier: MIT
"""An analyst for the guess world (SPEC-022): it judges every guess after the run.

The `strategy` evaluator gives it each logged observation. It values every legal guess as minus
the guesses still needed in the worst case, this one included, so the best guess splits the
numbers that are still possible in half.
"""

from typing import Any, Dict, List

from agentplaykit.core import Analyst


class GuessAnalyst(Analyst):
    def legal(self, observation: Dict[str, Any]) -> List[Any]:
        return list(range(1, int(observation["high"]) + 1))

    def values(self, observation: Dict[str, Any], legal_actions: List[Any]) -> Dict[Any, float]:
        low, high = 1, int(observation["high"])
        for guess, hint in observation["history"]:  # what the hints have ruled out
            if hint == "higher":
                low = max(low, guess + 1)
            elif hint == "lower":
                high = min(high, guess - 1)

        def needed(n: int) -> int:  # worst-case guesses for n numbers, always splitting in half
            return n.bit_length()

        out: Dict[Any, float] = {}
        for g in legal_actions:
            if low <= g <= high:  # the hint leaves g - low or high - g numbers
                out[g] = -float(1 + max(needed(g - low), needed(high - g)))
            else:  # a number already ruled out: a wasted guess
                out[g] = -float(1 + needed(high - low + 1))
        return out
