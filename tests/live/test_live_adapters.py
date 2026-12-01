# SPDX-License-Identifier: MIT
"""Opt-in tests against real endpoints (ADP-016). They spend real money or need a local server.

    AGENTPLAYKIT_LIVE=1 \\
    AGENTPLAYKIT_LIVE_BASE_URL=http://localhost:11434/v1 AGENTPLAYKIT_LIVE_MODEL=llama3 \\
    pytest tests/live

Anthropic: also set ANTHROPIC_API_KEY and AGENTPLAYKIT_LIVE_ANTHROPIC_MODEL.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import Limits, run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe

pytestmark = pytest.mark.skipif(
    not os.environ.get("AGENTPLAYKIT_LIVE"), reason="set AGENTPLAYKIT_LIVE=1"
)
LIMITS = Limits(max_steps=30, max_cost_usd=0.10, max_tokens=60_000)


@pytest.mark.skipif(
    not os.environ.get("AGENTPLAYKIT_LIVE_BASE_URL"), reason="no OpenAI-compatible endpoint set"
)
def test_live_openai_compat(tmp_path: Path) -> None:
    from agentplaykit.agents.openai_compat import OpenAICompatAgent

    agent = OpenAICompatAgent(
        {
            "base_url": os.environ["AGENTPLAYKIT_LIVE_BASE_URL"],
            "model": os.environ["AGENTPLAYKIT_LIVE_MODEL"],
            "api_key_env": os.environ.get("AGENTPLAYKIT_LIVE_API_KEY_ENV"),
        }
    )
    r = run_episode(
        TicTacToe(),
        {"x": agent, "o": RandomAgent()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=LIMITS,
    )
    assert r.reason in ("finished", "forfeit", "budget_exceeded"), r.error


@pytest.mark.skipif(
    not os.environ.get("AGENTPLAYKIT_LIVE_ANTHROPIC_MODEL"), reason="no Anthropic model set"
)
def test_live_anthropic(tmp_path: Path) -> None:
    from agentplaykit.agents.anthropic_agent import AnthropicAgent

    agent = AnthropicAgent(
        {
            "model": os.environ["AGENTPLAYKIT_LIVE_ANTHROPIC_MODEL"],
            "api_key_env": "ANTHROPIC_API_KEY",
        }
    )
    r = run_episode(
        TicTacToe(),
        {"x": agent, "o": RandomAgent()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        limits=LIMITS,
    )
    assert r.reason in ("finished", "forfeit", "budget_exceeded"), r.error
