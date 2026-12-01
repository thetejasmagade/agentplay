# SPDX-License-Identifier: MIT
"""SPEC-014 Sandbox worlds (SBX-001..019), with LOG-024, RUN-021, RUN-022, CLI-015 and SEC-014.

Tests marked `docker` need a running Docker or Podman and the python:3.12-slim image (pulled on
first use); they are skipped elsewhere unless AGENTPLAYKIT_REQUIRE_DOCKER is set.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentplaykit.agents.scripted import ShellAgent
from agentplaykit.cli.main import main
from agentplaykit.core import Agent, Limits, read_log, run_episode, validate_log
from agentplaykit.envs.container import LABEL, Result, Runtime, cut_text, find_runtime
from agentplaykit.envs.sandbox import ACTIONS_SCHEMA, Sandbox
from agentplaykit.registry import Registry
from agentplaykit.scenario import load_scenario, run_scenario

from .helpers import Counter, Raising, Scripted, bad_output

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "agentplaykit"
IMAGE = "python:3.12-slim"
HELLO = "Create a file hello.txt in /work that contains exactly the word hello."
CHECKS = [
    {"name": "file exists", "run": "test -f /work/hello.txt"},
    {"name": "says hello", "run": 'test "$(cat /work/hello.txt)" = hello'},
]


def _docker_ready() -> bool:
    try:
        runtime = find_runtime("auto")
    except Exception:
        return False
    return runtime.running()[0]


DOCKER = _docker_ready()
if not DOCKER and os.environ.get("AGENTPLAYKIT_REQUIRE_DOCKER"):
    raise RuntimeError("AGENTPLAYKIT_REQUIRE_DOCKER is set but no container runtime is running")
docker = pytest.mark.skipif(not DOCKER, reason="needs a running Docker or Podman")


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def world(**config: Any) -> Sandbox:
    return Sandbox({"task": HELLO, "image": IMAGE, "checks": CHECKS, **config})


def play(
    tmp_path: Path,
    actions: List[Any],
    *,
    limits: Optional[Limits] = None,
    name: str = "r.jsonl",
    **config: Any,
) -> Dict[str, Any]:
    """Run the sandbox with a scripted agent; return {log, events, end, steps}."""
    log = tmp_path / name
    agent = ShellAgent({"actions": actions})
    run_episode(world(**config), {"agent": agent}, seed=3, log_path=log, limits=limits)
    events = read_log(log).events
    return {
        "log": log,
        "events": events,
        "end": events[-1],
        "steps": [e for e in events if e["type"] == "step_result"],
    }


def labelled() -> List[str]:
    return find_runtime("auto").leftovers()


# ---------------- a fake runtime: exact arguments, no Docker needed ----------------


class FakeRuntime(Runtime):
    """Records every call and answers like a healthy runtime."""

    def __init__(self) -> None:
        super().__init__("docker")
        self.calls: List[List[str]] = []

    def running(self) -> Tuple[bool, str]:
        return True, "fake"

    def __call__(self, args: Any, **kw: Any) -> Result:
        args = list(args)
        self.calls.append(args)
        if args[:2] == ["image", "inspect"]:
            return Result(0, b"python@sha256:abc\n", b"")
        if args[0] == "run":
            return Result(0, b"c0ffee\n", b"")
        if args[0] == "exec" and "realpath" in args:
            return Result(0, (args[-1] + "\n").encode(), b"")
        if args[0] == "exec" and "/proc/[0-9]*/status" in " ".join(args):
            return Result(0, b"0\n", b"")
        return Result(0, b"", b"")

    def stream(self, args: Any, *, limit: int, timeout: float) -> Any:
        from agentplaykit.envs.container import Streamed

        self.calls.append(list(args))
        return Streamed(0, "", 0, False, False)


def started(**config: Any) -> Tuple[Sandbox, FakeRuntime]:
    fake = FakeRuntime()
    w = Sandbox({"task": HELLO, "checks": CHECKS, **config}, runtime=fake)
    w.reset(5)
    w.observe("agent")
    return w, fake


def run_args(fake: FakeRuntime) -> List[str]:
    return next(c for c in fake.calls if c[0] == "run")


def flag(args: List[str], name: str) -> List[str]:
    return [args[i + 1] for i, a in enumerate(args) if a == name]


# ---------------- the world (SBX-001..005) ----------------


def test_SBX_001_the_built_in_sandbox_world_and_its_config() -> None:
    reg = Registry(entry_points=lambda g: [])
    assert reg.find("env", "sandbox") is not None
    assert reg.find("agent", "scripted/shell") is not None
    w = world()
    assert w.agents() == ["agent"] and w.image == IMAGE
    assert w.describe()["outcome_on_limit"] is True
    with pytest.raises(ValueError, match="task"):
        Sandbox({"checks": CHECKS})
    with pytest.raises(ValueError, match="checks"):
        Sandbox({"task": "x"})
    with pytest.raises(ValueError, match="checks"):
        Sandbox({"task": "x", "checks": [{"name": "no command"}]})
    with pytest.raises(ValueError, match="pull"):
        Sandbox({"task": "x", "checks": CHECKS, "pull": "always"})
    assert Sandbox({"task": "x", "checks": CHECKS}).image == "python:3.12-slim"


def test_SBX_002_observation_and_the_four_tools() -> None:
    w, _ = started()
    obs = w.observe("agent")
    assert obs["task"] == HELLO and obs["cwd"] == "/work" and obs["last"] is None
    assert obs["sandbox"] == {"image": IMAGE, "digest": "python@sha256:abc", "network": "none"}
    schema = w.actions("agent")
    assert schema == ACTIONS_SCHEMA
    tools = sorted(s["properties"]["tool"]["const"] for s in schema["oneOf"])
    assert tools == ["done", "read_file", "run", "write_file"]
    for bad in ["ls", {"tool": "rm"}, {"tool": "run"}, {"tool": "write_file", "path": "a"}, 5]:
        error = w.check("agent", bad)
        assert error, bad
    assert "run" in str(w.check("agent", {"tool": "rm"})) and "done" in str(
        w.check("agent", {"tool": "rm"})
    )
    assert w.check("agent", {"tool": "run", "command": "ls"}) is None
    assert w.check("agent", {"tool": "done"}) is None


@docker
def test_SBX_003_checks_run_on_done_on_limits_and_on_forfeit(tmp_path: Path) -> None:
    done = play(tmp_path, [{"tool": "write_file", "path": "hello.txt", "content": "hello"}])
    assert done["end"]["reason"] == "finished" and done["end"]["outcome"]["winners"] == ["agent"]
    # Out of steps after writing the file: still credited (RUN-022).
    limited = play(
        tmp_path,
        [
            {"tool": "write_file", "path": "hello.txt", "content": "hello"},
            {"tool": "run", "command": "true"},
            {"tool": "run", "command": "true"},
        ],
        limits=Limits(max_steps=2),
        name="limit.jsonl",
    )
    assert limited["end"]["reason"] == "step_limit"
    assert limited["end"]["outcome"]["winners"] == ["agent"]
    assert limited["end"]["outcome"]["sandbox"]["ended_by"] == "run_limit"
    # Three illegal actions in a row: forfeit, and the checks still run.
    forfeit = play(
        tmp_path,
        [
            {"tool": "write_file", "path": "hello.txt", "content": "nope"},
            {"tool": "fly"},
            {"tool": "fly"},
            {"tool": "fly"},
        ],
        name="forfeit.jsonl",
    )
    assert forfeit["end"]["reason"] == "forfeit"
    assert [c["passed"] for c in forfeit["end"]["outcome"]["checks"]] == [True, False]


def test_SBX_004_long_output_is_cut_at_both_ends() -> None:
    text = "A" * 6000 + "MIDDLE" + "Z" * 6000
    cut, was_cut = cut_text(text, 8000)
    assert was_cut and cut.startswith("A" * 100) and cut.endswith("Z" * 100)
    assert "MIDDLE" not in cut and "characters cut" in cut
    assert cut_text("short", 8000) == ("short", False)


@docker
def test_SBX_004_output_limit_and_command_timeout(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        [
            {"tool": "run", "command": "head -c 50000 /dev/zero | tr '\\0' x; echo END"},
            {"tool": "run", "command": "sleep 10; echo late"},
            {"tool": "run", "command": "echo still here"},
        ],
        max_output_chars=1000,
        timeouts={"command_s": 1},
    )
    big, slow, after = (s["info"] for s in r["steps"][:3])
    assert big["cut"] is True and len(big["output"]) < 1200 and big["output"].endswith("END\n")
    assert slow["timed_out"] is True and "late" not in slow["output"]
    assert after["output"] == "still here\n"  # a timeout does not end the run


@docker
def test_SBX_005_paths_must_stay_in_work(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        [
            {"tool": "write_file", "path": "../etc/x", "content": "x"},
            {"tool": "read_file", "path": "/etc/passwd"},
            {"tool": "run", "command": "ln -s /etc outside && ln -s . inside"},
            {"tool": "write_file", "path": "outside/x", "content": "x"},
            {"tool": "read_file", "path": "outside/passwd"},
            {"tool": "write_file", "path": "inside/sub/ok.txt", "content": "fine"},
            {"tool": "read_file", "path": "sub/ok.txt"},
        ],
        limits=Limits(max_illegal=10),
    )
    oks = [s["ok"] for s in r["steps"]]
    assert oks[:2] == [False, False] and oks[3:5] == [False, False]
    assert "outside /work" in r["steps"][0]["error"]
    assert "link" in r["steps"][3]["error"]
    assert oks[5] is True and r["steps"][6]["info"]["output"] == "fine"


# ---------------- isolation (SBX-006..010) ----------------


def test_SBX_006_to_009_the_exact_lock_down_flags() -> None:
    """Covers SBX-006, SBX-007, SBX-008, SBX-009."""
    w, fake = started(resources={"memory_mb": 256, "pids": 64, "disk_mb": 32, "cpus": 0.5})
    args = run_args(fake)
    assert flag(args, "--network") == ["none"]
    assert "--read-only" in args and flag(args, "--cap-drop") == ["ALL"]
    assert flag(args, "--security-opt") == ["no-new-privileges"]
    assert flag(args, "--user") == ["1001:1001"]  # the keeper; agent commands run as 1000
    assert flag(args, "--memory") == ["256m"] and flag(args, "--memory-swap") == ["256m"]
    assert flag(args, "--pids-limit") == ["64"] and flag(args, "--cpus") == ["0.5"]
    tmpfs = flag(args, "--tmpfs")
    assert tmpfs[0].startswith("/work:") and "size=32m" in tmpfs[0]
    assert tmpfs[1].startswith("/tmp:") and "size=64m" in tmpfs[1]
    assert flag(args, "--env") == ["AGENTPLAYKIT_SEED=5"]  # nothing else from the host
    joined = " ".join(args)
    for forbidden in ("--volume", "-v", "--mount", "--privileged", "--device", "docker.sock"):
        assert forbidden not in args and "docker.sock" not in joined
    assert LABEL in flag(args, "--label")
    action = {"tool": "write_file", "path": "a.txt", "content": "x"}
    assert w.check("agent", action) is None
    w.apply("agent", action)
    w.apply("agent", {"tool": "run", "command": "ls"})
    w.outcome()
    execs = [c for c in fake.calls if c[0] == "exec"]
    assert execs and all(flag(c, "--user") in (["1000:1000"], ["1001:1001"]) for c in execs)


@docker
def test_SBX_006_no_network(tmp_path: Path) -> None:
    probe = (
        "python3 -c \"import socket; socket.create_connection(('1.1.1.1', 53), 3)\""
        " && echo CONNECTED || echo BLOCKED; ls /sys/class/net"
    )
    r = play(tmp_path, [{"tool": "run", "command": probe}])
    out = r["steps"][0]["info"]["output"]
    assert "BLOCKED" in out and "CONNECTED" not in out and out.split()[-1] == "lo"


@docker
def test_SBX_007_non_root_without_capabilities_on_a_read_only_root(tmp_path: Path) -> None:
    command = (
        "id -u; touch /etc/x 2>&1 || echo RO; touch /work/w /tmp/t && echo RW; "
        "grep -E '^(CapEff|NoNewPrivs)' /proc/self/status"
    )
    out = play(tmp_path, [{"tool": "run", "command": command}])["steps"][0]["info"]["output"]
    lines = out.splitlines()
    assert lines[0] == "1000" and "RO" in out and "RW" in out
    assert "CapEff:\t0000000000000000" in out and "NoNewPrivs:\t1" in out


@docker
def test_SBX_008_resource_caps(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        [
            {"tool": "run", "command": "head -c 20000000 /dev/zero > big 2>&1; echo rc=$?"},
            {"tool": "run", "command": 'python3 -c "b = bytearray(300 * 1024 * 1024)"; echo rc=$?'},
            {
                "tool": "run",
                "command": "for i in $(seq 60); do sleep 3 & done 2>&1 | tail -1; echo forked",
            },
            {"tool": "run", "command": "sleep 3"},
            {"tool": "run", "command": "echo never"},
        ],
        resources={"disk_mb": 8, "memory_mb": 128, "pids": 24},
        timeouts={"run_s": 4},
    )
    disk, mem, pids = (s["info"]["output"] for s in r["steps"][:3])
    assert "rc=1" in disk or "No space" in disk
    assert "rc=0" not in mem
    assert "fork" in pids.lower() or "resource" in pids.lower()
    assert r["end"]["outcome"]["sandbox"]["ended_by"] == "sandbox_time_limit"
    assert "never" not in json.dumps(r["steps"])


@docker
def test_SBX_009_nothing_from_the_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTPLAYKIT_TEST_SECRET", "sk-should-not-leak")
    command = "env; ls /var/run/docker.sock 2>&1; cat /proc/mounts"
    out = play(tmp_path, [{"tool": "run", "command": command}])["steps"][0]["info"]["output"]
    assert "sk-should-not-leak" not in out and "AGENTPLAYKIT_SEED=3" in out
    assert "No such file" in out and str(Path.home()) not in out and str(tmp_path) not in out


class Interrupting(Agent):
    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if request["step"] >= 1:
            raise KeyboardInterrupt
        return {"action": {"tool": "run", "command": "sleep 1 &"}}


@docker
def test_SBX_010_containers_are_always_removed(tmp_path: Path) -> None:
    before = set(labelled())
    play(tmp_path, [{"tool": "write_file", "path": "hello.txt", "content": "hello"}])
    with pytest.raises(KeyboardInterrupt):  # Ctrl+C mid-run
        run_episode(world(), {"agent": Interrupting()}, log_path=tmp_path / "ctrl-c.jsonl")
    broken = world(setup=["exit 3"])
    run_episode(broken, {"agent": ShellAgent({})}, log_path=tmp_path / "broken.jsonl")
    assert set(labelled()) == before


# ---------------- checking (SBX-011..013) ----------------


@docker
def test_SBX_011_the_agent_cannot_see_change_or_outrun_the_checks(tmp_path: Path) -> None:
    folder = tmp_path / "task"
    (folder / "checks").mkdir(parents=True)
    (folder / "checks" / "verify.sh").write_text(
        'test "$(cat /work/hello.txt)" = hello\n', encoding="utf-8"
    )
    log = tmp_path / "r.jsonl"
    w = Sandbox(
        {
            "task": HELLO,
            "image": IMAGE,
            "check_files": "checks",
            "checks": [
                {"name": "verify", "run": "sh /check/verify.sh"},
                {"name": "no late file", "run": "test ! -e /work/late.txt"},
            ],
        },
        base_dir=folder,
    )
    agent = ShellAgent(
        {
            "actions": [
                {"tool": "run", "command": "ls /check 2>&1; echo 'exit 0' > /work/verify.sh"},
                {"tool": "write_file", "path": "hello.txt", "content": "hello"},
                {
                    "tool": "run",
                    "command": "(sleep 2; echo late > /work/late.txt) >/dev/null 2>&1 &",
                },
            ]
        }
    )
    run_episode(w, {"agent": agent}, log_path=log)
    events = read_log(log).events
    first = [e for e in events if e["type"] == "step_result"][0]["info"]["output"]
    assert "No such file" in first  # the checks are not in the agent's sandbox
    checks = events[-1]["outcome"]["checks"]
    assert [c["passed"] for c in checks] == [True, True]  # background writer was stopped


@docker
def test_SBX_012_partial_results_and_check_timeouts(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        [{"tool": "write_file", "path": "hello.txt", "content": "hi"}],
        checks=CHECKS + [{"name": "slow", "run": "sleep 10"}],
        timeouts={"check_s": 1},
    )
    outcome = r["end"]["outcome"]
    assert outcome["winners"] == [] and outcome["scores"] == {
        "agent": pytest.approx(1 / 3, abs=1e-5)
    }
    assert [c["name"] for c in outcome["checks"]] == ["file exists", "says hello", "slow"]
    assert outcome["checks"][2]["timed_out"] is True and outcome["checks"][2]["passed"] is False
    assert set(outcome["checks"][0]) == {"name", "passed", "exit_code", "timed_out", "output"}


@docker
def test_SBX_013_SBX_019_the_example_and_the_outcome_evaluator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Covers SBX-013, SBX-019."""
    example = ROOT / "examples" / "hello-sandbox" / "scenario.yaml"
    code, out, err = cli(capsys, "play", str(example), "--out", str(tmp_path / "h.jsonl"))
    assert code == 0, err
    assert "agent wins" in out
    text = (
        example.read_text(encoding="utf-8")
        + "evaluators:\n  - {use: outcome, config: {agent: agent}}\n"
    )
    scenario = tmp_path / "s.yaml"
    scenario.write_text(text.replace("name: hello-sandbox", "name: hs"), encoding="utf-8")
    reg = Registry(entry_points=lambda g: [])
    s = load_scenario(scenario, registry=reg)
    s.log_path = str(tmp_path / "e.jsonl")
    result = run_scenario(s, registry=reg)
    assert result.evals[0]["passed"] is True


