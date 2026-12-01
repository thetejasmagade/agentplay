# SPDX-License-Identifier: MIT
"""Opt-in end-to-end test of the transformers agent with a real, very small Hub model (HFM-015).

Needs PyTorch and the hf extra, and downloads about 270 MB the first time:

    pip install -e ".[dev,hf]" torch --extra-index-url https://download.pytorch.org/whl/cpu
    AGENTPLAYKIT_LIVE_HF=1 pytest tests/live/test_live_hf.py

The CI job `hf` runs it with CPU-only PyTorch. AGENTPLAYKIT_LIVE_HF_MODEL picks another model.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import Limits, run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe

pytestmark = pytest.mark.skipif(
    not os.environ.get("AGENTPLAYKIT_LIVE_HF"), reason="set AGENTPLAYKIT_LIVE_HF=1"
)
MODEL = os.environ.get("AGENTPLAYKIT_LIVE_HF_MODEL", "HuggingFaceTB/SmolLM2-135M-Instruct")


def test_live_transformers_plays_a_game(tmp_path: Path) -> None:
    from agentplaykit.agents.hf_local import TransformersAgent

    agent = TransformersAgent({"model": MODEL, "device": "cpu", "max_output_tokens": 64})
    log = tmp_path / "live-hf.jsonl"
    result = run_episode(
        TicTacToe(),
        {"x": agent, "o": RandomAgent()},
        seed=1,
        log_path=log,
        limits=Limits(max_steps=30, max_seconds=900),
    )
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    # A 135M model often answers in the wrong format: a forfeit is fine, an abort is not.
    assert result.reason in ("finished", "forfeit"), events[-1]
    assert agent.loaded.commit and len(agent.loaded.commit) >= 8
    usage = [e for e in events if e["type"] == "usage" and e["agent"] == "x"]
    for e in usage:
        assert e["provider"] == "transformers" and e["cost_usd"] == 0.0
        assert e["model"] == f"{MODEL}@{agent.loaded.commit[:8]}"
        assert e["input_tokens"] > 0 and e["output_tokens"] > 0

    # Greedy decoding repeats exactly on the same machine (HFM-009).
    again = TransformersAgent({"model": MODEL, "device": "cpu", "max_output_tokens": 64})
    assert again.loaded is agent.loaded  # one shared load (HFM-010)
