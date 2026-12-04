# SPDX-License-Identifier: MIT
"""SPEC-018 Starters and the sloppy model (SCF-001..011), with CLI-017."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from agentplaykit.cli.main import main
from agentplaykit.core import AgentError
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.scaffold import ScaffoldError, in_this_repository, new
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario
from agentplaykit.testkit import MISTAKES, SloppyModel, SloppyResult, run_with_sloppy_models
from agentplaykit.worlds import TextMoves, TurnBased

ROOT = Path(__file__).resolve().parents[2]
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {},
    "actions": [1, 2, 3],
    "rules": "",
    "inbox": [],
    "notes": [],
    "limits": {},
    "last_error": None,
}


def run_pytest(folder: Path) -> subprocess.CompletedProcess:  # type: ignore[type-arg]
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


# ---------------- agentplaykit new (SCF-001..006, CLI-017) ----------------


@pytest.mark.parametrize(
    "kind,code_file,tests",
    [
        ("world", "auction_world.py", 3),
        ("agent", "auction_agent.py", 2),
        ("wrapper", "auction_wrapper.py", 1),
    ],
)
def test_SCF_001_002_003_004_each_starter_works(
    kind: str, code_file: str, tests: int, tmp_path: Path
) -> None:
    """Covers SCF-001, SCF-002, SCF-003, SCF-004."""
    folder = tmp_path / "auction"
    files = new(kind, "auction", folder)
    assert sorted(f.name for f in files) == sorted([code_file, "scenario.yaml", "test_auction.py"])
    code = (folder / code_file).read_text(encoding="utf-8")
    assert "Change" in code and not code.startswith("# SPDX")  # comments; no SPDX outside the repo
    assert check_scenario(folder / "scenario.yaml") == []
    import os

    old = os.getcwd()
    os.chdir(folder)
    try:
        result = run_scenario(load_scenario(folder / "scenario.yaml"))
    finally:
        os.chdir(old)
    assert result.reason == "finished"
    done = run_pytest(folder)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"{tests} passed" in done.stdout


def test_SCF_004_spdx_only_inside_this_repository(tmp_path: Path) -> None:
    assert in_this_repository(ROOT / "examples" / "something-new")
    assert not in_this_repository(tmp_path)


def test_SCF_005_refuses_overwrites_and_bad_names(tmp_path: Path) -> None:
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ScaffoldError, match="already exists and is not empty"):
        new("world", "taken", tmp_path / "taken")
    assert (tmp_path / "taken" / "keep.txt").read_text(encoding="utf-8") == "mine"
    (tmp_path / "empty").mkdir()
    assert new("world", "empty", tmp_path / "empty")  # an empty folder is fine
    for bad in ["Auction", "1st", "my world", "x.y", "", "-a"]:
        with pytest.raises(ScaffoldError, match="lowercase letters"):
            new("world", bad, tmp_path / "x")
    with pytest.raises(ScaffoldError, match="unknown starter"):
        new("game", "auction", tmp_path / "y")


def test_SCF_006_CLI_017_prints_files_and_next_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Covers SCF-006, CLI-017."""
    folder = tmp_path / "duel"
    assert main(["new", "world", "duel", "--dir", str(folder)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[:3] == [
        f"wrote {folder / n}" for n in ["duel_world.py", "scenario.yaml", "test_duel.py"]
    ]
    assert out[3:] == ["next:", f"  cd {folder}", "  agentplaykit play scenario.yaml", "  pytest"]
    assert main(["new", "world", "duel", "--dir", str(folder)]) == 2
    assert "already exists" in capsys.readouterr().err


# ---------------- the sloppy model (SCF-007..011) ----------------


def model(mistakes: List[str], rate: float = 1.0, recover_after: int = 99) -> SloppyModel:
    m = SloppyModel({"mistakes": mistakes, "rate": rate, "recover_after": recover_after})
    m.reset(3, "x")
    return m


def test_SCF_007_uses_the_shared_model_parser() -> None:
    reply = model(["fenced"]).act(dict(REQUEST))  # text around fenced JSON still parses
    assert reply["action"] in (1, 2, 3) and reply["meta"]["model"] == "sloppy"
    # since v0.15 the parser reads prose and other keys, as it would a real model's (REL-006)
    assert model(["prose"]).act(dict(REQUEST))["meta"]["read"] == "prose"
    assert model(["wrong_key"]).act(dict(REQUEST))["meta"]["read"] == "other_key"
    with pytest.raises(AgentError, match="names both"):
        model(["ambiguous"]).act(dict(REQUEST))
    with pytest.raises(AgentError, match="could not find a JSON reply"):
        SloppyModel({"mistakes": ["prose"], "rate": 1.0, "strict_replies": True}).act(dict(REQUEST))


def test_SCF_008_each_mistake() -> None:
    m = model(list(MISTAKES))
    text_schema = {"type": "string", "maxLength": 50}
    assert json.loads(m.text("word_only", "hello", text_schema))["action"] in (
        "argument",
        "move",
        "answer",
    )
    assert json.loads(m.text("word_only", "hello", text_schema))["say"][0]["text"] == "hello"
    assert len(json.loads(m.text("too_long", "hello", text_schema))["action"]) > 100
    assert "{" not in m.text("prose", 2, [1, 2])
    assert json.loads(m.text("wrong_key", 2, [1, 2])) == {"move": 2}
    assert "```json" in m.text("fenced", 2, [1, 2])
    assert json.loads(m.text("wrong_type", 2, [1, 2])) == {"action": "2"}
    assert json.loads(m.text("wrong_type", "hi", text_schema)) == {"action": 42}
    assert json.loads(m.text("empty", 2, [1, 2])) == {"action": ""}
    m.previous = 1
    assert json.loads(m.text("repeat", 2, [1, 2])) == {"action": 1}
    assert json.loads(m.text(None, 2, [1, 2])) == {"action": 2}
    with pytest.raises(ValueError, match="unknown mistakes"):
        SloppyModel({"mistakes": ["typo"]})


def test_SCF_009_deterministic_rate_and_recovery() -> None:
    def pattern(seed: int) -> List[Optional[str]]:
        m = SloppyModel({"mistakes": ["empty"], "rate": 1.0, "recover_after": 2})
        m.reset(seed, "x")
        seen = []
        for _ in range(6):
            m.act(dict(REQUEST))
            seen.append(m.last_mistake)
        return seen

    assert pattern(1) == ["empty", "empty", None, "empty", "empty", None]
    assert pattern(1) == pattern(1)
    clean = SloppyModel({"rate": 0.0})
    clean.reset(1, "x")
    assert all(clean.act(dict(REQUEST)) and clean.last_mistake is None for _ in range(10))
    assert SloppyModel().rate == 0.5 and SloppyModel().recover_after == 2


class Unhelpful(TurnBased, TextMoves):
    """A world whose too-long error does not say what a valid move is."""

    name, version, rounds, max_chars = "unhelpful", "1", 2, 30

    def check_move(self, agent: str, action: Any) -> Optional[str]:
        if isinstance(action, str) and len(action) > 30:
            return "too long"
        return super().check_move(agent, action)

    def observe(self, agent: str) -> Dict[str, Any]:
        return {}


def test_SCF_010_cli_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = tmp_path / "unhelpful_world.py"
    world.write_text(
        "from typing import Any, Dict, Optional\n"
        "from agentplaykit.worlds import TextMoves, TurnBased\n\n\n"
        "class Unhelpful(TurnBased, TextMoves):\n"
        '    name, version, rounds, max_chars = "unhelpful", "1", 2, 30\n\n'
        "    def check_move(self, agent: str, action: Any) -> Optional[str]:\n"
        "        if isinstance(action, str) and len(action) > 30:\n"
        '            return "too long"\n'
        "        return super().check_move(agent, action)\n\n"
        "    def observe(self, agent: str) -> Dict[str, Any]:\n"
        "        return {}\n",
        encoding="utf-8",
    )
    assert main(["test", str(world), "--sloppy", "--seeds", "2"]) == 0
    out = capsys.readouterr().out
    assert "sloppy models vs Unhelpful from unhelpful_world.py (2 seeds per mistake)" in out
    for mistake in MISTAKES:
        assert f"\n{mistake:<11} 2 finished" in out
    assert 'error: "too long"  <- does not say what a valid move looks like' in out
    debate = ROOT / "examples" / "debate" / "debate_world.py"
    assert main(["test", str(debate), "--sloppy", "--seeds", "2"]) == 0
    assert "does not say" not in capsys.readouterr().out


def test_SCF_011_results_as_plain_data() -> None:
    results = run_with_sloppy_models(Unhelpful, mistakes=["too_long", "empty"], seeds=2)
    assert [r.mistake for r in results] == ["too_long", "empty"]
    assert all(isinstance(r, SloppyResult) and r.games == 2 and r.failed == 0 for r in results)
    assert results[0].unhelpful == ["too long"] and results[1].unhelpful == []
    assert all(r.finished + r.forfeits == 2 for r in results)
    tic = run_with_sloppy_models(TicTacToe, seeds=2)
    assert all(r.failed == 0 and r.unhelpful == [] for r in tic)