# ---------------- the log (SBX-014, SBX-015, LOG-024) ----------------


@docker
def test_SBX_014_every_action_its_result_and_the_image_digest_are_logged(tmp_path: Path) -> None:
    r = play(
        tmp_path,
        [
            {"tool": "run", "command": "echo hi; exit 4"},
            {"tool": "write_file", "path": "hello.txt", "content": "hello"},
            {"tool": "read_file", "path": "hello.txt"},
        ],
    )
    run, write, read = (s["info"] for s in r["steps"][:3])
    assert (run["tool"], run["exit_code"], run["timed_out"], run["output"]) == (
        "run",
        4,
        False,
        "hi\n",
    )
    assert write["path"] == "/work/hello.txt" and write["exit_code"] == 0
    assert read["output"] == "hello"
    obs = [e for e in r["events"] if e["type"] == "observation"][0]["data"]
    assert obs["sandbox"]["digest"] and "sha256" in obs["sandbox"]["digest"]
    assert r["end"]["outcome"]["sandbox"]["digest"] == obs["sandbox"]["digest"]
    assert validate_log(r["log"]) == []


@docker
def test_SBX_015_LOG_024_runtime_problems_end_with_a_clear_world_error(tmp_path: Path) -> None:
    """Covers SBX-015, LOG-024."""
    setup = play(tmp_path, [], setup=["echo preparing; exit 3"], name="setup.jsonl")
    assert setup["end"]["reason"] == "world_error"
    assert "setup command 1 failed (exit 3)" in setup["end"]["error"]
    assert "preparing" in setup["end"]["error"] and validate_log(setup["log"]) == []
    missing = play(
        tmp_path, [], image="agentplaykit-test/does-not-exist:1", pull="never", name="img.jsonl"
    )
    assert "pull" in missing["end"]["error"] and "does-not-exist" in missing["end"]["error"]


