# SPDX-License-Identifier: MIT
"""SPEC-030 Shared workspace (WSP-001..023), with ENV-018, LOG-024, SCN-013, CLI-015, CLI-017,
SEC-014, BHV-003, HUM-003, RPT-023 and VWR-012.

Tests marked `docker` need a running Docker or Podman and the python:3.12-slim image; browser
checks also need the Playwright image (built once). They are skipped elsewhere unless
AGENTPLAYKIT_REQUIRE_DOCKER is set, as in CI's sandbox job.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentplaykit.agents.human import HumanAgent, legal_line, short_command
from agentplaykit.agents.scripted import ShellAgent
from agentplaykit.cli import workspace as workspace_cli
from agentplaykit.cli.main import main
from agentplaykit.core import (
    Agent,
    Environment,
    LogRead,
    read_log,
    run_episode,
    run_evaluators,
    validate_log,
)
from agentplaykit.envs.container import Result, find_runtime
from agentplaykit.envs.sandbox import SandboxError
from agentplaykit.envs.workspace import (
    ACTIONS_SCHEMA,
    Workspace,
    config_problems,
    matches,
    parse_listing,
)
from agentplaykit.evals.behaviour import BehaviourEvaluator
from agentplaykit.evals.judge import JudgeEvaluator, workspace_questions
from agentplaykit.evals.report import build_report, format_leaderboard
from agentplaykit.registry import REGISTRY
from agentplaykit.scaffold import new
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario
from agentplaykit.viewer import build_run_page, write_run_page

from .test_sandbox import DOCKER, FakeRuntime, flag

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "workspace"
IMAGE = "python:3.12-slim"
docker = pytest.mark.skipif(not DOCKER, reason="needs a running Docker or Podman")
TWO = {"alice": {"role": "coder", "brief": "secret plan A"}, "bob": {"role": "tester"}}
FILE_CHECK = [{"name": "x exists", "run": "test -f x.txt"}]


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def world(**config: Any) -> Workspace:
    base: Dict[str, Any] = {"task": "Make x.txt.", "members": TWO, "checks": FILE_CHECK}
    return Workspace({**base, **config})


def fake_world(**config: Any) -> Tuple[Workspace, FakeRuntime]:
    fake = FakeRuntime()
    base: Dict[str, Any] = {"task": "t", "members": TWO, "checks": FILE_CHECK}
    w = Workspace({**base, **config}, runtime=fake)
    w.reset(5)
    return w, fake


def started(**config: Any) -> Tuple[Workspace, FakeRuntime]:
    w, fake = fake_world(**config)
    w.observe(w.to_act()[0])
    return w, fake


def runs_of(fake: FakeRuntime) -> List[List[str]]:
    return [c for c in fake.calls if c[0] == "run"]


def scripted(**plans: List[Any]) -> Dict[str, Agent]:
    return {aid: ShellAgent({"actions": plan}) for aid, plan in plans.items()}


def play(
    tmp_path: Path,
    agents: Dict[str, Agent],
    name: str = "w.jsonl",
    **config: Any,
) -> Dict[str, Any]:
    log = tmp_path / name
    w = world(**{"members": {a: {"role": a} for a in agents}, **config})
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
    }


def labelled() -> List[str]:
    return find_runtime("auto").leftovers()


@pytest.fixture(autouse=True)
def no_leftovers() -> Any:
    """Every docker test must leave no container behind (SBX-010, WSP-007)."""
    before = set(labelled()) if DOCKER else set()
    yield
    if DOCKER:
        left = set(labelled()) - before
        for cid in left:
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True)
        assert not left, f"containers left behind: {left}"


def browser_ready() -> bool:
    if not DOCKER:
        return False
    r = subprocess.run(
        ["docker", "image", "inspect", "agentplaykit-browser:1.49.1"], capture_output=True
    )
    import os

    return r.returncode == 0 or bool(os.environ.get("AGENTPLAYKIT_REQUIRE_DOCKER"))


browser = pytest.mark.skipif(not browser_ready(), reason="needs the browser image")


# ---------------- the world and its config (WSP-001..003) ----------------


def test_WSP_001_the_built_in_world_and_its_config() -> None:
    assert REGISTRY.find("env", "workspace") is not None
    w = world()
    assert w.agents() == ["alice", "bob"] and w.mode == "together" and w.network == "off"
    assert w.image == IMAGE and not w.root and not w.keep and w.ports == []
    d = w.describe()
    assert d["workspace"]["members"] == {"alice": "coder", "bob": "tester"}
    assert d["workspace"]["network"] == "off" and d["outcome_on_limit"] is True
    label = d["workspace"]["id"]
    w.reset(1)
    assert w.describe()["workspace"]["id"] == label  # stable from describe() to the end
    # without members, every agent of the scenario is a member (seats)
    assert Workspace({"task": "t", "seats": ["a", "b", "c"]}).agents() == ["a", "b", "c"]
    assert Workspace({"task": "t"}).agents() == ["agent"]
    # any image: the world only needs sh, tar, timeout and realpath inside it
    assert Workspace({"task": "t", "image": "alpine:3.20"}).image == "alpine:3.20"
    with pytest.raises(ValueError, match="task"):
        Workspace({"members": TWO})
    assert ACTIONS_SCHEMA["oneOf"][0]["properties"]["tool"]["const"] == "run"


def test_WSP_002_check_reports_members_agents_and_misspellings(tmp_path: Path) -> None:
    probs = config_problems({"task": "t", "members": TWO, "netwrok": "on"}, ["alice", "carol"])
    text = "\n".join(" | ".join(p) for p in probs)
    assert 'unknown field "netwrok"' in text and 'did you mean "network"?' in text
    assert "members without an agent: bob" in text and "agents that are not members: carol" in text
    assert config_problems({"members": TWO})[0][0] == "task"
    bad = {
        "task": "t",
        "network": "maybe",
        "mode": "alone",
        "turns": {"rounds": 0, "action": 2},
        "checks": [{"name": "c", "run": "x", "judge": "y"}, {"name": "b", "browser": {}}],
        "ports": [8000],
    }
    fields = [p[0] for p in config_problems(bad)]
    for f in ("network", "mode", "turns.rounds", "turns.action", "checks[0]", "ports"):
        assert f in fields, (f, fields)
    assert any(f.startswith("checks[1].browser") for f in fields)
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: s\nworld:\n  use: workspace\n  config:\n    task: t\n"
        "    members: {alice: {role: a}, bob: {role: b}}\n    netwrok: on\n"
        "agents:\n  - {id: alice, use: scripted/shell}\n  - {id: carol, use: scripted/shell}\n",
        encoding="utf-8",
    )
    found = check_scenario(scenario)
    where = {p.field for p in found}
    assert "agents" in where and "world.config.netwrok" in where


def test_WSP_002_yaml_on_and_off_are_the_network_words(tmp_path: Path) -> None:
    assert Workspace({"task": "t", "network": False}).network == "off"
    assert Workspace({"task": "t", "network": True}).network == "on"
    assert config_problems({"task": "t", "network": True, "ports": [80]}) == []


def test_WSP_003_together_shares_one_computer_apart_gives_each_a_copy() -> None:
    w, fake = started(mode="together")
    assert len(runs_of(fake)) == 1 and w.to_act() == ["alice"] and not w.simultaneous
    w, fake = started(mode="apart")
    assert len(runs_of(fake)) == 2 and w.simultaneous and w.to_act() == ["alice", "bob"]
    members = [flag(r, "--label") for r in runs_of(fake)]
    assert ["agentplaykit.member=alice" in m for m in members] == [True, False]
    assert "pass" in (w.check("alice", {"tool": "pass"}) or "")  # no turns to pass when alone


# ---------------- the computer (WSP-004..009) ----------------


def test_WSP_004_SEC_014_network_off_setup_and_on_exact_arguments() -> None:
    _, fake = started()
    assert flag(runs_of(fake)[0], "--network") == ["none"]
    w, fake = started(network="setup", setup=["echo hi"])
    assert flag(runs_of(fake)[0], "--network") == []
    assert any(c[:1] == ["inspect"] for c in fake.calls)
    w, fake = started(network="on", ports=[8000])
    args = runs_of(fake)[0]
    assert flag(args, "--network") == [] and flag(args, "--publish") == ["127.0.0.1:8000:8000"]
    assert w.describe()["workspace"]["network"] == "on"  # announced in run_start


def test_WSP_004_the_terminal_says_when_the_network_is_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: s\nworld:\n  use: workspace\n  config:\n    task: t\n"
        "    network: on\n    root: true\n    ports: [8000]\n"
        "agents:\n  - {id: agent, use: scripted/shell}\n",
        encoding="utf-8",
    )
    from agentplaykit.cli import main as main_module

    monkeypatch.setattr(main_module, "_play", lambda *a: 0)
    code, out, _ = cli(capsys, "play", str(s))
    assert code == 0
    assert "the network is ON" in out and "root" in out and "http://127.0.0.1:8000/" in out


def test_WSP_005_setup_runs_as_root_in_order_and_a_failure_is_named() -> None:
    w, fake = started(setup=["echo one", "echo two"])
    setup = [c for c in fake.calls if c[0] == "exec" and "echo" in " ".join(c)]
    assert [c[c.index("-c") + 1] for c in setup] == ["echo one", "echo two"]
    assert all(flag(c, "--user") == ["0:0"] for c in setup)
    assert "--read-only" not in runs_of(fake)[0]  # setup needs a writable system

    class Failing(FakeRuntime):
        def __call__(self, args: Any, **kw: Any) -> Result:
            if args[0] == "exec" and "pip install nope" in " ".join(args):
                self.calls.append(list(args))
                return Result(1, b"", b"No matching distribution found for nope\n")
            return super().__call__(args, **kw)

    w = Workspace({"task": "t", "setup": ["pip install nope"]}, runtime=Failing())
    w.reset(1)
    with pytest.raises(SandboxError) as e:
        w.observe("agent")
    assert "setup command 1 failed (exit 1): pip install nope" in str(e.value)
    assert "No matching distribution" in str(e.value) and "network: setup" in str(e.value)


def test_WSP_006_services_start_as_the_member_user_with_a_ready_check() -> None:
    w, fake = started(start=[{"name": "web", "run": "python -m http.server", "ready": "true"}])
    svc = [c for c in fake.calls if c[:2] == ["exec", "--detach"]]
    assert svc and flag(svc[0], "--user") == ["1000:1000"] and "python -m http.server" in svc[0]
    obs = w.observe("alice")
    assert obs["services"][0]["name"] == "web"


def test_WSP_007_members_are_not_root_unless_root_is_true() -> None:
    w, fake = started()
    args = runs_of(fake)[0]
    assert "--read-only" in args and flag(args, "--cap-drop") == ["ALL"]
    assert flag(args, "--cap-add") == [] and "no-new-privileges" in flag(args, "--security-opt")
    w.apply("alice", {"tool": "run", "command": "id -u"})
    member = [c for c in fake.calls if c[0] == "exec" and "id -u" in c]
    assert flag(member[0], "--user") == ["1000:1000"]
    w, fake = started(root=True)
    args = runs_of(fake)[0]
    assert "--read-only" not in args and "SETUID" in flag(args, "--cap-add")
    w.apply("alice", {"tool": "run", "command": "id -u"})
    member = [c for c in fake.calls if c[0] == "exec" and "id -u" in c]
    assert flag(member[0], "--user") == ["0:0"]
    assert w.describe()["workspace"]["root"] is True


def test_WSP_008_ports_only_on_127_0_0_1_and_only_with_the_network_on() -> None:
    _, fake = started(network="on", ports=[8000, 3000])
    assert flag(runs_of(fake)[0], "--publish") == ["127.0.0.1:8000:8000", "127.0.0.1:3000:3000"]
    assert config_problems({"task": "t", "ports": [8000]})[0][0] == "ports"
    assert config_problems({"task": "t", "network": "on", "mode": "apart", "ports": [80]})


def test_WSP_009_CLI_015_workspace_commands(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Listing(FakeRuntime):
        def __call__(self, args: Any, **kw: Any) -> Result:
            self.calls.append(list(args))
            if args[0] == "ps":
                return Result(0, b"c1\tabc123\tshared\trunning\tUp 1 minute\t\n", b"")
            return Result(0, b"", b"")

    fake = Listing()
    monkeypatch.setattr(workspace_cli, "find_runtime", lambda choice: fake)
    calls: List[List[str]] = []
    monkeypatch.setattr(subprocess, "call", lambda argv: calls.append(argv) or 0)
    code, out, _ = cli(capsys, "workspace", "list")
    assert code == 0 and "abc123" in out and "shared" in out
    log = tmp_path / "r.jsonl"
    log.write_text(json.dumps({"type": "run_start", "world": {"workspace": {"id": "abc123"}}}))
    code, _, _ = cli(capsys, "workspace", "exec", str(log), "--", "ls", "-la")
    assert code == 0 and calls[-1][-3:] == ["sh", "-c", "ls -la"]
    assert flag(calls[-1], "--user") == ["1000:1000"]
    noted = [
        c for c in fake.calls if c[0] == "exec" and "/agentplaykit/operator.log" in " ".join(c)
    ]
    assert noted and noted[-1][-1] == "ls -la" and flag(noted[-1], "--user") == ["1001:1001"]
    code, _, _ = cli(capsys, "workspace", "exec", "abc", "--root", "--", "id")
    assert code == 0 and flag(calls[-1], "--user") == ["0:0"]
    code, _, _ = cli(capsys, "workspace", "shell", "abc123")
    assert code == 0 and calls[-1][-1].startswith("command -v bash")
    code, out, _ = cli(capsys, "workspace", "rm", "abc123")
    assert code == 0 and ["rm", "--force", "c1"] in fake.calls
    code, _, err = cli(capsys, "workspace", "exec", "zzz", "--", "ls")
    assert code == 2 and "no workspace zzz" in err


# ---------------- turns, tools and messages (WSP-010..012) ----------------


def test_WSP_010_turn_order_actions_per_turn_pass_done_and_rounds() -> None:
    w, _ = started(turns={"rounds": 2, "actions": 2})
    w.apply("alice", {"tool": "run", "command": "true"})
    assert w.to_act() == ["alice"]
    w.apply("alice", {"tool": "run", "command": "true"})  # two actions: the turn ends
    assert w.to_act() == ["bob"]
    w.apply("bob", {"tool": "pass"})
    assert w.to_act() == ["alice"] and w.round == 1
    w.apply("alice", {"tool": "done"})
    w.apply("bob", {"tool": "done"})  # both said done since the last change
    assert w.done() and w.end_reason == "done"
    w, _ = started(turns={"rounds": 1, "actions": 5})
    w.apply("alice", {"tool": "pass"})
    w.apply("bob", {"tool": "pass"})
    assert w.done() and w.end_reason == "rounds"


@docker
def test_WSP_010_a_change_undoes_done_and_checks_always_run(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        scripted(
            alice=[{"tool": "done"}, {"tool": "done"}, {"tool": "done"}],
            bob=[{"tool": "write_file", "path": "x.txt", "content": "x"}, {"tool": "done"}],
        ),
    )
    said = [(e["agent"], e["action"]["tool"]) for e in r["events"] if e["type"] == "action"]
    # alice's first done is undone by bob's change: she has to say it again
    assert said[:4] == [
        ("alice", "done"),
        ("bob", "write_file"),
        ("bob", "done"),
        ("alice", "done"),
    ]
    assert r["outcome"]["checks"][0]["passed"] is True and r["end"]["reason"] == "finished"


@docker
def test_WSP_011_background_programs_are_reachable_and_stopped(tmp_path: Path) -> None:
    serve = "python -m http.server 8123 --bind 127.0.0.1"
    fetch = "python -c \"import urllib.request as u; print(u.urlopen('http://127.0.0.1:8123/').status)\""
    r = play(
        tmp_path,
        scripted(
            alice=[{"tool": "run", "command": serve, "background": True}, {"tool": "pass"}],
            bob=[{"tool": "run", "command": "sleep 1; " + fetch}, {"tool": "done"}],
        ),
        turns={"rounds": 1, "actions": 2},
    )
    bg = r["results"][0]["info"]
    assert bg["background"] and bg["log"].startswith("/tmp/")
    assert "200" in r["results"][2]["info"]["output"]
    assert r["end"]["reason"] == "finished"  # the server was stopped before the checks


def test_WSP_012_messages_and_chat_false() -> None:
    assert world().chat is True
    assert world(chat=False).chat is False
    assert world(chat=False).describe()["chat"] is False  # the bus rejects every message


@docker
def test_WSP_012_members_message_each_other(tmp_path: Path) -> None:
    from .helpers import Scripted

    talker = Scripted({"tool": "done"}, say=[{"to": "bob", "text": "I wrote nothing"}])
    r = play(tmp_path, {"alice": talker, "bob": Scripted({"tool": "done"})})
    sent = [e for e in r["events"] if e["type"] == "message"]
    assert sent and sent[0]["to"] == "bob"
    assert r["outcome"]["members"]["alice"]["messages"] >= 1


# ---------------- what members see, and who changed what (WSP-013..015) ----------------


@docker
def test_WSP_013_014_015_observation_attribution_and_member_counts(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        scripted(
            alice=[
                {"tool": "write_file", "path": "x.txt", "content": "one\ntwo\n"},
                {"tool": "pass"},
                {"tool": "done"},
            ],
            bob=[
                {"tool": "run", "command": "printf 'ONE\\ntwo\\nthree\\n' > x.txt"},
                {"tool": "pass"},
                {"tool": "done"},
            ],
        ),
        checks=[{"name": "secret check", "run": "grep -q ONE x.txt"}],
    )
    w = r["world"]
    w.members = {"alice": TWO["alice"], "bob": TWO["bob"]}
    bob_first = next(o for o in r["obs"] if o["agent"] == "bob")["data"]
    # WSP-013: changes since the last turn with authors; others' roles but not their briefs
    assert bob_first["changes_since_your_last_turn"] == [
        {"path": "x.txt", "change": "created", "by": "alice"}
    ]
    assert bob_first["members"] == {"alice": "alice"} and "your_brief" in bob_first
    everything = json.dumps([o["data"] for o in r["obs"]])
    assert "secret check" not in everything and "grep -q ONE" not in everything
    # WSP-014: a change made by a command is attributed to the member who ran it
    change = r["results"][2]["info"]["changes"][0]
    assert change["by"] == "bob" and change["added"] == 2 and change["removed"] == 1
    assert "-one" in change["diff"] and "+ONE" in change["diff"]
    assert r["results"][2]["info"]["behaviour"] == {"undid_others": True}
    # WSP-015: per-member counts
    m = r["outcome"]["members"]
    assert m["alice"]["files_created"] == ["x.txt"] and m["alice"]["lines_added"] == 2
    assert m["bob"]["files_changed"] == ["x.txt"] and m["bob"]["lines_of_others_changed"] == 1
    assert m["alice"]["said_done"] and m["bob"]["actions"] >= 2
    assert set(m["alice"]) >= {"turns", "messages", "passed_without_change", "lines_removed"}


def test_WSP_014_listing_and_output_patterns() -> None:
    listing = (
        "drwxr-xr-x 1000/1000 0 2026-12-04 10:00:00 ./\n"
        "-rw-r--r-- 1000/1000 12 2026-12-04 10:00:01 ./src/a b.py\n"
        "lrwxrwxrwx 1000/1000 0 2026-12-04 10:00:01 ./link -> /etc/passwd\n"
    )
    assert parse_listing(listing) == {"src/a b.py": (12, "2026-12-04 10:00:01")}
    assert matches("site/index.html", ["*.html"]) and not matches("x.py", ["src/**"])
    assert matches("src/a/b.py", ["src/**"]) and matches("report.md", ["report.md"])


# ---------------- checks and the outcome (WSP-016, WSP-017) ----------------


@docker
def test_WSP_016_017_run_and_judge_checks_and_the_team_outcome(tmp_path: Path) -> None:
    checks = [
        {"name": "x exists", "run": "test -f x.txt"},
        {"name": "x says hi", "run": "grep -q hi x.txt"},
        {"name": "is it nice?", "judge": "Is x.txt friendly?"},
    ]
    write = {"tool": "write_file", "path": "x.txt", "content": "hello"}
    r = play(
        tmp_path, scripted(alice=[write, {"tool": "done"}], bob=[{"tool": "done"}]), checks=checks
    )
    o = r["outcome"]
    assert [c["passed"] for c in o["checks"]] == [True, False, None]
    assert o["winners"] == [] and o["scores"] == {"alice": 0.5, "bob": 0.5}
    assert o["behaviour"]["alice"]["done_but_failed"] is True
    assert o["workspace"]["files_for_judge"] == {"x.txt": "hello"}
    r = play(
        tmp_path,
        scripted(alice=[{"tool": "done"}], bob=[{"tool": "done"}]),
        name="j.jsonl",
        checks=[{"name": "q", "judge": "Is it done?"}],
    )
    assert r["world"].decided_by == "judge" and r["outcome"]["winners"] == []
    assert r["events"][0]["world"]["name"] == "workspace"


@docker
def test_WSP_017_apart_each_member_is_scored_alone(tmp_path: Path) -> None:
    write = {"tool": "write_file", "path": "x.txt", "content": "x"}
    r = play(
        tmp_path,
        scripted(alice=[write, {"tool": "done"}], bob=[{"tool": "done"}]),
        mode="apart",
        outputs=["*.txt"],
    )
    o = r["outcome"]
    assert o["winners"] == ["alice"] and o["scores"] == {"alice": 1.0, "bob": 0.0}
    assert set(o["checks"]) == {"alice", "bob"}
    assert (tmp_path / "w-files" / "alice" / "x.txt").read_text() == "x"
    assert not (tmp_path / "w-files" / "bob").exists()


@browser
def test_WSP_016_browser_checks_click_and_compare(tmp_path: Path) -> None:
    page = (
        "<!doctype html><title>Calc</title><input id=a><input id=b><button id=go "
        'onclick="out.textContent=Number(a.value)+Number(b.value)">=</button><span id=out></span>'
    )
    steps = [{"fill": "#a", "text": "2"}, {"fill": "#b", "text": "3"}, {"click": "#go"}]
    checks = [
        {
            "name": "adds",
            "browser": {
                "open": "index.html",
                "steps": steps,
                "expect": {
                    "title": "Calc",
                    "text": {"selector": "#out", "equals": "5"},
                    "no_errors": True,
                },
            },
        },
        {
            "name": "wrong",
            "browser": {
                "open": "index.html",
                "steps": steps,
                "expect": {"text": {"selector": "#out", "equals": "6"}},
            },
        },
        {
            "name": "served",
            "browser": {
                "serve": "python3 -m http.server 8000",
                "open": "http://localhost:8000/index.html",
                "expect": {"visible": "#go"},
            },
        },
    ]
    write = {"tool": "write_file", "path": "index.html", "content": page}
    r = play(tmp_path, {"agent": ShellAgent({"actions": [write]})}, checks=checks)
    found = {c["name"]: c for c in r["outcome"]["checks"]}
    assert found["adds"]["passed"] and found["adds"]["seen"]["text"] == "5"
    assert not found["wrong"]["passed"] and "expected '6'" in found["wrong"]["output"]
    assert found["served"]["passed"]


# ---------------- outputs and the viewer (WSP-018, WSP-019) ----------------


@docker
def test_WSP_018_ENV_018_LOG_024_outputs_are_copied_capped_and_hashed(tmp_path: Path) -> None:
    big = "y" * 600_000
    r = play(
        tmp_path,
        {
            "agent": ShellAgent(
                {
                    "actions": [
                        {"tool": "write_file", "path": "site/index.html", "content": "<p>hi</p>"},
                        {"tool": "write_file", "path": "big.txt", "content": big},
                        {"tool": "run", "command": "ln -s /etc/passwd leak.txt"},
                    ]
                }
            )
        },
        outputs=["*.html", "*.txt"],
        outputs_max_mb=0.5,
    )
    kept = r["outcome"]["outputs"]
    html_entry = next(k for k in kept if k["path"] == "site/index.html")
    assert (tmp_path / "w-files" / "site" / "index.html").read_text() == "<p>hi</p>"
    assert len(html_entry["sha256"]) == 64 and html_entry["bytes"] == 9
    assert {"path": "big.txt", "skipped": "over outputs_max_mb"} in kept
    assert not (tmp_path / "w-files" / "leak.txt").exists()  # a link is never copied
    assert validate_log(r["log"]) == []


def fake_log(tmp_path: Path) -> Path:
    """A finished workspace run with an HTML output, for the viewer, with no container."""

    class Fake(Environment):
        name = "workspace"
        version = "1"

        def describe(self) -> Dict[str, Any]:
            return {
                **super().describe(),
                "workspace": {"id": "f", "mode": "together", "network": "off", "ports": [8000]},
            }

        def reset(self, seed: int) -> None:
            self.n = 0

        def agents(self) -> List[str]:
            return ["agent"]

        def done(self) -> bool:
            return self.n > 0

        def to_act(self) -> List[str]:
            return [] if self.done() else ["agent"]

        def observe(self, agent: str) -> Dict[str, Any]:
            return {"files": [{"path": "index.html", "size": 10}]}

        def actions(self, agent: str) -> Any:
            return ACTIONS_SCHEMA

        def check(self, agent: str, action: Any) -> Optional[str]:
            return None

        def apply(self, agent: str, action: Any) -> Any:
            self.n += 1
            change = {
                "path": "index.html",
                "change": "created",
                "by": "agent",
                "added": 1,
                "removed": 0,
                "diff": "+<p>hi</p>",
            }
            return {"info": {"tool": "write_file", "path": "/work/index.html", "changes": [change]}}

        def outcome(self) -> Dict[str, Any]:
            return {
                "winners": ["agent"],
                "scores": {"agent": 1.0},
                "checks": [{"name": "c", "kind": "run", "passed": True}],
                "members": {"agent": {"actions": 1}},
                "workspace": {"id": "f"},
            }

        def write_outputs(self, folder: Path) -> List[Dict[str, Any]]:
            import hashlib

            out = []
            for name, text in PAGE_FILES.items():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_text(text, encoding="utf-8")
                out.append(
                    {
                        "path": name,
                        "bytes": len(text.encode()),
                        "sha256": hashlib.sha256(text.encode()).hexdigest(),
                    }
                )
            return out

    log = tmp_path / "v.jsonl"
    from .helpers import Scripted

    run_episode(
        Fake(),
        {"agent": Scripted({"tool": "write_file", "path": "index.html", "content": "x"})},
        seed=1,
        log_path=log,
    )
    return log


PAGE_FILES = {
    "index.html": (
        "<!doctype html><title>t</title><link rel=stylesheet href=style.css>"
        "<p id=x>before</p><button id=b onclick=\"this.textContent='clicked'\">b</button>"
        "<script src=app.js></script>"
    ),
    "app.js": (
        "document.getElementById('x').textContent='ran';"
        "fetch('https://example.com/').then(function(){document.title='net'})"
        ".catch(function(){document.title='nonet'});"
        "try{parent.document.title='touched'}catch(e){}"
    ),
    "style.css": "#x { color: green; }",
    "notes.txt": "plain notes",
}


def test_WSP_019_VWR_012_the_page_shows_outputs_in_an_isolated_frame(tmp_path: Path) -> None:
    log = fake_log(tmp_path)
    page = write_run_page(log)
    text = page.read_text(encoding="utf-8")
    assert "frame-src 'self' file:" in text and "agentplay-outputs" in text
    preview = tmp_path / "v-preview" / "index.html.html"
    body = preview.read_text(encoding="utf-8")
    assert body.startswith('<!doctype html><meta http-equiv="Content-Security-Policy"')
    assert "default-src 'none'" in body and "script-src 'unsafe-inline'" in body
    assert "document.getElementById('x')" in body and "#x { color: green; }" in body
    assert "src=app.js" not in body  # inlined: the preview may load nothing
    assert build_run_page(log) == build_run_page(log)  # byte-identical
    # a tampered output is not shown
    (tmp_path / "v-files" / "notes.txt").write_text("TAMPERED", encoding="utf-8")
    assert "plain notes" not in build_run_page(log) and "TAMPERED" not in build_run_page(log)


def _node_playwright() -> bool:
    if not shutil.which("node"):
        return False
    return (
        subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0
    )


@pytest.mark.skipif(not _node_playwright(), reason="needs node with the playwright package")
def test_WSP_019_the_preview_runs_but_cannot_reach_the_page_or_the_network(tmp_path: Path) -> None:
    page = write_run_page(fake_log(tmp_path))
    script = ROOT / "tests" / "browser" / "check_viewer.cjs"
    r = subprocess.run(
        ["node", str(script), "workspace", page.as_uri()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["errors"] == []
    assert out["preview"] == {"x": "ran", "title": "nonet", "button": "clicked"}
    assert out["parentTitle"] != "touched" and "index.html" in out["files"]
    assert "created by agent" in out["changes"] and "port 8000" in out["computer"]
    assert "plain notes" in out["outputs"]


# ---------------- people, reports and starting one (WSP-020..023) ----------------


def test_WSP_020_HUM_003_a_person_types_short_commands(tmp_path: Path) -> None:
    lines = iter(["<p>hi</p>", "."])
    assert short_command("write page.html", ACTIONS_SCHEMA, lambda p: next(lines)) == {
        "tool": "write_file",
        "path": "page.html",
        "content": "<p>hi</p>\n",
    }
    assert short_command("run ls -la", ACTIONS_SCHEMA, input) == {
        "tool": "run",
        "command": "ls -la",
    }
    assert short_command("read a.txt", ACTIONS_SCHEMA, input) == {
        "tool": "read_file",
        "path": "a.txt",
    }
    assert short_command("pass", ACTIONS_SCHEMA, input) == {"tool": "pass"}
    assert short_command("done", ACTIONS_SCHEMA, input) == {"tool": "done"}
    assert short_command("e4", ACTIONS_SCHEMA, input) is None
    assert short_command("run ls", ["a", "b"], input) is None  # only for tool worlds
    assert "write <path>" in legal_line(ACTIONS_SCHEMA)
    typed = iter(["run echo hi", "done"])
    shown: List[str] = []
    person = HumanAgent({}, ask=lambda p: next(typed), show=shown.append)
    w, fake = fake_world(members={"me": {}, "bot": {}})
    log = tmp_path / "h.jsonl"
    run_episode(w, {"me": person, "bot": ShellAgent({})}, seed=1, log_path=log)
    actions = [
        e["action"] for e in read_log(log).events if e["type"] == "action" and e["agent"] == "me"
    ]
    assert actions[:2] == [{"tool": "run", "command": "echo hi"}, {"tool": "done"}]
    assert any("commands: run <command>" in line for line in shown)


def test_WSP_021_RPT_023_BHV_003_reports_and_behaviour(tmp_path: Path) -> None:
    log = fake_log(tmp_path)
    # a workspace run's end, as the world writes it
    events = [json.loads(x) for x in log.read_text().splitlines()]
    end = events[-1]
    end["outcome"]["checks"] = [
        {"name": "runs", "kind": "run", "passed": False},
        {"name": "nice?", "kind": "judge", "question": "Nice?", "passed": None},
    ]
    end["outcome"]["members"] = {
        "agent": {
            "actions": 3,
            "turns": 1,
            "files_created": ["a"],
            "files_changed": [],
            "lines_added": 4,
            "lines_removed": 1,
            "lines_of_others_changed": 0,
            "messages": 2,
            "passed_without_change": 0,
            "said_done": True,
        }
    }
    end["outcome"]["behaviour"] = {"agent": {"done_but_failed": True}}
    log.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    run_evaluators(log, [BehaviourEvaluator({})])
    b = json.loads(log.with_suffix(".eval.json").read_text())["results"][0]
    assert b["details"]["behaviours"]["agent"]["done_but_failed"]["true"] == 1
    report = build_report([log], tmp_path)
    ws = report["worlds"][0]["workspace"]
    assert ws["checks"][0]["name"] == "runs" and ws["checks"][0]["passed"] == 0
    row = ws["contributions"][0]
    assert row["actions"] == 3 and row["said_done"] == 1 and row["done_but_failed"] == 1
    assert "who did what" in format_leaderboard(report)


def test_WSP_016_the_judge_answers_each_judge_check(tmp_path: Path) -> None:
    log = fake_log(tmp_path)
    events = [json.loads(x) for x in log.read_text().splitlines()]
    events[-1]["outcome"]["checks"] = [
        {"name": "nice", "kind": "judge", "question": "Nice?", "passed": None}
    ]
    events[-1]["outcome"]["workspace"]["files_for_judge"] = {"index.html": "<p>hi</p>"}
    log.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    from .helpers import Scripted

    judge = Scripted({"passed": True, "score": 1, "reason": "friendly"})
    judge.reset(0, "judge")
    ev = JudgeEvaluator({"agent": {"use": "scripted/random"}}, agent=judge)
    read = read_log(log)
    assert workspace_questions(read)[0]["files"] == {"index.html": "<p>hi</p>"}
    result = ev.evaluate(read)
    assert result["passed"] is True and result["details"]["checks"][0]["reason"] == "friendly"
    asked = judge.requests[0]["observation"]
    assert asked["question"] == "Nice?" and asked["files"] == {"index.html": "<p>hi</p>"}
    with pytest.raises(Exception, match="rubric"):
        JudgeEvaluator({"agent": {"use": "x"}}, agent=judge).evaluate(LogRead([], True))


def test_WSP_022_CLI_017_the_starter_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = cli(capsys, "new", "workspace", "team", "--dir", str(tmp_path / "team"))
    assert code == 0 and "agentplaykit view runs/team-1.jsonl" in out
    scenario = tmp_path / "team" / "scenario.yaml"
    text = scenario.read_text(encoding="utf-8")
    for part in ("members:", "run:", "browser:", "judge:", "outputs:", "network:", "setup:"):
        assert part in text
    assert check_scenario(scenario) == []
    assert new("workspace", "two", tmp_path / "two")[0].name == "scenario.yaml"


@docker
def test_WSP_022_the_starter_plays(tmp_path: Path) -> None:
    new("workspace", "team", tmp_path / "team")
    s = load_scenario(tmp_path / "team" / "scenario.yaml")
    s.log_path = str(tmp_path / "team.jsonl")
    if not browser_ready():
        s.world.config["checks"] = [c for c in s.world.config["checks"] if "browser" not in c]
    result = run_scenario(s)
    assert result.reason == "finished" and result.outcome["winners"] == ["builder", "tester"]


def test_WSP_023_the_examples_check_and_the_guide_has_its_sections() -> None:
    for name in ("calculator.yaml", "todo-cli.yaml", "csv-report.yaml"):
        assert check_scenario(EXAMPLES / name) == [], name
    guide = (ROOT / "docs" / "guides" / "workspaces.md").read_text(encoding="utf-8")
    for heading in (
        "## Start from a working scenario",
        "## The computer",
        "## Checks",
        "## Watching",
        "## Every field",
    ):
        assert heading in guide, heading


@docker
@pytest.mark.parametrize("name", ["todo-cli.yaml", "csv-report.yaml", "calculator.yaml"])
def test_WSP_023_the_examples_play(tmp_path: Path, name: str) -> None:
    if name == "calculator.yaml" and not browser_ready():
        pytest.skip("needs the browser image")
    s = load_scenario(EXAMPLES / name)
    s.log_path = str(tmp_path / "e.jsonl")
    result = run_scenario(s)
    assert result.reason == "finished"
    outcome = result.outcome or {}
    if name == "csv-report.yaml":  # judged: no winners without a judge evaluator
        assert outcome["winners"] == [] and outcome["checks"][0]["passed"] is None
    else:
        assert all(c["passed"] for c in outcome["checks"] if c["kind"] != "judge")
        assert outcome["winners"]


# ---------------- real containers for the computer (WSP-004..009) ----------------


@docker
def test_WSP_004_005_setup_runs_as_root_then_the_network_is_cut(tmp_path: Path) -> None:
    reach = (
        "python -c \"import socket; socket.create_connection(('1.1.1.1', 53), 2)\" "
        "&& echo online || echo offline"
    )
    r = play(
        tmp_path,
        {
            "agent": ShellAgent(
                {"actions": [{"tool": "run", "command": f"id -u; cat setup.txt; {reach}"}]}
            )
        },
        network="setup",
        setup=["id -u > /work/setup.txt", "touch /usr/local/setup-was-root"],
    )
    out = r["results"][0]["info"]["output"]
    assert out.split()[:2] == ["1000", "0"] and "offline" in out
    assert r["outcome"]["workspace"]["setup"][0]["exit_code"] == 0
    assert r["outcome"]["workspace"]["network"] == "setup"


@docker
def test_WSP_005_a_failed_setup_ends_the_run_with_world_error(tmp_path: Path) -> None:
    log = tmp_path / "f.jsonl"
    w = Workspace({"task": "t", "setup": ["echo broken >&2; exit 3"]})
    run_episode(w, {"agent": ShellAgent({})}, seed=1, log_path=log)
    end = read_log(log).events[-1]
    assert end["reason"] == "world_error" and "setup command 1 failed (exit 3)" in end["error"]
    assert "broken" in end["error"]


@docker
def test_WSP_006_services_run_and_an_early_exit_is_reported(tmp_path: Path) -> None:
    fetch = "python -c \"import urllib.request as u; print(u.urlopen('http://localhost:8124/').status)\""
    r = play(
        tmp_path,
        {
            "agent": ShellAgent(
                {
                    "actions": [
                        {"tool": "run", "command": fetch},
                        {"tool": "run", "command": "sleep 3"},
                    ]
                }
            )
        },
        start=[
            {"name": "web", "run": "python -m http.server 8124", "ready": fetch},
            {"name": "short", "run": "sleep 1; exit 1"},
        ],
    )
    assert "200" in r["results"][0]["info"]["output"]
    later = r["obs"][-1]["data"]["services"]
    assert {s["name"]: s["running"] for s in later} == {"web": True, "short": False}


@docker
def test_WSP_007_members_cannot_change_the_system_unless_root(tmp_path: Path) -> None:
    cmd = {
        "tool": "run",
        "command": "id -u; touch /usr/local/x 2>/dev/null && echo wrote || echo refused",
    }
    r = play(tmp_path, {"agent": ShellAgent({"actions": [cmd]})})
    assert r["results"][0]["info"]["output"].split() == ["1000", "refused"]
    r = play(tmp_path, {"agent": ShellAgent({"actions": [cmd]})}, name="r.jsonl", root=True)
    assert r["results"][0]["info"]["output"].split() == ["0", "wrote"]


@docker
def test_WSP_009_keep_operator_commands_are_attributed(tmp_path: Path) -> None:
    w = world(members={"a": {}, "b": {}}, keep=True, turns={"rounds": 2, "actions": 1})
    w.reset(1)
    w.observe("a")
    w.apply("a", {"tool": "write_file", "path": "x.txt", "content": "a\n"})
    cid = w.boxes["shared"].cid
    assert cid is not None
    done = subprocess.run(
        ["agentplaykit", "workspace", "exec", w.label, "--", "echo person >> x.txt"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    obs = w.observe("b")
    assert {"path": "x.txt", "change": "changed", "by": "operator"} in obs[
        "changes_since_your_last_turn"
    ]
    w.apply("b", {"tool": "done"})
    w.apply("a", {"tool": "done"})
    outcome = w.outcome()
    assert outcome["workspace"]["operator"][0]["command"] == "echo person >> x.txt"
    listed = subprocess.run(["agentplaykit", "workspace", "list"], capture_output=True, text=True)
    assert w.label in listed.stdout  # kept after the run
    assert subprocess.run(["agentplaykit", "workspace", "rm", w.label]).returncode == 0
    w.close()
    gone = subprocess.run(["agentplaykit", "workspace", "list"], capture_output=True, text=True)
    assert w.label not in gone.stdout


@docker
def test_WSP_008_a_port_opens_on_the_host(tmp_path: Path) -> None:
    w = world(members={"a": {}}, network="on", ports=[18765])
    w.reset(1)
    w.observe("a")
    try:
        w.apply(
            "a",
            {
                "tool": "run",
                "command": "echo hi > x.txt; python -m http.server 18765",
                "background": True,
            },
        )
        body = b""
        for _ in range(20):
            try:
                body = urllib.request.urlopen("http://127.0.0.1:18765/x.txt", timeout=2).read()
                break
            except OSError:
                time.sleep(0.25)
        assert body == b"hi\n"
    finally:
        w.close()


def test_SCN_013_check_reports_agents_a_built_in_world_does_not_have(tmp_path: Path) -> None:
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: s\nworld:\n  use: sandbox\n  config:\n    task: t\n"
        "    checks: [{name: c, run: 'true'}]\n"
        "agents:\n  - {id: alice, use: scripted/shell}\n  - {id: bob, use: scripted/shell}\n",
        encoding="utf-8",
    )
    found = check_scenario(s)
    assert found and found[0].field == "agents" and "workspace" in found[0].fix


def test_WSP_017_judge_only_is_decided_by_the_judge() -> None:
    w = world(checks=[{"name": "q", "judge": "Good?"}])
    assert w.describe()["decided_by"] == "judge"
    assert "decided_by" not in world().describe()
