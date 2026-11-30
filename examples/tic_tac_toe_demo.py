# SPDX-License-Identifier: MIT
"""Run one tic-tac-toe game between two free scripted agents and print the result.

python examples/tic_tac_toe_demo.py [seed]
"""

import sys

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import run_episode, validate_log
from agentplaykit.envs.tic_tac_toe import TicTacToe

seed = int(sys.argv[1]) if len(sys.argv) > 1 else 7
result = run_episode(
    TicTacToe(),
    {"x": MinimaxTicTacToe(), "o": RandomAgent()},
    seed=seed,
    log_path=f"runs/tic-tac-toe-{seed}.jsonl",
)
print(f"{result.reason}: {result.outcome} in {result.steps} steps -> {result.log_path}")
print("log valid" if not validate_log(result.log_path) else validate_log(result.log_path))
