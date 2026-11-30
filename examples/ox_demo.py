# SPDX-License-Identifier: MIT
"""Run one OX game between two free scripted agents and print the result.

python examples/ox_demo.py [seed]
"""

import sys

from agentplaykit.agents.scripted import MinimaxOX, RandomAgent
from agentplaykit.core import run_episode, validate_log
from agentplaykit.envs.ox import OX

seed = int(sys.argv[1]) if len(sys.argv) > 1 else 7
result = run_episode(
    OX(), {"x": MinimaxOX(), "o": RandomAgent()}, seed=seed, log_path=f"runs/ox-{seed}.jsonl"
)
print(f"{result.reason}: {result.outcome} in {result.steps} steps -> {result.log_path}")
print("log valid" if not validate_log(result.log_path) else validate_log(result.log_path))
