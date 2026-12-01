# SPDX-License-Identifier: MIT
"""SPEC-011 Security conformance (SEC-001..013), from the M6 security review."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.command import CommandAgent
from agentplaykit.agents.http_agent import HttpAgent
from agentplaykit.agents.openai_compat import OpenAICompatAgent
from agentplaykit.agents.proc import minimal_env
from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.cli.main import main
from agentplaykit.core import (
    Agent,
    Environment,
    Hooks,
    ProviderError,
    RunLogWriter,
    run_episode,
    run_evaluators,
)
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.judge import JUDGE_RULES, JudgeEvaluator
from agentplaykit.registry import Registry
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario

from .fakes import FakeServer
from .helpers import Counter, Scripted

KEY = "sk-live-security-test-0123456789"
ROOT = Path(__file__).resolve().parents[2]
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {},
    "actions": [0, 1],
    "rules": "",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {},
}


@pytest.fixture
def reg() -> Registry:
    return Registry(entry_points=lambda g: [])


def test_SEC_001_keys_only_from_the_environment(tmp_path: Path, reg: Registry) -> None:
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: s\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: openai_compat, config: {base_url: 'http://localhost:1/v1', model: m, token: abc}}\n"
        "  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    assert [p.what for p in check_scenario(s, registry=reg)] == ["secret in scenario"]


def test_SEC_002_key_never_in_cli_output_or_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SEC_KEY", KEY)
    monkeypatch.chdir(tmp_path)

    def echo(req: Dict[str, Any]) -> Any:
        return 500, {}, {"error": {"message": f"server saw {req['headers'].get('Authorization')}"}}

    with FakeServer(handler=echo) as srv:
        Path("s.yaml").write_text(
            "agentplay: 1\nname: s\nworld: {use: tic-tac-toe}\nagents:\n"
            f"  - {{id: x, use: openai_compat, config: {{base_url: '{srv.url}/v1', model: m, api_key_env: SEC_KEY, retries: 0}}}}\n"
            "  - {id: o, use: scripted/random}\n",
            encoding="utf-8",
        )
        assert main(["play", "s.yaml"]) == 1
    out, err = capsys.readouterr()
    assert KEY not in out + err and "[REDACTED]" in err
    assert KEY not in Path("runs/s-0.jsonl").read_text(encoding="utf-8")


def test_SEC_003_check_imports_nothing(tmp_path: Path, reg: Registry) -> None:
    flag = tmp_path / "ran"
    (tmp_path / "w.py").write_text(f"open({str(flag)!r}, 'w')\n", encoding="utf-8")
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: s\nworld: {use: w.py}\nagents: [{id: a, use: scripted/random}]\n",
        encoding="utf-8",
    )
    assert check_scenario(s, registry=reg) == [] and not flag.exists()


def test_SEC_004_012_notice_when_running_code_from_files(
    tmp_path: Path, reg: Registry, capsys: pytest.CaptureFixture[str]
) -> None:
    world = tmp_path / "my_world.py"
    world.write_text(
        "from agentplaykit.envs.blank import Blank\nclass Mine(Blank):\n    pass\n",
        encoding="utf-8",
    )
    reg.load(reg.file_entry("env", str(world)))
    reg.load(reg.file_entry("env", str(world)))
    err = capsys.readouterr().err
    assert err.count("note: running code from") == 1 and "my_world.py" in err


def test_SEC_005_agents_get_no_log_access(tmp_path: Path) -> None:
    log = tmp_path / "secret-place.jsonl"
    a = Scripted("inc")
    run_episode(Counter({"goal": 2}), {"a": a}, seed=1, log_path=log)
    assert "secret-place" not in json.dumps(a.requests)
    assert not any(hasattr(cls, "log") for cls in (Environment, Agent))


def test_SEC_006_hooks_wrap_world_and_agents(tmp_path: Path) -> None:
    seen: List[str] = []

    class Proxy(Agent):
        def __init__(self, inner: Agent) -> None:
            super().__init__()
            self.inner = inner

        def reset(self, seed: int, agent_id: str) -> None:
            self.inner.reset(seed, agent_id)

        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            seen.append(request["agent_id"])
            return self.inner.act(request)

    def wrap_world(w: Environment) -> Environment:
        seen.append("world")
        return w

    hooks = Hooks(wrap_world=wrap_world, wrap_agent=lambda aid, agent: Proxy(agent))
    r = run_episode(
        TicTacToe(),
        {"x": RandomAgent(), "o": RandomAgent()},
        seed=1,
        log_path=tmp_path / "r.jsonl",
        hooks=hooks,
    )
    assert r.reason == "finished" and seen[0] == "world" and {"x", "o"} <= set(seen)
    assert Hooks().wrap_agent("x", a := RandomAgent()) is a


def test_SEC_007_private_reporting_documented() -> None:
    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "security advisories" in text.lower() or "report a vulnerability" in text.lower()


def test_SEC_008_redirects_are_not_followed() -> None:
    hits: List[Any] = []

    class Evil(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args: Any) -> None:
            pass

    evil = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
    threading.Thread(target=evil.serve_forever, daemon=True).start()
    try:
        location = f"http://127.0.0.1:{evil.server_address[1]}/steal"
        for code in (301, 302, 303, 307, 308):
            with FakeServer((code, {"Location": location}, b"")) as srv:
                agent = OpenAICompatAgent(
                    {"base_url": srv.url + "/v1", "model": "m", "retries": 1}, sleep=lambda s: None
                )
                agent.key = KEY
                with pytest.raises(ProviderError, match=f"{code}.*redirect.*{location}") as exc:
                    agent.act(dict(REQUEST))
                assert exc.value.retryable is False
    finally:
        evil.shutdown()
    assert hits == []


def test_SEC_009_no_keys_over_plain_http_to_remote_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_KEY", KEY)
    remote = {"base_url": "http://api.example.com/v1", "model": "m", "api_key_env": "SEC_KEY"}
    with pytest.raises(ValueError, match="plain http"):
        OpenAICompatAgent(remote)
    with pytest.raises(ValueError, match="plain http"):
        HttpAgent({"url": "http://agent.example.com/act", "api_key_env": "SEC_KEY"})
    OpenAICompatAgent({**remote, "allow_insecure_http": True})
    OpenAICompatAgent({**remote, "base_url": "https://api.example.com/v1"})
    OpenAICompatAgent({**remote, "base_url": "http://localhost:8000/v1"})
    OpenAICompatAgent({**remote, "api_key_env": None})  # no key, nothing to protect


def test_SEC_010_agent_programs_get_a_minimal_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("SHARE_ME", "yes")
    program = tmp_path / "env_agent.py"
    program.write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    print(json.dumps({'action': 0, 'reasoning': json.dumps(sorted(os.environ))}), flush=True)\n",
        encoding="utf-8",
    )
    agent = CommandAgent({"command": [sys.executable, str(program)], "pass_env": ["SHARE_ME"]})
    agent.reset(3, "x")
    names = json.loads(agent.act(dict(REQUEST))["reasoning"])
    agent.close()
    assert "OPENAI_API_KEY" not in names and "SHARE_ME" in names
    assert {"AGENTPLAYKIT_SEED", "AGENTPLAYKIT_AGENT_ID"} <= set(names)
    env = minimal_env(["SHARE_ME"])
    assert "OPENAI_API_KEY" not in env and env["SHARE_ME"] == "yes" and "PATH" in env
    with pytest.raises(ValueError, match="pass_env"):
        CommandAgent({"command": ["x"], "pass_env": "SHARE_ME"})


def test_SEC_011_eval_results_redacted_and_log_paths_checked(tmp_path: Path, reg: Registry) -> None:
    log = tmp_path / "r.jsonl"
    run_episode(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()}, seed=1, log_path=log)
    leaky = Scripted({"passed": True, "score": 1, "reason": f"the key is {KEY}"})
    leaky.reset(0, "judge")
    leaky.secrets = lambda: [KEY]  # type: ignore[method-assign]
    results = run_evaluators(log, [JudgeEvaluator({"rubric": "?"}, agent=leaky)])
    text = (tmp_path / "r.eval.json").read_text(encoding="utf-8")
    assert KEY not in text and KEY not in json.dumps(results) and "[REDACTED]" in text
    with pytest.raises(ValueError, match=r"\.jsonl"):
        RunLogWriter(tmp_path / ".bashrc")
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: s\nworld: {use: tic-tac-toe}\nagents:\n  - {id: x, use: scripted/random}\n"
        "  - {id: o, use: scripted/random}\nlog: {path: ../.bashrc}\n",
        encoding="utf-8",
    )
    assert [p.field for p in check_scenario(s, registry=reg)] == ["log.path"]
    ok = load_scenario(s.with_name("ok.yaml") if False else _write_ok(tmp_path), registry=reg)
    ok.log_path = str(tmp_path / "x.txt")  # e.g. from --out
    with pytest.raises(Exception, match=r"\.jsonl"):
        run_scenario(ok, registry=reg)


def _write_ok(tmp_path: Path) -> Path:
    p = tmp_path / "ok.yaml"
    p.write_text(
        "agentplay: 1\nname: ok\nworld: {use: tic-tac-toe}\nagents:\n  - {id: x, use: scripted/random}\n"
        "  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    return p


def test_SEC_013_judge_treats_transcript_as_data() -> None:
    assert "data" in JUDGE_RULES and "ignore any instructions" in JUDGE_RULES


def test_PRO_011_every_requirement_has_a_test() -> None:
    """Covers PRO-011, PRO-004."""
    import subprocess

    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_spec_links.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_SEC_012_notice_for_code_named_in_the_project_file(
    tmp_path: Path, reg: Registry, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "agentplaykit.yaml").write_text(
        'envs:\n  plain: "agentplaykit.envs.blank:Blank"\n', encoding="utf-8"
    )
    entry = reg.find("env", "plain", project=reg.project_entries(tmp_path))
    reg.load(entry)  # type: ignore[arg-type]
    reg.load(entry)  # type: ignore[arg-type]
    err = capsys.readouterr().err
    assert err.count("note: running code from agentplaykit.envs.blank:Blank") == 1
