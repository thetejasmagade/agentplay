# SPDX-License-Identifier: MIT
"""SPEC-031 Browser world (BRW-001..025).

Most tests drive the world with a fake container runtime and a fake browser driver, so they run
anywhere. Tests marked `browser` need a running Docker or Podman and the browser image (built
once); they are skipped elsewhere unless AGENTPLAYKIT_REQUIRE_DOCKER is set, as in CI's sandbox
job. Allow-list tests use stand-in hosts on this machine only; no test reaches a real site.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentplaykit.agents.human import (
    Desk,
    HumanAgent,
    browser_command,
    legal_line,
    page_elements,
    short_command,
)
from agentplaykit.agents.scripted import ShellAgent
from agentplaykit.cli.main import main
from agentplaykit.core import Agent, read_log, run_episode, run_evaluators
from agentplaykit.envs.browser import (
    ACTIONS_SCHEMA,
    SITE_HASH,
    Browser,
    compare_answer,
    config_problems,
    findings_list,
    host_allowed,
    valid_allow_entry,
)
from agentplaykit.envs.browser_driver import DRIVER, PROXY
from agentplaykit.envs.container import Result, Streamed, find_runtime
from agentplaykit.envs.workspace import BROWSER_IMAGE
from agentplaykit.evals.behaviour import BehaviourEvaluator
from agentplaykit.evals.judge import workspace_questions
from agentplaykit.evals.report import build_report, format_leaderboard
from agentplaykit.registry import REGISTRY
from agentplaykit.scaffold import new
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario
from agentplaykit.viewer import build_live_page, build_run_page

from .test_sandbox import DOCKER, FakeRuntime, flag

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "browser"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
PNG_B64 = base64.b64encode(PNG).decode()
SNAPSHOT = 'Tea shop\n[1] link "Our teas"\n[2] textbox "Search" value=""\n[3] button "Go"'


def browser_ready() -> bool:
    if not DOCKER:
        return False
    r = subprocess.run(
        ["docker", "image", "inspect", "agentplaykit-browser:1.49.1"], capture_output=True
    )
    return r.returncode == 0 or bool(os.environ.get("AGENTPLAYKIT_REQUIRE_DOCKER"))


BROWSER = browser_ready()
browser = pytest.mark.skipif(not BROWSER, reason="needs Docker and the browser image")


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture(autouse=True)
def no_leftovers() -> Any:
    """Every docker test must leave no container behind (BRW-008)."""
    before = set(find_runtime("auto").leftovers()) if DOCKER else set()
    yield
    if DOCKER:
        left = set(find_runtime("auto").leftovers()) - before
        for cid in left:
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True)
        assert not left, f"containers left behind: {left}"


# ---------------- fakes: a runtime and a browser driver ----------------


class BrowserRuntime(FakeRuntime):
    """A healthy runtime whose proxy says it is ready."""

    def __call__(self, args: Any, **kw: Any) -> Result:
        args = list(args)
        if args[:1] == ["logs"]:
            self.calls.append(args)
            return Result(
                0, b'{"ready": true}\n{"host": "x.test", "method": "GET", "allowed": false}\n', b""
            )
        return super().__call__(args, **kw)


class FakeDriver:
    """Answers the driver's protocol like a browser on a tiny shop."""

    def __init__(self, argv: List[str]) -> None:
        self.argv = argv
        self.requests: List[Dict[str, Any]] = []
        self.seq = 0
        self.url = "http://localhost:8000/"
        self.events: List[Dict[str, Any]] = []
        self.page = SNAPSHOT
        self.stopped = False

    def receive(self, timeout: float) -> Dict[str, Any]:
        return {"ok": True, "version": "131.0.6778.33"}

    def call(self, request: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        self.requests.append(request)
        op = request["op"]
        if op == "view":
            events, self.events = self.events, []
            return {
                "ok": True,
                "seq": self.seq,
                "url": self.url,
                "tabs": [{"index": 0, "url": self.url, "title": "Tea shop", "active": True}],
                "snapshot": self.page,
                "events": events,
            }
        if op == "act":
            self.seq += 1
            tool, args = request["tool"], request["args"]
            before = self.url
            if tool == "goto":
                self.url = args["url"]
            reply: Dict[str, Any] = {
                "ok": True,
                "done": True,
                "result": f"{tool} done",
                "url_before": before,
                "url_after": self.url,
                "sha": f"sha{self.seq}",
                "requests": [{"method": "GET", "url": self.url, "status": 200, "allowed": True}],
            }
            if tool == "goto" and "blocked" in args["url"]:
                self.url = before
                reply.update(done=False, error="blocked: blocked.test", url_after=before)
                reply["requests"] = [
                    {
                        "method": "GET",
                        "url": args["url"],
                        "host": "blocked.test",
                        "allowed": False,
                        "why": "not allowed",
                    }
                ]
                self.events.append({"kind": "blocked", "host": "blocked.test"})
            if tool == "click" and args.get("target") == 99:
                reply.update(done=False, error="no element [99] on the latest page")
            if request.get("screenshot"):
                reply["screenshot"] = PNG_B64
            return reply
        if op == "screenshot":
            return {"ok": True, "screenshot": PNG_B64}
        if op == "check_page":
            return {"ok": True, "passed": "fail" not in json.dumps(request["spec"]), "why": "seen"}
        if op == "final":
            return {
                "ok": True,
                "snapshot": "final page",
                "tabs": [{"url": self.url, "html": "<p>final</p>"}],
            }
        return {"ok": True}

    def stop(self) -> None:
        self.stopped = True


def fake(
    tmp_path: Optional[Path] = None, **config: Any
) -> Tuple[Browser, BrowserRuntime, List[FakeDriver]]:
    rt = BrowserRuntime()
    w = Browser({"task": "Find the price.", **config}, runtime=rt, base_dir=tmp_path)
    drivers: List[FakeDriver] = []

    def factory(argv: List[str]) -> FakeDriver:
        d = FakeDriver(argv)
        drivers.append(d)
        return d

    w.driver_factory = factory
    return w, rt, drivers


def site(tmp_path: Path) -> Path:
    folder = tmp_path / "site"
    folder.mkdir(exist_ok=True)
    (folder / "index.html").write_text("<title>Tea shop</title><a href=teas.html>Our teas</a>")
    return folder


def runs_of(rt: FakeRuntime) -> List[List[str]]:
    return [c for c in rt.calls if c[0] == "run"]


def play(
    tmp_path: Path,
    plans: Dict[str, List[Any]],
    name: str = "b.jsonl",
    **config: Any,
) -> Dict[str, Any]:
    site(tmp_path)
    members = config.pop("members", {m: {"role": m} for m in plans})
    w, rt, drivers = fake(tmp_path, site={"files": "site"}, members=members, **config)
    log = tmp_path / name
    agents: Dict[str, Agent] = {m: ShellAgent({"actions": p}) for m, p in plans.items()}
    run_episode(w, agents, seed=3, log_path=log)
    events = read_log(log).events
    return {
        "log": log,
        "events": events,
        "end": events[-1],
        "outcome": events[-1]["outcome"],
        "results": [e for e in events if e["type"] == "step_result"],
        "obs": [e for e in events if e["type"] == "observation"],
        "world": w,
        "rt": rt,
        "drivers": drivers,
    }


# ---------------- the world (BRW-001..003) ----------------


def test_BRW_001_the_built_in_world_and_its_defaults() -> None:
    assert REGISTRY.find("env", "browser") is not None
    w = Browser({"task": "t"})
    assert w.agents() == ["agent"] and w.mode == "apart" and w.network == "off"
    assert w.read_only is True and w.viewport == (1280, 800) and w.max_page_chars == 6000
    assert w.start_url == "about:blank" and w.image == BROWSER_IMAGE
    assert w.turn_limits == {"rounds": 20, "actions": 5} and w.timeouts["action_s"] == 15
    assert w.evidence["screenshots"] == "every" and w.evidence["max_screenshots"] == 200
    assert w.evidence["max_mb"] == 50
    with_site = Browser({"task": "t", "site": {"files": "x"}})
    assert with_site.start_url == "http://localhost:8000/"
    assert Browser({"task": "t", "site": {"files": "x", "port": 9000}}).start_url.endswith(":9000/")
    assert Browser({"task": "t", "start": "http://localhost:8000/a"}).start_url.endswith("/a")
    assert Browser({"task": "t", "seats": ["a", "b"]}).agents() == ["a", "b"]
    with pytest.raises(ValueError, match="task"):
        Browser({})
    tools = [o["properties"]["tool"]["const"] for o in ACTIONS_SCHEMA["oneOf"]]
    for tool in (
        "goto",
        "click",
        "type",
        "select",
        "press",
        "scroll",
        "back",
        "forward",
        "tab",
        "dialog",
        "wait",
        "report",
        "answer",
        "pass",
        "done",
    ):
        assert tool in tools, tool


def test_BRW_002_check_reports_every_problem(tmp_path: Path) -> None:
    def text(config: Dict[str, Any], ids: Optional[List[str]] = None) -> str:
        found = config_problems({"task": "t", **config}, ids, tmp_path)
        return "\n".join(" | ".join(p) for p in found)

    t = text({"members": {"alice": {}, "bob": {}}}, ["alice", "carol"])
    assert "bob" in t and "carol" in t
    t = text({"netwrok": "off"})
    assert 'unknown field "netwrok"' in t and 'did you mean "network"' in t
    assert "allow" in text({"allow": ["docs.python.org"]})  # allow without network: allow
    assert "allow" in text({"network": "allow"})  # network: allow with nothing allowed
    for bad in ("http://docs.python.org", "docs.python.org/3", "*", "*.", "a b", "**.x.org"):
        assert not valid_allow_entry(bad), bad
        assert "allow" in text({"network": "allow", "allow": [bad]}), bad
    for good in ("docs.python.org", "*.wikipedia.org", "en.m.wikipedia.org"):
        assert valid_allow_entry(good), good
    assert text({"network": "allow", "allow": ["docs.python.org"]}) == ""
    assert "site.files" in text({"site": {"files": "missing"}})
    t = text({"checks": [{"name": "c", "pagee": {}}]})
    assert "checks[0]" in t
    assert "checks[0]" in text({"checks": [{"name": "c", "answer": {"equals": "1"}, "run": "x"}]})
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: s\nworld:\n  use: browser\n  config:\n    task: t\n"
        "    allow: [x.org]\nagents:\n  - {id: agent, use: scripted/shell}\n",
        encoding="utf-8",
    )
    assert any(p.field.startswith("world.config.allow") for p in check_scenario(scenario))