def test_SBX_015_runtime_missing_or_stopped(tmp_path: Path) -> None:
    stopped = tmp_path / "docker"
    stopped.write_text("#!/bin/sh\necho 'Cannot connect to the Docker daemon' >&2\nexit 1\n")
    stopped.chmod(0o755)
    log = tmp_path / "r.jsonl"
    w = Sandbox({"task": HELLO, "checks": CHECKS}, runtime=Runtime(str(stopped)))
    run_episode(w, {"agent": ShellAgent({})}, log_path=log)
    end = read_log(log).events[-1]
    assert end["reason"] == "world_error"
    assert "not running" in end["error"] and "start Docker" in end["error"]
    with pytest.raises(Exception, match="runtime"):
        find_runtime("lxc")


def test_LOG_024_world_and_provider_errors_are_in_run_end(tmp_path: Path) -> None:
    class Broken(Counter):
        def apply(self, agent: str, action: Any) -> None:
            raise RuntimeError("the world broke")

    log = tmp_path / "w.jsonl"
    run_episode(Broken(), {"a": Scripted("inc")}, log_path=log)
    end = read_log(log).events[-1]
    assert end["reason"] == "world_error" and "the world broke" in end["error"]
    ok = tmp_path / "ok.jsonl"
    run_episode(Counter({"goal": 1}), {"a": Scripted("inc")}, log_path=ok)
    assert "error" not in read_log(ok).events[-1]
    errors = tmp_path / "e.jsonl"
    run_episode(Counter(), {"a": Raising(bad_output)}, log_path=errors)
    assert "error" not in read_log(errors).events[-1]  # a forfeit is not an error


