# SPDX-License-Identifier: MIT
"""SPEC-012 Viewer conformance (VWR-001..026), plus ENV-019, LOG-022 and CLI-013.

Browser behavior (VWR-008..014, VWR-016, VWR-018, VWR-021) is checked in a real browser by
tests/conformance/test_viewer_browser.py.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import http.client
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.cli.main import main
from agentplaykit.core import read_log, run_episode, run_evaluators
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.outcome import OutcomeChecker
from agentplaykit.viewer import (
    ViewerError,
    build_run_page,
    build_summary_page,
    write_run_page,
    write_summary_pages,
)
from agentplaykit.viewer.live import LiveServer

from .helpers import Scripted

SRC = Path(__file__).resolve().parents[2] / "src" / "agentplaykit"
PAYLOAD = '</script><script>alert(1)</script><img src=x onerror="alert(2)">&amp; '


# ---------------- helpers ----------------


def ttt_log(tmp_path: Path, seed: int = 7, name: str = "ttt.jsonl", **reply: Any) -> Path:
    path = tmp_path / name
    x = MinimaxTicTacToe({"say": ["Your move."]})
    run_episode(TicTacToe(), {"x": x, "o": RandomAgent()}, seed=seed, log_path=path)
    return path


def embedded(html: str, element_id: str) -> Any:
    match = re.search(
        rf'<script type="application/json" id="{element_id}">(.*?)</script>', html, re.S
    )
    assert match, f"no embedded {element_id}"
    return json.loads(match.group(1))


def csp(html: str) -> Dict[str, str]:
    match = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html)
    assert match, "no CSP meta tag"
    out = {}
    for part in match.group(1).split(";"):
        bits = part.strip().split()
        if bits:
            out[bits[0]] = " ".join(bits[1:])
    return out


def sha256_b64(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode()


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


# ---------------- world view hint and log (ENV-019, LOG-022) ----------------


def test_ENV_019_tic_tac_toe_declares_a_grid_view() -> None:
    view = TicTacToe().describe()["view"]
    assert view == {"type": "grid", "key": "board", "rows": 3, "cols": 3}
    assert "view" not in RPS().describe()


def test_LOG_022_run_start_carries_the_view(tmp_path: Path) -> None:
    start = read_log(ttt_log(tmp_path)).events[0]
    assert start["world"]["view"] == {"type": "grid", "key": "board", "rows": 3, "cols": 3}
    log = tmp_path / "rps.jsonl"
    run_episode(
        RPS({"rounds": 1}), {"a": Scripted("rock"), "b": Scripted("paper")}, seed=1, log_path=log
    )
    assert "view" not in read_log(log).events[0]["world"]


# ---------------- command (VWR-001..003, CLI-013) ----------------


def test_VWR_001_CLI_013_view_writes_the_page_next_to_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = ttt_log(tmp_path)
    code, out, _ = cli(capsys, "view", str(log), "--no-open")
    page = tmp_path / "ttt.html"
    assert code == 0 and page.exists() and str(page) in out
    other = tmp_path / "pages" / "game.html"
    assert cli(capsys, "view", str(log), "--no-open", "--out", str(other))[0] == 0
    assert other.exists()


def test_VWR_002_summary_page_links_each_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("s.yaml").write_text(
        "agentplay: 1\nname: sum\nseed: 3\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax}\n  - {id: o, use: scripted/random}\n"
        "evaluators:\n  - {use: outcome, config: {agent: x}}\n",
        encoding="utf-8",
    )
    assert cli(capsys, "play", "s.yaml", "--runs", "3", "--out", "many")[0] == 0
    code, out, _ = cli(capsys, "view", "many/sum-summary.json", "--no-open")
    assert code == 0 and "many/sum-summary.html" in out.replace("\\", "/")
    html = Path("many/sum-summary.html").read_text(encoding="utf-8")
    data = embedded(html, "agentplay-summary")
    assert [row["page"] for row in data["rows"]] == ["sum-3.html", "sum-4.html", "sum-5.html"]
    assert all((Path("many") / row["page"]).exists() for row in data["rows"])


def test_VWR_003_bad_inputs_get_one_line_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    not_json = tmp_path / "notes.jsonl"
    not_json.write_text("hello\n", encoding="utf-8")
    code, _, err = cli(capsys, "view", str(not_json), "--no-open")
    assert code == 2 and err == (
        f"error: not a run log: line 1 is not JSON ({not_json}) -> "
        "give the .jsonl log that `agentplaykit play` wrote, or a -summary.json file [config.invalid]\n"
    )
    other = tmp_path / "data.json"
    other.write_text('{"a": 1}', encoding="utf-8")
    code, _, err = cli(capsys, "view", str(other), "--no-open")
    assert code == 2 and "not a run log or summary" in err and "Traceback" not in err
    code, _, err = cli(capsys, "view", str(tmp_path / "missing.jsonl"), "--no-open")
    assert code == 2 and err.startswith("error: file not found")


# ---------------- source of truth (VWR-004, VWR-005) ----------------


def test_VWR_004_page_holds_exactly_the_log_and_its_evaluations(tmp_path: Path) -> None:
    log = ttt_log(tmp_path)
    run_evaluators(log, [OutcomeChecker({"agent": "x"})])
    html = build_run_page(log)
    assert embedded(html, "agentplay-log") == read_log(log).events
    assert embedded(html, "agentplay-evals")[0]["name"] == "outcome"
    viewer_dir = SRC / "viewer"
    for path in viewer_dir.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(
                    (
                        "agentplaykit.envs",
                        "agentplaykit.agents",
                        "agentplaykit.scenario",
                        "agentplaykit.registry",
                    )
                ), f"{path} imports {node.module}"


def test_VWR_005_incomplete_and_unknown_events_are_kept(tmp_path: Path) -> None:
    log = ttt_log(tmp_path)
    lines = log.read_text(encoding="utf-8").splitlines()
    cut = tmp_path / "cut.jsonl"
    future = json.dumps(
        {"seq": 99, "ts": "2026-12-01T00:00:00Z", "type": "from_the_future", "x": 1}
    )
    cut.write_text("\n".join(lines[:9] + [future]) + "\n", encoding="utf-8")
    html = build_run_page(cut)
    events = embedded(html, "agentplay-log")
    assert events[-1]["type"] == "from_the_future" and events[-1]["type"] != "run_end"


# ---------------- safety (VWR-006, VWR-007) ----------------


def test_VWR_006_log_text_cannot_become_html_or_script(tmp_path: Path) -> None:
    log = tmp_path / "evil.jsonl"
    from .helpers import Duel

    a = Scripted("inc", reasoning=PAYLOAD, say=[{"to": "b", "text": PAYLOAD}])
    run_episode(Duel({"goal": 2}), {"a": a, "b": Scripted()}, seed=1, log_path=log)
    html = build_run_page(log)
    assert "</script><script>" not in html and "<img src=x" not in html
    events = embedded(html, "agentplay-log")
    assert any(e.get("reasoning") == PAYLOAD for e in events)
    assert any(e.get("text") == PAYLOAD for e in events)
    js = (SRC / "viewer" / "assets" / "viewer.js").read_text(encoding="utf-8")
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
    ):
        assert sink not in js, f"viewer.js must not use {sink}"


def test_VWR_007_offline_and_locked_down(tmp_path: Path) -> None:
    html = build_run_page(ttt_log(tmp_path))
    policy = csp(html)
    assert policy["default-src"] == "'none'" and policy["connect-src"] == "'none'"
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    styles = re.findall(r"<style>(.*?)</style>", html, re.S)
    assert len(scripts) == 1 and len(styles) == 1
    assert policy["script-src"] == f"'sha256-{sha256_b64(scripts[0])}'"
    assert policy["style-src"] == f"'sha256-{sha256_b64(styles[0])}'"
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", html)


# ---------------- quality (VWR-015, VWR-017, VWR-018) ----------------


def test_VWR_015_pages_are_deterministic_and_hold_no_local_paths(tmp_path: Path) -> None:
    log = ttt_log(tmp_path)
    assert build_run_page(log) == build_run_page(log)
    page = write_run_page(log)
    first = page.read_bytes()
    write_run_page(log)
    assert page.read_bytes() == first
    assert str(tmp_path) not in first.decode("utf-8")


def test_VWR_017_viewer_uses_only_the_standard_library_and_packaged_assets() -> None:
    import pkgutil

    for name in ("viewer.html", "viewer.js", "viewer.css"):
        assert pkgutil.get_data("agentplaykit.viewer", f"assets/{name}"), name
    if not hasattr(sys, "stdlib_module_names"):
        pytest.skip("needs Python 3.10+")
    allowed = set(sys.stdlib_module_names) | {"agentplaykit"}
    for path in (SRC / "viewer").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else (
                    [node.module]
                    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
                    else []
                )
            )
            for name in names:
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"


def big_log(tmp_path: Path, events: int = 10_000) -> Path:
    """A synthetic, schema-shaped log of about `events` events."""
    log = ttt_log(tmp_path)
    head = read_log(log).events[0]
    out: List[Dict[str, Any]] = [head]
    step = 0
    while len(out) < events - 1:
        for e in (
            {"type": "turn_start", "step": step, "to_act": ["x"]},
            {
                "type": "observation",
                "agent": "x",
                "step": step,
                "data": {"board": [None] * 9, "you": "x", "turn": "x"},
            },
            {
                "type": "action",
                "agent": "x",
                "step": step,
                "action": step % 9,
                "reasoning": f"move {step}",
            },
            {
                "type": "step_result",
                "agent": "x",
                "step": step,
                "ok": False,
                "error": "taken",
                "done": False,
                "rewards": {},
                "info": {},
            },
        ):
            out.append({"seq": len(out), "ts": head["ts"], **e})
        step += 1
    out.append(
        {
            "seq": len(out),
            "ts": head["ts"],
            "type": "run_end",
            "reason": "step_limit",
            "outcome": None,
            "steps": step,
            "total_cost_usd": 0,
            "duration_s": 1.0,
        }
    )
    path = tmp_path / "big.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in out), encoding="utf-8")
    return path


def test_VWR_018_large_logs_build_quickly(tmp_path: Path) -> None:
    log = big_log(tmp_path)
    start = time.perf_counter()
    html = build_run_page(log)
    assert time.perf_counter() - start < 2.0
    assert len(embedded(html, "agentplay-log")) >= 10_000


# ---------------- live mode (VWR-019..026) ----------------


class SSE:
    """A tiny server-sent-events client for tests."""

    def __init__(self, url: str, timeout: float = 15) -> None:
        m = re.match(r"http://(127\.0\.0\.1):(\d+)(/.*)", url)
        assert m, url
        self.conn = http.client.HTTPConnection(m.group(1), int(m.group(2)), timeout=timeout)
        self.conn.request("GET", m.group(3) + "events")
        self.resp = self.conn.getresponse()
        assert self.resp.status == 200
        assert self.resp.getheader("Content-Type", "").startswith("text/event-stream")

    def events(self) -> List[Tuple[str, Any]]:
        """Read until the stream ends; return (event name, data) pairs."""
        out: List[Tuple[str, Any]] = []
        name, data = "message", []
        for raw in self.resp:
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
            elif line == "" and data:
                out.append((name, json.loads("\n".join(data))))
                if name == "end":
                    break
                name, data = "message", []
        self.conn.close()
        return out


def write_slowly(src: Path, dst: Path, delay: float = 0.02) -> threading.Thread:
    lines = src.read_text(encoding="utf-8").splitlines(keepends=True)

    def run() -> None:
        with dst.open("w", encoding="utf-8") as f:
            for line in lines:
                f.write(line)
                f.flush()
                time.sleep(delay)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_VWR_019_020_view_live_follows_a_growing_log(tmp_path: Path) -> None:
    """Covers VWR-019, VWR-020."""
    full = ttt_log(tmp_path)
    growing = tmp_path / "growing.jsonl"
    server = LiveServer([growing], grace=5)
    url = server.start()
    try:
        writer = write_slowly(full, growing)
        received = SSE(url).events()
        writer.join()
    finally:
        server.stop()
    log_events = [d for n, d in received if n == "message"]
    assert log_events == read_log(full).events
    assert received[0][0] == "run" and received[-1][0] == "end"


def test_VWR_021_022_play_live_streams_then_writes_the_page(tmp_path: Path) -> None:
    """Covers VWR-021, VWR-022."""
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: live\nseed: 7\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax}\n  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "agentplaykit", "play", str(scenario), "--live", "--no-open"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    first = proc.stdout.readline()
    match = re.search(r"(http://127\.0\.0\.1:\d+/[A-Za-z0-9_-]+/)", first)
    assert match, first
    received = SSE(match.group(1)).events()
    out, err = proc.communicate(timeout=20)
    assert proc.returncode == 0, err
    assert [d["type"] for n, d in received if n == "message"][-1] == "run_end"
    page = tmp_path / "runs" / "live-7.html"
    assert page.exists() and str(Path("runs") / "live-7.html") in out


def test_VWR_023_live_runs_follow_each_run_then_the_summary(tmp_path: Path) -> None:
    logs = [ttt_log(tmp_path, seed=s, name=f"r-{s}.jsonl") for s in (1, 2)]
    summary = tmp_path / "r-summary.json"
    summary.write_text(json.dumps({"scenario": "r", "runs": 2, "rows": []}), encoding="utf-8")
    server = LiveServer(logs, summary=summary, grace=5)
    url = server.start()
    try:
        received = SSE(url).events()
    finally:
        server.stop()
    runs = [d["index"] for n, d in received if n == "run"]
    assert runs == [0, 1]
    assert [n for n, _ in received][-2:] == ["summary", "end"]


def request(
    url: str, method: str = "GET", host: Optional[str] = None, path: Optional[str] = None
) -> http.client.HTTPResponse:
    m = re.match(r"http://(127\.0\.0\.1):(\d+)(/.*)", url)
    assert m
    conn = http.client.HTTPConnection(m.group(1), int(m.group(2)), timeout=5)
    headers = {"Host": host} if host else {}
    conn.request(method, path if path is not None else m.group(3), headers=headers)
    return conn.getresponse()


def test_VWR_024_the_live_server_is_locked_down(tmp_path: Path) -> None:
    server = LiveServer([ttt_log(tmp_path)], grace=5)
    url = server.start()
    try:
        assert server.address[0] == "127.0.0.1"
        token = url.rstrip("/").rsplit("/", 1)[1]
        assert len(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) >= 16
        ok = request(url)
        assert ok.status == 200 and not [
            h for h, _ in ok.getheaders() if h.lower().startswith("access-control")
        ]
        assert request(url, path="/").status == 404
        assert request(url, path="/wrong-token/").status == 404
        assert request(url, host="evil.example.com").status == 403
        assert request(url, host="127.0.0.1.evil.example.com:1").status == 403
        assert request(url, method="POST").status == 405
        assert (
            request(url, path=url.split(str(server.address[1]))[1] + "../../etc/passwd").status
            == 404
        )
    finally:
        server.stop()


def test_VWR_025_the_live_server_stops_by_itself(tmp_path: Path) -> None:
    log = ttt_log(tmp_path)
    watched = LiveServer([log], grace=5)
    url = watched.start()
    SSE(url).events()
    assert watched.wait_until_done(timeout=5)
    watched.stop()
    unwatched = LiveServer([log], grace=0.5)
    unwatched.start()
    start = time.perf_counter()
    assert unwatched.wait_until_done(timeout=5) and time.perf_counter() - start < 3
    unwatched.stop()
    assert LiveServer([log]).grace == 30.0


def test_VWR_025_grace_counts_only_while_no_page_is_connected(tmp_path: Path) -> None:
    """A connected page is never cut off by the grace period; it only starts once no page is
    connected, and a stalled page cannot keep the server running past 10 x grace."""
    log = ttt_log(tmp_path)
    server = LiveServer([log], grace=0.2)
    server._streams = 1  # a page is connected and still reading
    server.start()
    try:
        assert not server.wait_until_done(timeout=0.8)  # well past the grace period
        server._streams = 0  # the page went away
        assert server.wait_until_done(timeout=1.0)
    finally:
        server.stop()
    stalled = LiveServer([log], grace=0.2)
    stalled._streams = 1
    stalled.start()
    try:
        start = time.perf_counter()
        assert stalled.wait_until_done(timeout=5)
        assert time.perf_counter() - start >= 1.8  # stopped by the 10 x grace cap
    finally:
        stalled.stop()


def test_VWR_025_follow_reads_appends_after_the_end_of_file(tmp_path: Path) -> None:
    from agentplaykit.viewer.live import follow_lines

    path = tmp_path / "growing.jsonl"
    path.write_text('{"a": 1}\n{"b":', encoding="utf-8")
    stop = threading.Event()
    lines = follow_lines(path, stop, 0.01)
    assert next(lines) == '{"a": 1}'
    assert next(lines) is None  # at the end, with half a line
    with path.open("a", encoding="utf-8") as f:
        f.write(' 2}\n{"c": "é"}\n')
    got = [x for x in (next(lines) for _ in range(5)) if x is not None]
    assert got == ['{"b": 2}', '{"c": "é"}']
    stop.set()


def test_VWR_026_live_page_may_only_talk_to_its_own_server(tmp_path: Path) -> None:
    server = LiveServer([ttt_log(tmp_path)], grace=5)
    url = server.start()
    try:
        html = request(url).read().decode("utf-8")
    finally:
        server.stop()
    policy = csp(html)
    assert policy["connect-src"] == "'self'" and policy["default-src"] == "'none'"
    assert embedded(html, "agentplay-log") == []
    assert embedded(html, "agentplay-mode") == {"live": True}
    assert build_run_page(ttt_log(tmp_path, name="other.jsonl")).count('"live": true') == 0


def test_VWR_014_summary_page_carries_the_summary(tmp_path: Path) -> None:
    summary = {
        "scenario": "x",
        "runs": 1,
        "seeds": [1],
        "logs": ["x-1.jsonl"],
        "reasons": {"finished": 1},
        "outcomes": {"x": 1},
        "errors": {},
        "steps": {"mean": 5, "stdev": 0, "min": 5, "max": 5},
        "cost_usd": {"mean": 0, "stdev": 0, "min": 0, "max": 0, "total": 0},
        "evals": {},
        "rows": [
            {
                "seed": 1,
                "log": "x-1.jsonl",
                "reason": "finished",
                "steps": 5,
                "cost_usd": 0,
                "winners": ["x"],
                "evals": {},
            }
        ],
    }
    path = tmp_path / "x-summary.json"
    path.write_text(json.dumps(summary), encoding="utf-8")
    html = build_summary_page(path)
    data = embedded(html, "agentplay-summary")
    assert data["scenario"] == "x" and data["rows"][0]["page"] is None  # no log file, so no page
    assert write_summary_pages(path).name == "x-summary.html"
    with pytest.raises(ViewerError):
        bad = tmp_path / "bad-summary.json"
        bad.write_text("[1, 2]", encoding="utf-8")
        build_summary_page(bad)