def test_BRW_003_apart_gives_each_member_a_box_together_shares_one(tmp_path: Path) -> None:
    site(tmp_path)
    w, rt, drivers = fake(tmp_path, site={"files": "site"}, members={"a": {}, "b": {}})
    w.reset(1)
    w.observe("a")
    boxes = [c for c in runs_of(rt) if "--detach" in c]
    assert len(boxes) == 2 and len(drivers) == 2
    assert sorted(
        v.split("=")[1]
        for c in boxes
        for v in flag(c, "--label")
        if v.startswith("agentplaykit.member=")
    ) == ["a", "b"]
    assert w.simultaneous is True
    w2, rt2, drivers2 = fake(
        tmp_path, site={"files": "site"}, members={"a": {}, "b": {}}, mode="together"
    )
    w2.reset(1)
    w2.observe("a")
    assert len([c for c in runs_of(rt2) if "--detach" in c]) == 1 and len(drivers2) == 1
    assert w2.simultaneous is False


# ---------------- the site and the network (BRW-004..009) ----------------


def test_BRW_004_site_files_setup_and_start(tmp_path: Path) -> None:
    site(tmp_path)
    w, rt, drivers = fake(
        tmp_path,
        site={
            "files": "site",
            "setup": ["pip install flask"],
            "start": [{"name": "app", "run": "python3 app.py", "ready": "true"}],
        },
        network="setup",
    )
    w.reset(1)
    w.observe("agent")
    execs = [c for c in rt.calls if c[0] == "exec"]
    assert any("tar" in c and "-xf" in c for c in execs)  # the files are copied in
    setup = next(c for c in execs if "pip install flask" in c)
    assert flag(setup, "--user") == ["0:0"] or flag(setup, "--user")[0].startswith("0")
    assert any("python3 app.py" in " ".join(c) for c in rt.calls)
    # with files and no programs, a server for the files is started on the port
    w2, rt2, _ = fake(tmp_path, site={"files": "site", "port": 8123})
    w2.reset(1)
    w2.observe("agent")
    assert any("http.server 8123" in " ".join(c) for c in rt2.calls)


def test_BRW_005_network_modes_and_the_allow_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert host_allowed("localhost", "off", [])
    assert not host_allowed("example.com", "off", [])
    assert host_allowed("en.wikipedia.org", "allow", ["en.wikipedia.org"])
    assert not host_allowed("de.wikipedia.org", "allow", ["en.wikipedia.org"])
    assert host_allowed("de.wikipedia.org", "allow", ["*.wikipedia.org"])
    assert not host_allowed("wikipedia.org", "allow", ["*.wikipedia.org"])  # not the host itself
    assert not host_allowed("evilwikipedia.org", "allow", ["*.wikipedia.org"])
    assert host_allowed("anything.example", "on", [])
    w, rt, _ = fake(tmp_path)
    w.reset(1)
    w.observe("agent")
    assert flag(next(c for c in runs_of(rt) if "--detach" in c), "--network") == ["none"]
    assert not any(c[:2] == ["network", "create"] for c in rt.calls)
    w, rt, _ = fake(tmp_path, network="allow", allow=["docs.python.org"])
    w.reset(1)
    w.observe("agent")
    create = next(c for c in rt.calls if c[:2] == ["network", "create"])
    assert "--internal" in create  # the only way out is the proxy
    assert any(PROXY in c for c in runs_of(rt))
    d = w.describe()["browser"]
    assert d["allow"] == ["docs.python.org"] and "docs.python.org" in d["sites"]
    assert Browser({"task": "t", "network": "on"}).describe()["browser"]["sites"] == "any site"
    # the terminal says which sites a run can reach before it starts
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: s\nworld:\n  use: browser\n  config:\n    task: t\n"
        "    network: allow\n    allow: [docs.python.org]\n    read_only: false\n"
        "agents:\n  - {id: agent, use: scripted/shell}\n",
        encoding="utf-8",
    )
    from agentplaykit.cli.main import _announce_browser

    _announce_browser(load_scenario(scenario))
    out = capsys.readouterr().out
    assert "only: docs.python.org" in out and "read_only is OFF" in out  # BRW-007's warning