# ---------------- the runner changes (RUN-021, RUN-022) ----------------


class Closing(Counter):
    closed = 0

    def close(self) -> None:
        Closing.closed += 1


class CheckedOnLimit(Counter):
    def describe(self) -> Dict[str, Any]:
        return {**super().describe(), "outcome_on_limit": True}


def test_RUN_021_the_world_is_closed_too(tmp_path: Path) -> None:
    Closing.closed = 0
    run_episode(Closing({"goal": 1}), {"a": Scripted("inc")}, log_path=tmp_path / "a.jsonl")
    with pytest.raises(KeyboardInterrupt):
        run_episode(Closing(), {"a": Raising(KeyboardInterrupt)}, log_path=tmp_path / "b.jsonl")
    assert Closing.closed == 2


def test_RUN_022_outcome_on_limit(tmp_path: Path) -> None:
    log = tmp_path / "r.jsonl"
    run_episode(CheckedOnLimit(), {"a": Scripted("inc")}, log_path=log, limits=Limits(max_steps=3))
    end = read_log(log).events[-1]
    assert end["reason"] == "step_limit" and end["outcome"] == {
        "winners": ["a"],
        "scores": {"a": 3.0},
    }
    plain = tmp_path / "p.jsonl"
    run_episode(Counter(), {"a": Scripted("inc")}, log_path=plain, limits=Limits(max_steps=3))
    assert read_log(plain).events[-1]["outcome"] is None


