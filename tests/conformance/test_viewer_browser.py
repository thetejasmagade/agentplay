# SPDX-License-Identifier: MIT
"""SPEC-012 viewer checks in a real browser (Chromium via Playwright for Node).

Skipped when `node` or the `playwright` Node package is not available (CI has a job with both).
Covers VWR-008..014, VWR-016, VWR-018 and the live page of VWR-021.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import run_episode, run_evaluators
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.outcome import OutcomeChecker
from agentplaykit.viewer import write_run_page, write_summary_pages
from agentplaykit.viewer.live import LiveServer

from .helpers import Scripted
from .test_viewer import big_log

SCRIPT = Path(__file__).resolve().parents[1] / "browser" / "check_viewer.cjs"


def _browser_available() -> bool:
    if not shutil.which("node"):
        return False
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True)
    return probe.returncode == 0


if not _browser_available() and os.environ.get("AGENTPLAYKIT_REQUIRE_BROWSER"):
    raise RuntimeError("AGENTPLAYKIT_REQUIRE_BROWSER is set but node with playwright is missing")
pytestmark = pytest.mark.skipif(
    not _browser_available(), reason="needs node with the playwright package"
)


def browse(mode: str, url: str) -> Dict[str, Any]:
    r = subprocess.run(
        ["node", str(SCRIPT), mode, url], capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr
    result: Dict[str, Any] = json.loads(r.stdout)
    return result


def ttt_run(tmp_path: Path, seed: int = 7) -> Path:
    log = tmp_path / f"ttt-{seed}.jsonl"
    x = MinimaxTicTacToe({"say": ["Your move.", "Hmm."]})
    o = RandomAgent({"say": ["Good luck!"]})
    run_episode(TicTacToe(), {"x": x, "o": o}, seed=seed, log_path=log)
    run_evaluators(log, [OutcomeChecker({"agent": "x"})])
    return log


def test_VWR_008_009_010_011_012_run_page_replays_a_game(tmp_path: Path) -> None:
    """Covers VWR-008, VWR-009, VWR-010, VWR-011, VWR-012."""
    page = write_run_page(ttt_run(tmp_path))
    out = browse("ttt", page.as_uri())
    h, r = out["header"], out["replay"]
    assert out["errors"] == []
    # VWR-008 header
    assert "tic-tac-toe" in h["world"] and h["agents"] == 2 and "scripted" in h["agentsText"]
    assert "finished" in h["result"] and "x" in h["result"] and "outcome" in h["evals"]
    assert not h["bannerVisible"]
    # VWR-009 controls: Home, Next, End, ArrowLeft, slider, play
    assert r["first"]["label"].startswith("Turn 1 of") and r["second"]["label"].startswith(
        "Turn 2 of"
    )
    total = r["last"]["label"].split(" of ")[1]
    assert r["last"]["label"] == f"Turn {total} of {total}"
    assert r["back"] == f"Turn {int(total) - 1} of {total}" and r["slid"].startswith("Turn 1 of")
    assert r["played"] != r["slid"]
    # VWR-010, VWR-012 action and board with the chosen cell highlighted
    assert r["second"]["highlight"] == 1 and len(r["last"]["cells"]) == 9
    assert sorted(c for c in r["last"]["cells"] if c.strip()) and r["last"]["actions"] == 1
    # VWR-011 chat grows with the replay
    assert r["last"]["chat"] > r["first"]["chat"]


def test_VWR_012_013_simultaneous_rounds_without_a_view_hint(tmp_path: Path) -> None:
    """Covers VWR-012, VWR-013."""
    log = tmp_path / "rps.jsonl"
    run_episode(
        RPS({"rounds": 2}), {"a": Scripted("rock"), "b": Scripted("paper")}, seed=1, log_path=log
    )
    out = browse("rps", write_run_page(log).as_uri())
    assert out["board"] == 0 and "round" in out["observation"]  # JSON fallback
    assert out["actions"] == 2 and "rock" in out["actionsText"] and "paper" in out["actionsText"]


def test_VWR_014_summary_page_in_the_browser(tmp_path: Path) -> None:
    from agentplaykit.evals.summary import run_many
    from agentplaykit.registry import Registry
    from agentplaykit.scenario import load_scenario

    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: sum\nseed: 3\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax}\n  - {id: o, use: scripted/random}\n"
        "evaluators:\n  - {use: outcome, config: {agent: x}}\n",
        encoding="utf-8",
    )
    reg = Registry(entry_points=lambda g: [])
    run_many(load_scenario(s, registry=reg), 3, out_dir=tmp_path / "many", registry=reg)
    page = write_summary_pages(tmp_path / "many" / "sum-summary.json")
    out = browse("summary", page.as_uri())
    assert out["links"] == ["sum-3.html", "sum-4.html", "sum-5.html"]
    assert "pass rate" in out["body"].lower() and "finished" in out["body"]
    assert "tic-tac-toe" in out["opened"]


def test_VWR_005_incomplete_run_shows_a_notice(tmp_path: Path) -> None:
    log = ttt_run(tmp_path)
    lines = log.read_text(encoding="utf-8").splitlines()
    future = json.dumps({"seq": 99, "ts": "x", "type": "from_the_future", "detail": "kept"})
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join(lines[:9] + [future]) + "\n", encoding="utf-8")
    out = browse("incomplete", write_run_page(cut).as_uri())
    assert out["header"]["bannerVisible"] and "incomplete" in out["header"]["banner"].lower()
    assert "from_the_future" in out["unknown"]


def test_VWR_016_phone_width_and_color_schemes(tmp_path: Path) -> None:
    out = browse("layout", write_run_page(ttt_run(tmp_path)).as_uri())
    scroll, client = out["width"]
    assert scroll <= client == 360
    assert out["light"] != out["dark"]


def test_VWR_018_ten_thousand_events_in_the_browser(tmp_path: Path) -> None:
    out = browse("big", write_run_page(big_log(tmp_path)).as_uri())
    assert out["opened"] < 5000 and out["stepped"] < 3000 and out["label"].startswith("Turn 1 of")


def test_VWR_021_live_page_follows_and_can_pause(tmp_path: Path) -> None:
    full = ttt_run(tmp_path)
    growing = tmp_path / "growing.jsonl"
    lines = full.read_text(encoding="utf-8").splitlines(keepends=True)
    server = LiveServer([growing], grace=10)
    url = server.start()

    def write() -> None:
        time.sleep(1.0)  # let the page connect first
        with growing.open("w", encoding="utf-8") as f:
            for line in lines:
                f.write(line)
                f.flush()
                time.sleep(0.12)

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        out = browse("live", url)
    finally:
        writer.join()
        server.stop()
    assert out["errors"] == []
    assert any("waiting for" in s for s in out["seen"])
    assert "finished" in out["finalResult"]
    assert out["pausedLabel"].startswith("Turn 1 of")


def test_RPT_018_report_page_in_the_browser(tmp_path: Path) -> None:
    """Covers RPT-018: the report page renders, stays text-only, fits a phone and follows the
    color scheme, and links to replays."""
    from agentplaykit.evals.report import write_report

    payload = '<img src=x onerror="alert(1)">'
    for seed in range(4):
        log = tmp_path / f"g{seed}.jsonl"
        x = MinimaxTicTacToe()
        o = RandomAgent()
        run_episode(
            TicTacToe(),
            {"x": x, "o": o},
            seed=seed,
            log_path=log,
            agent_labels={"x": {"use": "scripted/minimax", "name": payload}, "o": {"use": "r"}},
        )
    folder = write_report([tmp_path], tmp_path / "out")
    out = browse("report", (folder / "report.html").as_uri())
    assert out["errors"] == []
    assert out["rows"][0].split("\t")[1] == payload  # shown as text, first in the leaderboard
    assert "tic-tac-toe" in out["body"] and "Head to head" in out["body"]
    scroll, client = out["width"]
    assert scroll <= client == 360
    assert out["light"] != out["dark"] and out["bars"] == 2
    assert out["links"] == [f"g{s}.html" for s in range(4)]
    assert out["opened"].startswith("tic-tac-toe")