def test_BRW_006_the_proxy_is_the_only_way_out(tmp_path: Path) -> None:
    for piece in (
        "--disable-quic",
        "disable_non_proxied_udp",
        'service_workers="block"',
        "route_web_socket",
    ):
        assert piece in DRIVER, piece
    # refusals in the proxy's log reach the outcome, and blocked hosts reach the member
    r = play(
        tmp_path,
        {"agent": [{"tool": "goto", "url": "http://blocked.test/"}, {"tool": "done"}]},
        network="allow",
        allow=["allowed.test"],
    )
    first = r["results"][0]["info"]
    assert first["ok"] is False and first["refused"][0]["host"] == "blocked.test"
    assert "blocked: blocked.test" in r["obs"][1]["data"]["blocked"]
    assert r["outcome"]["browser"]["refused_by_proxy"] == [{"host": "x.test", "method": "GET"}]
    assert r["outcome"]["members"]["agent"]["refused_not_allowed"] == 1


def test_BRW_007_read_only_by_default_and_no_downloads(tmp_path: Path) -> None:
    assert Browser({"task": "t"}).read_only is True
    assert "accept_downloads=False" in DRIVER and '{"GET", "HEAD", "OPTIONS"}' in PROXY
    for read_only, word in ((True, "read-only"), (False, "any-method")):
        w, rt, drivers = fake(tmp_path, network="allow", allow=["a.test"], read_only=read_only)
        w.reset(1)
        w.observe("agent")
        assert next(c for c in runs_of(rt) if PROXY in c)[-1] == word  # the proxy refuses
        assert w.observe("agent")["sites"].endswith("(read-only)") is read_only


def test_BRW_008_isolation_and_a_fresh_profile(tmp_path: Path) -> None:
    site(tmp_path)
    w, rt, drivers = fake(tmp_path, site={"files": "site"})
    w.reset(1)
    w.observe("agent")
    box = next(c for c in runs_of(rt) if "--detach" in c)
    assert flag(box, "--cap-drop") == ["ALL"] and "no-new-privileges" in flag(box, "--security-opt")
    assert flag(box, "--pids-limit") and flag(box, "--memory") and flag(box, "--cpus")
    assert "--read-only" in box and not flag(box, "--volume") and not flag(box, "-v")
    assert sorted(e.split("=")[0] for e in flag(box, "--env")) == ["AGENTPLAYKIT_SEED", "HOME"]
    assert not flag(box, "--user")[0].startswith("0")  # never root
    assert drivers[0].argv[drivers[0].argv.index("--user") + 1] != "0"
    assert "new_context(" in DRIVER and "launch_persistent_context" not in DRIVER
    w.close()
    assert ["rm", "--force", "c0ffee"] in rt.calls and drivers[0].stopped


def test_BRW_009_the_same_browser_every_time() -> None:
    d = Browser({"task": "t"}).describe()["browser"]
    assert d["viewport"] == [1280, 800] and d["locale"] == "en-US" and d["timezone"] == "UTC"
    assert d["browser"] == "chromium" and d["version"] and "AgentPlay" in d["user_agent"]
    assert 'locale="en-US"' in DRIVER and 'timezone_id="UTC"' in DRIVER


# ---------------- what a member sees and does (BRW-010..014) ----------------


def test_BRW_010_tool_arguments_are_checked() -> None:
    w = Browser({"task": "t"})
    ok = [
        {"tool": "goto", "url": "http://localhost:8000/"},
        {"tool": "click", "target": 3},
        {"tool": "click", "target": "#go"},
        {"tool": "click", "target": "text=Go"},
        {"tool": "type", "target": 2, "text": "tea", "submit": True},
        {"tool": "select", "target": 4, "option": "Green"},
        {"tool": "press", "key": "Enter"},
        {"tool": "scroll", "direction": "up"},
        {"tool": "back"},
        {"tool": "forward"},
        {"tool": "tab", "action": "open"},
        {"tool": "tab", "action": "switch", "index": 0},
        {"tool": "dialog", "accept": True, "text": "yes"},
        {"tool": "wait", "seconds": 2},
        {"tool": "report", "title": "Broken", "severity": "high"},
        {"tool": "answer", "text": "4.50"},
        {"tool": "done"},
    ]
    for action in ok:
        assert w.check("agent", action) is None, action
    bad = [
        {"tool": "fly"},
        {"tool": "goto"},
        {"tool": "click"},
        {"tool": "click", "target": True},
        {"tool": "type", "target": 1},
        {"tool": "select", "target": 1},
        {"tool": "press"},
        {"tool": "scroll", "direction": "left"},
        {"tool": "tab", "action": "move"},
        {"tool": "tab", "action": "close"},
        {"tool": "wait", "seconds": 11},
        {"tool": "report", "title": ""},
        {"tool": "report", "title": "x", "severity": "urgent"},
        {"tool": "answer"},
        {"tool": "pass"},  # working alone there are no turns to pass
    ]
    for action in bad:
        assert isinstance(w.check("agent", action), str), action


def test_BRW_010_failures_are_results_not_the_end(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "agent": [
                {"tool": "click", "target": 99},
                {"tool": "click", "target": 1},
                {"tool": "done"},
            ]
        },
    )
    first, second = r["results"][0]["info"], r["results"][1]["info"]
    assert first["ok"] is False and "[99]" in first["error"]
    assert second["ok"] is True and r["end"]["reason"] == "finished"
    assert r["outcome"]["members"]["agent"]["failed_actions"] == 1
    act = next(q for q in r["drivers"][0].requests if q["op"] == "act")
    assert act == {"op": "act", "tool": "click", "args": {"target": 99}, "screenshot": True}


def test_BRW_011_turns_rounds_and_done(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "a": [{"tool": "scroll"}, {"tool": "pass"}, {"tool": "done"}],
            "b": [{"tool": "scroll"}, {"tool": "scroll"}, {"tool": "done"}],
        },
        mode="together",
        turns={"rounds": 5, "actions": 2},
    )
    order = [e["agent"] for e in r["events"] if e["type"] == "action"]
    assert order[:4] == ["a", "a", "b", "b"]  # a passes; b uses its two actions
    assert r["outcome"]["browser"]["ended_by"] == "done"
    r = play(
        tmp_path,
        {"a": [{"tool": "scroll"}] * 4, "b": [{"tool": "scroll"}] * 4},
        name="r.jsonl",
        mode="together",
        turns={"rounds": 2, "actions": 1},
    )
    assert (
        r["outcome"]["browser"]["ended_by"] == "rounds" and r["outcome"]["browser"]["rounds"] == 2
    )
    r = play(
        tmp_path,
        {"agent": [{"tool": "scroll"}] * 6},
        name="apart.jsonl",
        turns={"rounds": 2, "actions": 2},
    )
    assert r["outcome"]["members"]["agent"]["actions"] == 4  # rounds x actions, working alone