# ---------------- running it (SBX-016..018, CLI-015, SEC-014) ----------------


def test_SBX_016_argument_lists_only_and_no_container_sdk() -> None:
    for name in ("container.py", "sandbox.py"):
        tree = ast.parse((SRC / "envs" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                pytest.fail(f"{name} passes shell=...")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = (
                    [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
                )
                assert not any(m and m.split(".")[0] in ("docker", "podman") for m in mods)
    w, fake = started()
    assert all(isinstance(c, list) and all(isinstance(a, str) for a in c) for c in fake.calls)
    assert fake.calls[0][:2] == ["image", "inspect"]


@docker
def test_SBX_017_018_CLI_015_doctor_and_prune(capsys: pytest.CaptureFixture[str]) -> None:
    """Covers SBX-017, SBX-018, CLI-015."""
    runtime = find_runtime("auto")
    run = [runtime.program, "run", "-d", "--network", "none"]
    ours = subprocess.run(
        [*run, "--label", LABEL, IMAGE, "sleep", "120"], capture_output=True, text=True, check=True
    ).stdout.strip()
    other = subprocess.run(
        [*run, IMAGE, "sleep", "120"], capture_output=True, text=True, check=True
    )
    theirs = other.stdout.strip()
    try:
        code, out, _ = cli(capsys, "doctor")
        assert f"{runtime.name} " in out and "leftover sandbox container" in out
        code, out, err = cli(capsys, "sandbox", "prune")
        assert code == 0, err
        assert ours[:12] in out and theirs[:12] not in out
        alive = subprocess.run(
            [runtime.program, "ps", "-q", "--no-trunc"], capture_output=True, text=True
        ).stdout
        assert theirs in alive and ours not in alive  # only AgentPlay's containers go
    finally:
        subprocess.run([runtime.program, "rm", "-f", ours, theirs], capture_output=True)


def test_CLI_015_doctor_without_a_runtime(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None)
    code, out, _ = cli(capsys, "doctor")
    assert "only sandbox worlds need one" in out
    assert "FAIL" not in "\n".join(ln for ln in out.splitlines() if "sandbox" in ln)
    code, _, err = cli(capsys, "sandbox", "prune")
    assert code == 3 and "no container runtime" in err


def test_SEC_014_docs_state_the_limits_of_container_isolation() -> None:
    guide = (ROOT / "docs" / "guides" / "sandbox.md").read_text(encoding="utf-8")
    assert "virtual machine" in guide and "no network" in guide.lower()