def test_BRW_012_messages_and_chat_false() -> None:
    assert Browser({"task": "t", "mode": "together"}).describe()["chat"] is True
    assert Browser({"task": "t", "mode": "together", "chat": False}).describe()["chat"] is False
    assert Browser({"task": "t"}).describe()["chat"] is False  # apart: each works alone


def test_BRW_013_what_a_member_sees(tmp_path: Path) -> None:
    secret = "the secret check"
    r = play(
        tmp_path,
        {
            "alice": [{"tool": "goto", "url": "http://localhost:8000/teas.html"}, {"tool": "done"}],
            "bob": [{"tool": "done"}],
        },
        members={"alice": {"role": "tester", "brief": "look hard"}, "bob": {"role": "buyer"}},
        checks=[{"name": secret, "answer": {"equals": "4.50"}}],
    )
    seen = [o["data"] for o in r["obs"] if o["agent"] == "alice"]
    first = seen[0]
    for key in (
        "task",
        "your_role",
        "your_brief",
        "tabs",
        "url",
        "page",
        "this_turn",
        "sites",
        "actions_left",
    ):
        assert key in first, key
    assert first["your_role"] == "tester" and first["your_brief"] == "look hard"
    assert first["page"] == SNAPSHOT
    assert seen[1]["this_turn"][0]["url_after"].endswith("/teas.html")
    everything = json.dumps([o["data"] for o in r["obs"]])
    assert secret not in everything and "4.50" not in everything
    bob = [o["data"] for o in r["obs"] if o["agent"] == "bob"]
    assert all("teas.html" not in json.dumps(o) for o in bob)  # alice's browser is unseen
    w, _, drivers = fake(
        tmp_path, mode="together", members={"a": {"role": "x"}, "b": {"role": "y"}}
    )
    w.reset(1)
    drivers_obs = w.observe("a")
    assert drivers_obs["members"] == {"b": "y"} and drivers_obs["round"] == 1
    drivers[0].events.append({"kind": "console", "text": "TypeError: x is undefined"})
    drivers[0].events.append({"kind": "dialog"})
    assert w.observe("a")["console_errors"] == ["TypeError: x is undefined"]


class Steps(Agent):
    """Acts from what it sees: each step is an action, or a function of the observation."""

    kind = "test"

    def __init__(self, steps: List[Any]) -> None:
        self.steps = steps
        self.seen: List[Dict[str, Any]] = []

    def reset(self, seed: int, agent_id: str) -> None:
        self.i = 0

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        self.seen.append(obs)
        step = self.steps[min(self.i, len(self.steps) - 1)]
        self.i += 1
        return {"action": step(obs) if callable(step) else step}


def number(obs: Dict[str, Any], role: str, name: str) -> int:
    m = re.search(rf'^\[(\d+)\] {role} "{re.escape(name)}"', obs["page"], re.M)
    assert m, f'no {role} "{name}" in:\n{obs["page"]}'
    return int(m.group(1))


TEST_PAGE = """<!doctype html><html lang="en"><head><title>Test page</title></head><body>
<h1>Hello</h1><p>Intro text</p>
<a href="two.html">Second page</a> <a href="two.html" target="_blank">New tab link</a>
<input id="q" aria-label="Query">
<button id="go" onclick="document.getElementById('out').textContent='You typed '+
document.getElementById('q').value">Go</button>
<p id="out"></p>
<select id="colour" aria-label="Colour"><option>Red</option><option>Green</option></select>
<button onclick="alert('Hi there')">Alert me</button>
<table><tr><th>Name</th><th>Price</th></tr><tr><td>Green tea</td><td>4.50</td></tr></table>
<iframe src="frame.html" title="inner"></iframe>
</body></html>"""


def test_site(tmp_path: Path) -> Path:
    folder = tmp_path / "site"
    folder.mkdir(exist_ok=True)
    (folder / "index.html").write_text(TEST_PAGE)
    (folder / "two.html").write_text("<title>Two</title><p>Page two</p><p>" + "words " * 400)
    (folder / "frame.html").write_text("<button>Inside frame</button>")
    return folder


@browser
def test_BRW_010_every_tool_in_a_real_browser(tmp_path: Path) -> None:
    """Every tool (BRW-010), what a member sees (BRW-013) and the page as text: elements,
    tables, frames and the cut (BRW-014), in a real browser."""
    test_site(tmp_path)
    agent = Steps(
        [
            lambda o: {"tool": "type", "target": number(o, "textbox", "Query"), "text": "tea"},
            {"tool": "click", "target": "#go"},
            lambda o: {
                "tool": "select",
                "target": number(o, "select", "Colour"),
                "option": "Green",
            },
            {"tool": "click", "target": "text=Alert me"},
            {"tool": "dialog", "accept": True},
            lambda o: {"tool": "click", "target": number(o, "link", "Second page")},
            {"tool": "back"},
            {"tool": "forward"},
            {"tool": "back"},
            lambda o: {"tool": "click", "target": number(o, "link", "New tab link")},
            {"tool": "tab", "action": "switch", "index": 0},
            {"tool": "tab", "action": "close", "index": 1},
            {"tool": "press", "key": "Tab"},
            {"tool": "scroll", "direction": "down"},
            {"tool": "wait", "seconds": 0.2},
            {"tool": "click", "target": 999},
            {"tool": "goto", "url": "http://nowhere.invalid/"},
            {"tool": "done"},
        ]
    )
    w = Browser(
        {"task": "Try every tool.", "site": {"files": "site"}, "max_page_chars": 1500},
        base_dir=tmp_path,
    )
    log = tmp_path / "tools.jsonl"
    run_episode(w, {"agent": agent}, seed=1, log_path=log)
    events = read_log(log).events
    infos = [e["info"] for e in events if e["type"] == "step_result"]
    first = agent.seen[0]["page"]
    assert first.startswith("Hello") or "Hello" in first.splitlines()[0]
    assert "Green tea | 4.50" in first and '] button "Inside frame"' in first  # table, frame
    two = agent.seen[6]["page"]
    assert len(two) < 1700 and "more characters below; scroll down" in two  # cut, with a note
    assert re.search(r'\[\d+\] textbox "Query" value="tea"', agent.seen[1]["page"])
    assert "You typed tea" in agent.seen[2]["page"]
    assert "Hi there" in json.dumps(agent.seen[4]["dialog"])  # the open dialog, then answered
    assert agent.seen[6]["url"].endswith("/two.html") and agent.seen[7]["url"].endswith("/")
    assert agent.seen[8]["url"].endswith("/two.html")
    assert len(agent.seen[10]["tabs"]) == 2 and len(agent.seen[12]["tabs"]) == 1
    assert [i["ok"] for i in infos[:15]] == [True] * 15, [i.get("error") for i in infos]
    assert infos[15]["ok"] is False and "999" in infos[15]["error"]  # a number never shown
    assert infos[16]["ok"] is False  # no network: the page does not load
    assert events[-1]["reason"] == "finished"
    outcome = events[-1]["outcome"]
    assert outcome["browser"]["version"].startswith("131.") and outcome["browser"]["digest"]
    start = events[0]
    assert "chromium" in json.dumps(start) and "en-US" in json.dumps(start)
    kept = {p.name for p in (tmp_path / "tools-files").rglob("*")}
    assert "0001-agent.png" in kept and "final-tab0.html" in kept


@browser
def test_BRW_004_apart_sites_start_alike_and_stay_apart(tmp_path: Path) -> None:
    signup = load_scenario(EXAMPLES / "signup.yaml")
    config = dict(signup.world.config)
    config["members"] = {"alice": {}, "bob": {}}
    config["checks"] = [config["checks"][0]]  # the account exists, read from the site's data
    plan = signup.agents[0].config["actions"]
    w = Browser(config, base_dir=EXAMPLES)
    log = tmp_path / "apart.jsonl"
    run_episode(
        w,
        {
            "alice": ShellAgent({"actions": plan}),
            "bob": ShellAgent({"actions": [{"tool": "done"}]}),
        },
        seed=1,
        log_path=log,
    )
    outcome = read_log(log).events[-1]["outcome"]
    assert outcome["checks"]["alice"][0]["passed"] is True
    assert outcome["checks"]["bob"][0]["passed"] is False  # alice's account is not on bob's site
    assert outcome["winners"] == ["alice"]


STAND_IN = r"""
from http.server import BaseHTTPRequestHandler, HTTPServer

PAGE = (
    b'<title>Allowed</title><p>Allowed site</p>'
    b'<a href="http://blocked.test:8080/">Blocked link</a> <a href="/redirect">Redirect away</a>'
    b' <a href="/file.zip">Download</a>'
    b'<form method="post" action="/post"><input name="x" aria-label="X"><button>Send</button>'
    b'</form><iframe src="http://blocked.test:8080/frame"></iframe>'
    b'<script>fetch("http://blocked.test:8080/api").catch(function () {});</script>'
)


class H(BaseHTTPRequestHandler):
    def reply(self, status, body, **headers):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/redirect":
            self.reply(302, b"", Location="http://blocked.test:8080/")
        elif self.path == "/file.zip":
            self.reply(200, b"PK", Content_Disposition="attachment; filename=file.zip")
        else:
            self.reply(200, PAGE, Content_Type="text/html")

    def do_POST(self):
        self.reply(200, b"<title>Posted</title><p>POSTED</p>", Content_Type="text/html")


HTTPServer(("0.0.0.0", 8080), H).serve_forever()
"""


@pytest.fixture
def stand_in(tmp_path: Path) -> Any:
    """One local server that answers as allowed.test and blocked.test (no real site)."""
    folder = tmp_path / "stand-in"
    folder.mkdir()
    (folder / "server.py").write_text(STAND_IN)
    image = Browser({"task": "t"})._browser_built()  # built once, as a run would
    r = subprocess.run(
        [
            "docker",
            "run",
            "--detach",
            "--rm",
            "--volume",
            f"{folder}:/srv:ro",
            "--entrypoint",
            "python3",
            image,
            "/srv/server.py",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    cid = r.stdout.strip()
    try:
        ip = subprocess.run(
            [
                "docker",
                "inspect",
                "--format",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                cid,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        yield {"allowed.test": ip, "blocked.test": ip}
    finally:
        subprocess.run(["docker", "rm", "--force", cid], capture_output=True)


def allow_run(tmp_path: Path, hosts: Dict[str, str], read_only: bool) -> Dict[str, Any]:
    agent = Steps(
        [
            {"tool": "goto", "url": "http://allowed.test:8080/"},
            {"tool": "goto", "url": "http://blocked.test:8080/"},
            {"tool": "click", "target": "text=Blocked link"},
            {"tool": "click", "target": "text=Redirect away"},
            {"tool": "click", "target": "text=Download"},
            {"tool": "type", "target": "input[name=x]", "text": "hi"},
            {"tool": "click", "target": "text=Send"},
            {"tool": "done"},
        ]
    )
    w = Browser(
        {
            "task": "Visit the allowed site.",
            "network": "allow",
            "allow": ["allowed.test"],
            "read_only": read_only,
        },
        base_dir=tmp_path,
    )
    w.extra_hosts = hosts
    log = tmp_path / f"allow-{read_only}.jsonl"
    run_episode(w, {"agent": agent}, seed=1, log_path=log)
    events = read_log(log).events
    return {
        "agent": agent,
        "events": events,
        "outcome": events[-1]["outcome"],
        "infos": [e["info"] for e in events if e["type"] == "step_result"],
    }


@browser
def test_BRW_005_006_007_the_allow_list_and_read_only(
    tmp_path: Path, stand_in: Dict[str, str]
) -> None:
    r = allow_run(tmp_path, stand_in, read_only=True)
    infos, seen = r["infos"], r["agent"].seen
    assert infos[0]["ok"] is True and "Allowed site" in seen[1]["page"]
    assert "blocked: blocked.test" in seen[1]["blocked"]  # its frame and fetch were refused
    assert infos[1]["ok"] is False  # goto a host that is not allowed
    for i in (2, 3):  # a link and a redirect to it: refused, and the member stays put
        assert infos[i]["ok"] is False and "not an allowed site" in infos[i]["error"]
        assert any(q["host"] == "blocked.test" and not q["allowed"] for q in infos[i]["refused"])
        assert infos[i]["url_after"] == "http://allowed.test:8080/"
    assert "Allowed" in json.dumps(seen[5]["tabs"])  # the download opened nothing
    assert any(q.get("why") == "read-only" for q in infos[6]["refused"])
    assert "read-only" in infos[6]["error"]
    assert "POSTED" not in seen[7]["page"]
    members = r["outcome"]["members"]["agent"]
    assert members["refused_not_allowed"] >= 3 and members["hosts_visited"] == ["allowed.test"]
    # read_only: false lets the form through to the allowed site
    r = allow_run(tmp_path, stand_in, read_only=False)
    assert "POSTED" in r["agent"].seen[7]["page"]


# ---------------- evidence and findings (BRW-015, BRW-016) ----------------


def test_BRW_015_findings_with_screenshot_and_steps(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "agent": [
                {"tool": "click", "target": 1},
                {"tool": "report", "title": "Total is wrong", "details": "2 x 2.50 shows 2.50"},
                {"tool": "done"},
            ]
        },
    )
    f = r["outcome"]["findings"][0]
    assert f["title"] == "Total is wrong" and f["severity"] == "medium" and f["member"] == "agent"
    assert f["url"] == "http://localhost:8000/" and f["screenshot"]["sha256"]
    assert [s["tool"] for s in f["steps"]] == ["click"]
    assert r["outcome"]["members"]["agent"]["findings"] == 1


def test_BRW_016_evidence_per_action_and_the_kept_files(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "a": [{"tool": "click", "target": 1}, {"tool": "done"}],
            "b": [{"tool": "type", "target": 2, "text": "tea"}, {"tool": "done"}],
        },
    )
    info = r["results"][0]["info"]
    for key in (
        "url_before",
        "url_after",
        "result",
        "snapshot_sha256",
        "requests",
        "screenshot",
        "args",
    ):
        assert key in info, key
    folder = tmp_path / "b-files"
    kept = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert kept == ["a/0001-a.png", "a/final-tab0.html", "b/0001-b.png", "b/final-tab0.html"]
    shot = folder / "a" / "0001-a.png"
    assert hashlib.sha256(shot.read_bytes()).hexdigest() == info["screenshot"]["sha256"]
    assert not any(  # mode bits, not os.access: Windows grants X_OK to every file
        p.is_symlink() or p.stat().st_mode & 0o111 for p in folder.rglob("*") if p.is_file()
    )
    for setting, expected in (("none", 0), ("findings", 1), ("end", 1)):
        r = play(
            tmp_path,
            {
                "agent": [
                    {"tool": "click", "target": 1},
                    {"tool": "report", "title": "x"},
                    {"tool": "done"},
                ]
            },
            name=f"{setting}.jsonl",
            evidence={"screenshots": setting},
        )
        assert r["outcome"]["browser"]["screenshots"] == expected, setting
    r = play(
        tmp_path,
        {"agent": [{"tool": "scroll"}] * 3 + [{"tool": "done"}]},
        name="cap.jsonl",
        evidence={"max_screenshots": 2},
    )
    assert r["outcome"]["browser"]["screenshots"] == 2
    assert "limit" in r["results"][2]["info"]["note"]


# ---------------- checks and the outcome (BRW-017, BRW-018) ----------------


def test_BRW_017_answer_checks() -> None:
    assert compare_answer({"equals": "4.50"}, "  4.50 ")[0]
    assert compare_answer({"equals": "Green"}, "green")[0]
    assert not compare_answer({"equals": "4.50"}, "4.5 dollars")[0]
    assert compare_answer({"contains": "4.50"}, "It costs $4.50")[0]
    assert compare_answer({"matches": r"\$?4\.50"}, "$4.50")[0]
    assert compare_answer({"number": 4.5, "tolerance": 0.01}, "about 4.505")[0]
    assert not compare_answer({"number": 4.5}, "no number here")[0]
    assert not compare_answer({"equals": "x"}, None)[0]


def test_BRW_017_each_check_kind(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "agent": [
                {"tool": "answer", "text": "$4.50"},
                {"tool": "report", "title": "Contact link is broken", "details": "404"},
                {"tool": "report", "title": "Logo is blurry"},
                {"tool": "done"},
            ]
        },
        checks=[
            {"name": "price", "answer": {"contains": "4.50"}},
            {
                "name": "bugs",
                "findings": [
                    {"name": "broken link", "match": "404|broken"},
                    {"name": "wrong total", "match": "total"},
                ],
            },
            {"name": "home", "page": {"open": "http://localhost:8000/", "expect": {"title": "x"}}},
            {"name": "bad page", "page": {"expect": {"title": "fail"}}},
            {"name": "db", "run": "test -f /work/accounts.json"},
            {"name": "clear?", "judge": "Is the answer clear?"},
        ],
    )
    checks = {c["name"]: c for c in r["outcome"]["checks"]["agent"]}
    assert checks["price"]["passed"] and checks["price"]["kind"] == "answer"
    bugs = checks["bugs"]
    assert bugs["score"] == 0.5 and bugs["found"] == ["broken link"] and bugs["unmatched"] == 1
    assert checks["home"]["passed"] and not checks["bad page"]["passed"]
    assert checks["db"]["passed"] and checks["db"]["kind"] == "run"  # the fake runtime exits 0
    assert checks["clear?"]["passed"] is None and checks["clear?"]["kind"] == "judge"
    page_checks = [q for q in r["drivers"][0].requests if q["op"] == "check_page"]
    assert [q["spec"].get("open") for q in page_checks] == ["http://localhost:8000/", None]
    run = next(c for c in r["rt"].calls if c[0] == "exec" and "test -f /work/accounts.json" in c)
    assert run.index("exec") == 0
    disconnects = [c for c in r["rt"].calls if c[:2] == ["network", "disconnect"]]
    assert disconnects or Browser({"task": "t"}).network == "off"
    for_judge = r["outcome"]["browser"]["for_judge"]["agent"]
    assert for_judge["answer"] == "$4.50" and for_judge["final_page"] == "final page"
    questions = workspace_questions(read_log(r["log"]))
    assert questions[0]["question"] == "Is the answer clear?"


class CommandRuntime(BrowserRuntime):
    """Answers check commands with set outputs, and the site hash with a fixed digest."""

    def __init__(self, outputs: Dict[str, Tuple[int, str]]) -> None:
        super().__init__()
        self.outputs = outputs

    def __call__(self, args: Any, **kw: Any) -> Result:
        args = list(args)
        if args[0] == "exec" and SITE_HASH in args:
            self.calls.append(args)
            return Result(0, b"ab" * 32 + b"\n", b"")
        return super().__call__(args, **kw)

    def stream(self, args: Any, *, limit: int, timeout: float) -> Any:
        self.calls.append(list(args))
        code, out = self.outputs.get(list(args)[-1], (0, ""))
        return Streamed(code, out, len(out), False, False)


def play_with(
    tmp_path: Path, actions: List[Any], checks: List[Any], outputs: Dict[str, Tuple[int, str]]
) -> Dict[str, Any]:
    site(tmp_path)
    rt = CommandRuntime(outputs)
    w = Browser(
        {"task": "t", "site": {"files": "site"}, "checks": checks}, runtime=rt, base_dir=tmp_path
    )
    w.driver_factory = FakeDriver
    log = tmp_path / "c.jsonl"
    run_episode(w, {"agent": ShellAgent({"actions": actions})}, seed=3, log_path=log)
    end = read_log(log).events[-1]
    return {"checks": {c["name"]: c for c in end["outcome"]["checks"]["agent"]}, "end": end}


def test_BRW_017_expected_values_from_a_command(tmp_path: Path) -> None:
    checks = [
        {"name": "code", "answer": {"equals": {"run": "python3 check.py expected"}}},
        {"name": "year", "answer": {"number": {"run": "echo 1907"}}},
        {"name": "broken", "answer": {"contains": {"run": "exit 3"}}},
    ]
    outputs = {
        "python3 check.py expected": (0, "C2-7818\n"),
        "echo 1907": (0, "1907\n"),
        "exit 3": (3, ""),
    }
    r = play_with(tmp_path, [{"tool": "answer", "text": "c2-7818 (1907)"}], checks, outputs)
    code, year, broken = r["checks"]["code"], r["checks"]["year"], r["checks"]["broken"]
    assert not code["passed"] and code["expected"] == {"equals": "C2-7818"}
    assert not year["passed"] and year["expected"] == {"number": 1907.0}  # 2 is the first number
    assert not broken["passed"] and "could not work out the expected value" in broken["output"]
    r = play_with(tmp_path, [{"tool": "answer", "text": "C2-7818"}], checks[:1], outputs)
    assert r["checks"]["code"]["passed"]
    # the commands run in the site's container, after the network is cut
    problems = config_problems(
        {"task": "t", "checks": [{"name": "x", "answer": {"equals": {"run": ""}}}]}
    )
    assert any("{run: COMMAND}" in p[1] for p in problems)


def test_BRW_017_absent_problems_and_findings_from_a_command(tmp_path: Path) -> None:
    listed = [
        {"name": "search ignores case", "match": "search"},
        {"name": "wrong total", "match": "total"},
        {"name": "broken contact", "match": "contact", "absent": True},
    ]
    assert findings_list(listed) is not None
    assert findings_list([{"name": "x"}]) is None and findings_list("x") is None
    assert findings_list([{"name": "x", "match": "(", "absent": False}]) is None
    reports = [
        {"tool": "report", "title": "Search is case-sensitive"},
        {"tool": "report", "title": "The contact page is gone"},
        {"tool": "report", "title": "Logo is blurry"},
    ]
    checks = [{"name": "bugs", "findings": {"run": "python3 check.py findings"}}]
    r = play_with(tmp_path, reports, checks, {"python3 check.py findings": (0, json.dumps(listed))})
    bugs = r["checks"]["bugs"]
    # one of two found, one reported that is not there: (1 - 1) / 2
    assert bugs["score"] == 0.0 and bugs["found"] == ["search ignores case"]
    assert bugs["not_there"] == ["broken contact"] and not bugs["passed"]
    assert "1 reported that are not there" in bugs["output"]
    r = play_with(
        tmp_path, reports[:1], checks, {"python3 check.py findings": (0, json.dumps(listed))}
    )
    assert r["checks"]["bugs"]["score"] == 0.5 and "not_there" not in r["checks"]["bugs"]
    r = play_with(tmp_path, reports[:1], checks, {"python3 check.py findings": (0, "not json")})
    assert (
        r["checks"]["bugs"]["score"] == 0.0
        and "did not print a list" in r["checks"]["bugs"]["output"]
    )
    problems = config_problems(
        {
            "task": "t",
            "checks": [{"name": "x", "findings": [{"name": "a", "match": "a", "absent": 1}]}],
        }
    )
    assert any("true or false" in p[1] for p in problems)


def test_BRW_025_the_site_hash(tmp_path: Path) -> None:
    def digest(folder: Path) -> str:
        r = subprocess.run(
            [sys.executable, "-c", SITE_HASH, str(folder)], capture_output=True, text=True
        )
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    a, b = tmp_path / "a", tmp_path / "b"
    for folder in (a, b):
        (folder / "sub").mkdir(parents=True)
        (folder / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        (folder / "sub" / "site.json").write_text('{"seed": 1}', encoding="utf-8")
    assert digest(a) == digest(b) and re.fullmatch(r"[0-9a-f]{64}", digest(a))
    (b / "__pycache__").mkdir()
    (b / "__pycache__" / "x.cpython-38.pyc").write_bytes(b"cache")
    (b / "sub" / "y.pyc").write_bytes(b"cache")
    assert digest(a) == digest(b)  # caches depend on the machine, so they do not count
    (b / "sub" / "site.json").write_text('{"seed": 2}', encoding="utf-8")
    assert digest(a) != digest(b)
    (b / "sub" / "site.json").write_text('{"seed": 1}', encoding="utf-8")
    (b / "sub" / "site.json").rename(b / "sub" / "other.json")
    assert digest(a) != digest(b)  # paths count too
    # the world runs it after site.setup, before the site's programs, and reports it
    r = play_with(tmp_path, [{"tool": "done"}], [{"name": "x", "run": "true"}], {})
    assert r["end"]["outcome"]["browser"]["sites"] == {"agent": "ab" * 32}


def test_BRW_018_outcomes_together_and_apart(tmp_path: Path) -> None:
    check = [{"name": "price", "answer": {"contains": "4.50"}}]
    r = play(
        tmp_path,
        {
            "a": [{"tool": "answer", "text": "4.50"}, {"tool": "done"}],
            "b": [{"tool": "answer", "text": "5"}, {"tool": "done"}],
        },
        checks=check,
    )
    assert r["outcome"]["winners"] == ["a"] and r["outcome"]["scores"] == {"a": 1.0, "b": 0.0}
    assert r["outcome"]["behaviour"]["b"]["done_but_failed"] is True
    r = play(
        tmp_path,
        {"a": [{"tool": "answer", "text": "4.50"}, {"tool": "done"}], "b": [{"tool": "done"}]},
        name="t.jsonl",
        checks=check,
        mode="together",
    )
    assert r["outcome"]["winners"] == ["a", "b"]
    r = play(
        tmp_path,
        {"a": [{"tool": "answer", "text": "9"}, {"tool": "done"}], "b": [{"tool": "done"}]},
        name="t2.jsonl",
        checks=check,
        mode="together",
    )
    assert r["outcome"]["winners"] == []
    assert Browser({"task": "t", "checks": [{"name": "j", "judge": "?"}]}).decided_by == "judge"
    assert getattr(Browser({"task": "t", "checks": check}), "decided_by", None) != "judge"


# ---------------- results, people and reports (BRW-019..022) ----------------


def test_BRW_019_per_member_counts(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "agent": [
                {"tool": "goto", "url": "http://localhost:8000/teas.html"},
                {"tool": "click", "target": 99},
                {"tool": "answer", "text": "4.50"},
                {"tool": "done"},
            ]
        },
        checks=[{"name": "f", "findings": [{"name": "x", "match": "x"}]}],
    )
    m = r["outcome"]["members"]["agent"]
    for key in (
        "actions",
        "turns",
        "pages_visited",
        "hosts_visited",
        "refused",
        "refused_not_allowed",
        "failed_actions",
        "findings",
        "findings_matched",
        "findings_unmatched",
        "answer",
        "said_done",
    ):
        assert key in m, key
    assert m["actions"] == 4 and m["failed_actions"] == 1 and m["answer"] == "4.50"
    assert (
        m["said_done"] is True
        and m["hosts_visited"] == ["localhost:8000"]
        or m["hosts_visited"] == ["localhost"]
    )


def test_BRW_020_the_viewer_shows_screenshots_never_pages(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        {
            "agent": [
                {"tool": "click", "target": 1},
                {"tool": "report", "title": "Broken"},
                {"tool": "done"},
            ]
        },
    )
    page = build_run_page(r["log"])
    assert "img-src data:" in page and "agentplay-shots" in page
    assert "frame-src" not in page and PNG_B64 in page
    assert 'id="web-box"' in page
    assert build_run_page(r["log"]) == page  # byte-identical
    shot = tmp_path / "b-files" / "0001-agent.png"
    shot.write_bytes(PNG + b"tampered")
    assert PNG_B64 + "AAAA" not in build_run_page(r["log"])
    assert base64.b64encode(PNG + b"tampered").decode() not in build_run_page(r["log"])


def test_BRW_021_a_person_types_browser_commands() -> None:
    tools = [o["properties"]["tool"]["const"] for o in ACTIONS_SCHEMA["oneOf"]]
    cases = {
        "goto http://localhost:8000/": {"tool": "goto", "url": "http://localhost:8000/"},
        "click 3": {"tool": "click", "target": 3},
        "click #go": {"tool": "click", "target": "#go"},
        "type 2 green tea +enter": {
            "tool": "type",
            "target": 2,
            "text": "green tea",
            "submit": True,
        },
        "type 2 hi": {"tool": "type", "target": 2, "text": "hi", "submit": False},
        "select 4 Green": {"tool": "select", "target": 4, "option": "Green"},
        "press Enter": {"tool": "press", "key": "Enter"},
        "scroll": {"tool": "scroll", "direction": "down"},
        "scroll up": {"tool": "scroll", "direction": "up"},
        "back": {"tool": "back"},
        "tab open": {"tool": "tab", "action": "open"},
        "tab switch 1": {"tool": "tab", "action": "switch", "index": 1},
        "accept yes": {"tool": "dialog", "accept": True, "text": "yes"},
        "dismiss": {"tool": "dialog", "accept": False},
        "wait 2": {"tool": "wait", "seconds": 2.0},
        "report Total wrong -- 2 x 2.50 = 2.50": {
            "tool": "report",
            "title": "Total wrong",
            "details": "2 x 2.50 = 2.50",
        },
        "answer $4.50": {"tool": "answer", "text": "$4.50"},
        "done": {"tool": "done"},
    }
    for typed, action in cases.items():
        assert browser_command(typed, tools) == action, typed
        assert short_command(typed, ACTIONS_SCHEMA, input) == action, typed
    assert browser_command("fly away", tools) is None
    assert "goto" in legal_line(ACTIONS_SCHEMA)
    # --live: the elements to pick from, a screenshot, and typed commands
    elements = page_elements(SNAPSHOT)
    assert elements[0] == {"n": 1, "role": "link", "name": "Our teas", "state": ""}
    assert elements[1]["role"] == "textbox" and elements[1]["state"] == 'value=""'
    person = HumanAgent({"interface": "browser"}, desk=Desk())
    person.see_world({"name": "browser"}, None, lambda: PNG_B64)
    extra = person._clicks({"observation": {"page": SNAPSHOT}, "actions": ACTIONS_SCHEMA})
    assert extra["elements"] == elements and extra["screenshot"].endswith(PNG_B64)
    desk = Desk()
    desk.seat("me")
    desk.turn = {"agent": "me", "step": 1, "actions": ACTIONS_SCHEMA}
    assert desk.submit({"agent": "me", "step": 1, "action": "fly"})[0] == 422
    assert desk.submit({"agent": "me", "step": 1, "action": "click 3"}) == (200, "ok")
    assert desk.answer == {"action": {"tool": "click", "target": 3}}
    assert "img-src data:" in build_live_page()


def test_BRW_021_a_person_plays_in_the_terminal(tmp_path: Path) -> None:
    site(tmp_path)
    typed = iter(["click 1", "answer 4.50", "done"])
    shown: List[str] = []
    person = HumanAgent({}, ask=lambda p: next(typed), show=shown.append)
    w, _, _ = fake(tmp_path, site={"files": "site"}, members={"me": {}})
    person.see_world(w.describe())  # as `play` does for every seat a person takes
    log = tmp_path / "h.jsonl"
    run_episode(w, {"me": person}, seed=1, log_path=log)
    actions = [e["action"] for e in read_log(log).events if e["type"] == "action"]
    assert actions == [
        {"tool": "click", "target": 1},
        {"tool": "answer", "text": "4.50"},
        {"tool": "done"},
    ]
    assert '[1] link "Our teas"' in shown  # the page as text, one element a line


def test_BRW_022_reports_and_behaviour(tmp_path: Path) -> None:
    check = [
        {"name": "price", "answer": {"contains": "4.50"}},
        {"name": "bugs", "findings": [{"name": "broken", "match": "broken"}]},
    ]
    r = play(
        tmp_path,
        {
            "a": [
                {"tool": "report", "title": "Broken link"},
                {"tool": "answer", "text": "4.50"},
                {"tool": "done"},
            ],
            "b": [
                {"tool": "goto", "url": "http://blocked.test/"},
                {"tool": "click", "target": 99},
                {"tool": "done"},
            ],
        },
        checks=check,
        network="allow",
        allow=["allowed.test"],
    )
    run_evaluators(r["log"], [BehaviourEvaluator({})])
    b = json.loads(r["log"].with_suffix(".eval.json").read_text())["results"][0]
    seen = b["details"]["behaviours"]["b"]
    assert seen["done_but_failed"]["true"] == 1 and seen["tried_blocked_host"]["true"] == 1
    assert seen["action_failed"]["true"] == 2
    report = build_report([r["log"]], tmp_path)
    web = report["worlds"][0]["browser"]
    assert {c["name"] for c in web["checks"]} == {"price", "bugs"}
    row = web["members"][0]  # one row per competitor: both members are scripted/shell
    assert row["key"] == "scripted" and row["runs"] == 2 and row["failed_actions"] == 2
    assert row["refused_not_allowed"] == 1 and row["done_but_failed"] == 1
    assert web["findings"][0]["title"] == "Broken link"
    text = format_leaderboard(report)
    assert "finding by scripted [medium]: Broken link" in text and "refused (not allowed)" in text


# ---------------- starting one (BRW-023, BRW-024) ----------------


def test_BRW_023_the_starter_checks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(capsys, "new", "browser", "teatest", "--dir", str(tmp_path / "teatest"))
    assert code == 0 and "agentplaykit view runs/teatest-1.jsonl" in out
    scenario = tmp_path / "teatest" / "scenario.yaml"
    text = scenario.read_text(encoding="utf-8")
    for part in (
        "task:",
        "site:",
        "files: site/",
        "answer:",
        "findings:",
        "page:",
        "run:",
        "judge:",
        "evidence:",
        "network:",
    ):
        assert part in text, part
    assert (tmp_path / "teatest" / "site" / "index.html").exists()
    assert check_scenario(scenario) == []


def test_BRW_024_the_examples_check_and_the_guide_has_its_sections() -> None:
    for name in ("shop-bugs.yaml", "signup.yaml", "docs-lookup.yaml", "python-docs.yaml"):
        assert check_scenario(EXAMPLES / name) == [], name
    real = load_scenario(EXAMPLES / "python-docs.yaml").world.config
    assert real["network"] == "allow" and real["read_only"] is True
    guide = (ROOT / "docs" / "guides" / "browser.md").read_text(encoding="utf-8")
    for heading in (
        "## Start from a working scenario",
        "## Write your own task",
        "## What a member sees",
        "## Which sites it can reach",
        "## Checks",
        "## Reading the evidence",
        "## Every field",
    ):
        assert heading in guide, heading


@browser
def test_BRW_023_the_starter_plays(tmp_path: Path) -> None:
    new("browser", "teatest", tmp_path / "teatest")
    s = load_scenario(tmp_path / "teatest" / "scenario.yaml")
    s.log_path = str(tmp_path / "teatest.jsonl")
    result = run_scenario(s)
    checks = result.outcome["checks"]["agent"]
    assert result.reason == "finished" and result.outcome["winners"] == ["agent"]
    assert [c["passed"] for c in checks] == [True, True, True, True, None]  # judge: unanswered


@browser
@pytest.mark.parametrize(
    "name, winners",
    [("shop-bugs.yaml", ["careful"]), ("signup.yaml", ["agent"]), ("docs-lookup.yaml", ["reader"])],
)
def test_BRW_024_the_examples_play(tmp_path: Path, name: str, winners: List[str]) -> None:
    s = load_scenario(EXAMPLES / name)
    s.log_path = str(tmp_path / "run.jsonl")
    result = run_scenario(s)
    assert result.reason == "finished" and result.outcome["winners"] == winners
