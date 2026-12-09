# SPDX-License-Identifier: MIT
"""SPEC-023 Errors and diagnostics (ERR-001..019), with LOG-026 and ENV-020."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from agentplaykit import __version__
from agentplaykit.agents._http import error_text
from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.cli.main import main
from agentplaykit.core import (
    Agent,
    Environment,
    Limits,
    ProviderError,
    read_log,
    run_episode,
    run_evaluators,
    validate_log,
)
from agentplaykit.core.errors import (
    CATALOG,
    DOCS,
    clean,
    format_line,
    group_errors,
    infer_code,
    record,
    run_problem,
    status_code,
)
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.judge import JudgeEvaluator
from agentplaykit.evals.report import build_report
from agentplaykit.testkit import SloppyModel
from agentplaykit.viewer import write_run_page

from .fakes import FakeServer

ROOT = Path(__file__).resolve().parents[2]
BODIES = ROOT / "tests" / "fixtures" / "providers" / "errors"
CLASS_NAME = re.compile(r"\b[A-Z][A-Za-z]*(Error|Exception)\b")
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9, "you": "x", "turn": "x"},
    "actions": list(range(9)),
    "rules": "",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {},
}


def sloppy(mistake: str) -> SloppyModel:
    return SloppyModel({"mistakes": [mistake], "rate": 1.0, "recover_after": 99})


def events(log: Path) -> List[Dict[str, Any]]:
    return read_log(log).events


def body(name: str) -> bytes:
    return (BODIES / name).read_bytes()


def chat(url: str, **config: Any) -> ChatApiAgent:
    return ChatApiAgent({"base_url": f"{url}/v1", "model": "m", "retries": 0, **config})


# ---------------- the error record (ERR-001..004) ----------------


def test_ERR_001_record_shape_and_line() -> None:
    rec = record("provider.auth", "the key was rejected", where={"agent": "x", "step": 2})
    assert rec == {
        "code": "provider.auth",
        "what": "the key was rejected",
        "fix": CATALOG["provider.auth"].fix,
        "docs": DOCS + "#provider.auth",
        "where": {"agent": "x", "step": 2},
    }
    assert format_line(rec) == (
        f"error: the key was rejected (agent x, step 2) -> {CATALOG['provider.auth'].fix} "
        "[provider.auth]"
    )
    json.dumps(rec)  # plain data
    file_rec = record("world.bug", "boom", where={"file": "w.py", "line": 3})
    assert "(w.py:3)" in format_line(file_rec)


def test_ERR_002_catalog() -> None:
    kinds = {
        "config",
        "environment",
        "provider",
        "agent",
        "human",  # SPEC-027
        "serving",  # SPEC-033
        "world",
        "evaluator",
        "limit",
        "run",
        "internal",
    }
    for code, entry in CATALOG.items():
        assert re.fullmatch(r"[a-z]+\.[a-z_]+", code), code
        assert entry.kind == code.split(".")[0] and entry.kind in kinds
        assert entry.title and entry.fix and not entry.fix.lower().startswith("try ")
    with pytest.raises(KeyError):
        record("no.such_code", "x")


def test_ERR_003_plain_text_and_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert clean("a\n  b\tc") == "a b c" and len(clean("x" * 1000)) == 300
    assert len(record("agent.format", "y" * 1000)["what"]) <= 300

    class Crash(Agent):
        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            raise ZeroDivisionError("division by zero")

    log = tmp_path / "c.jsonl"
    run_episode(TicTacToe(), {"x": Crash(), "o": RandomAgent()}, seed=1, log_path=log)
    end = events(log)[-1]
    assert not CLASS_NAME.search(end["explanation"]["what"]), end["explanation"]
    errors = [e for e in events(log) if e["type"] == "agent_error"]
    assert errors[0]["code"] == "agent.crashed" and not CLASS_NAME.search(errors[0]["message"])
    secret = "sk-live-err003-0123456789"
    monkeypatch.setenv("ERR_KEY", secret)
    with FakeServer(
        (401, {}, json.loads(body("openai_401.json").replace(b"sk-test-****", secret.encode())))
    ) as srv:
        agent = chat(srv.url, api_key_env="ERR_KEY")
        log2 = tmp_path / "s.jsonl"
        run_episode(TicTacToe(), {"x": agent, "o": RandomAgent()}, seed=1, log_path=log2)
    assert secret not in log2.read_text(encoding="utf-8")


def test_ERR_004_catalog_has_the_required_codes() -> None:
    required = {
        "config.invalid", "config.missing_key", "config.missing_extra",
        "environment.runtime_missing", "environment.not_writable", "environment.no_gpu",
        "serving.failed", "serving.out_of_memory",
        "provider.auth", "provider.model_not_found", "provider.rate_limited", "provider.quota",
        "provider.bad_request", "provider.unavailable", "provider.unreachable", "provider.timeout",
        "agent.format", "agent.crashed", "world.rejected", "world.bug",
        "evaluator.invalid_result", "evaluator.bug", "internal.bug",
    }  # fmt: skip
    assert required <= set(CATALOG)


# ---------------- provider errors (ERR-005..007) ----------------


@pytest.mark.parametrize(
    "name,expected",
    [
        ("gemini_404_retired.json", "This model models/gemini-2.5-flash is no longer available to new users."),
        ("openrouter_429_upstream.json", "Provider returned error (Google AI Studio: google/gemma-4-31b-it:free is temporarily rate-limited upstream."),
        ("anthropic_429.json", "Number of request tokens has exceeded your per-minute rate limit (rate_limit_error)"),
        ("ollama_404.json", 'model "llama9" not found, try pulling it first'),
        ("openai_401.json", "Incorrect API key provided"),
        ("cloudflare_502.html", "502 Bad Gateway"),
    ],
)  # fmt: skip
def test_ERR_005_every_shape_reads_as_one_clean_line(name: str, expected: str) -> None:
    text = error_text(body(name))
    assert text.startswith(expected), text
    assert "\n" not in text and "{'" not in text and "[{" not in text and "<" not in text


@pytest.mark.parametrize(
    "status,name,code",
    [
        (404, "gemini_404_retired.json", "provider.model_not_found"),
        (429, "openrouter_429_upstream.json", "provider.rate_limited"),
        (402, "openrouter_402_credits.json", "provider.quota"),
        (401, "openai_401.json", "provider.auth"),
        (429, "openai_429_quota.json", "provider.quota"),
        (429, "anthropic_429.json", "provider.rate_limited"),
        (529, "anthropic_529.json", "provider.unavailable"),
        (404, "ollama_404.json", "provider.model_not_found"),
        (400, "huggingface_400.json", "provider.model_not_found"),
        (400, "groq_400_model.json", "provider.model_not_found"),
        (502, "cloudflare_502.html", "provider.unavailable"),
    ],
)
def test_ERR_006_status_and_message_map_to_codes(status: int, name: str, code: str) -> None:
    payload = body(name)
    with FakeServer((status, {"Content-Type": "application/json"}, payload)) as srv, pytest.raises(
        ProviderError
    ) as info:  # type: ignore[arg-type]
        chat(srv.url).act(dict(REQUEST))
    assert info.value.code == code and info.value.fix


def test_ERR_006_table_and_network_codes() -> None:
    assert status_code(403) == "provider.auth"
    assert status_code(422, "bad value") == "provider.bad_request"
    assert status_code(503) == "provider.unavailable"
    with pytest.raises(ProviderError) as info:
        chat("http://127.0.0.1:9").act(dict(REQUEST))
    assert info.value.code == "provider.unreachable"


def test_ERR_006_presets_replace_the_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.agents.providers import HuggingFaceAgent, OllamaAgent

    monkeypatch.setenv("HF_TOKEN", "hf_x")
    with FakeServer((401, {}, {"error": "bad"})) as srv:
        agent = HuggingFaceAgent({"model": "m", "base_url": f"{srv.url}/v1", "retries": 0})
        with pytest.raises(ProviderError) as info:
            agent.act(dict(REQUEST))
    assert info.value.code == "provider.auth" and "settings/tokens" in (info.value.fix or "")
    ollama = OllamaAgent({"model": "m", "base_url": "http://127.0.0.1:9/v1", "retries": 0})
    with pytest.raises(ProviderError) as info:
        ollama.act(dict(REQUEST))
    assert info.value.code == "provider.unreachable" and "ollama serve" in (info.value.fix or "")


def test_ERR_007_concrete_fixes() -> None:
    with FakeServer((404, {}, json.loads(body("gemini_404_retired.json")))) as srv, pytest.raises(
        ProviderError
    ) as info:
        chat(srv.url, model="gemini-2.5-flash").act(dict(REQUEST))
    assert info.value.fix == (
        'the model "gemini-2.5-flash" is not available to your key: copy an id from the '
        f"service's model list (for OpenAI-compatible services: GET {srv.url}/v1/models)"
    )
    with FakeServer(
        (429, {}, json.loads(body("openrouter_429_upstream.json")))
    ) as srv, pytest.raises(ProviderError) as info:
        chat(srv.url, model="google/gemma-4-31b-it:free").act(dict(REQUEST))
    assert "free models have tight rate limits" in (info.value.fix or "")
    for code, entry in CATALOG.items():
        if code.startswith("provider."):
            assert len(entry.fix.split()) >= 5, code  # a concrete action, not a word


# ---------------- why a run ended (ERR-008, ERR-009, ENV-020) ----------------


class Quick(Environment):
    """Ends after one move with no winner; optionally needs a judge."""

    name, version = "quick", "1"

    def reset(self, seed: int) -> None:
        self.moved = False

    def agents(self) -> List[str]:
        return ["a"]

    def done(self) -> bool:
        return self.moved

    def to_act(self) -> List[str]:
        return [] if self.moved else ["a"]

    def observe(self, agent: str) -> Dict[str, Any]:
        return {}

    def actions(self, agent: str) -> List[Any]:
        return ["go"]

    def check(self, agent: str, action: Any) -> Optional[str]:
        return None

    def apply(self, agent: str, action: Any) -> None:
        self.moved = True

    def outcome(self) -> Dict[str, Any]:
        return {"winners": [], "scores": {"a": 0.0}}


class Judged(Quick):
    decided_by = "judge"


def test_ERR_008_explanations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def end(world: Environment, agents: Dict[str, Agent], **kw: Any) -> Dict[str, Any]:
        log = tmp_path / f"r{len(list(tmp_path.glob('*.jsonl')))}.jsonl"
        run_episode(world, agents, seed=1, log_path=log, **kw)
        validate_log(log)
        return events(log)[-1]

    forfeit = end(TicTacToe(), {"x": sloppy("word_only"), "o": RandomAgent()})
    x = forfeit["explanation"]
    assert x["code"] == "world.rejected" and x["where"]["agent"] == "x"
    assert x["what"].startswith("x sent 3 rejected moves in a row; most often")
    assert "format_hints" in x["fix"] and "max_illegal (now 3)" in x["fix"]

    with FakeServer((404, {}, json.loads(body("gemini_404_retired.json")))) as srv:
        aborted = end(TicTacToe(), {"x": chat(srv.url), "o": RandomAgent()})
    assert aborted["explanation"]["code"] == "provider.model_not_found"
    assert "x's model service failed" in aborted["explanation"]["what"]

    steps = end(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()}, limits=Limits(max_steps=2))
    assert steps["explanation"]["code"] == "limit.steps"
    assert steps["explanation"]["what"] == "the run reached limits.max_steps (2)"

    class Bug(TicTacToe):
        def apply(self, agent: str, action: Any) -> Any:
            raise RuntimeError("cells overflow")

    bug = end(Bug(), {"x": RandomAgent(), "o": RandomAgent()})["explanation"]
    assert bug["code"] == "world.bug" and bug["what"] == "the world's step() failed: cells overflow"
    assert bug["where"]["file"].endswith("test_errors.py") and bug["where"]["line"] > 0

    assert end(Quick(), {"a": RandomAgent()})["explanation"] == {"what": "no winner (a draw)"}
    judged = end(Judged(), {"a": RandomAgent()})["explanation"]
    assert "no rule-based winner" in judged["what"] and "judge evaluator" in judged["fix"]
    win = end(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()})
    assert "explanation" in win


def test_ERR_008_interrupts_and_crashes_still_end_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Stop(Agent):
        def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
            raise KeyboardInterrupt

    log = tmp_path / "i.jsonl"
    with pytest.raises(KeyboardInterrupt):
        run_episode(TicTacToe(), {"x": Stop(), "o": RandomAgent()}, seed=1, log_path=log)
    last = events(log)[-1]
    assert last["type"] == "run_end" and last["explanation"]["code"] == "run.interrupted"

    from agentplaykit.core import runner

    def broken(self: Any, aid: str, reply: Dict[str, Any]) -> None:
        raise RuntimeError("internal oops")

    monkeypatch.setattr(runner._Episode, "record_usage", broken)
    log2 = tmp_path / "b.jsonl"
    with pytest.raises(RuntimeError):
        run_episode(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()}, seed=1, log_path=log2)
    last = events(log2)[-1]
    assert last["reason"] == "aborted" and last["explanation"]["code"] == "internal.bug"


def test_ENV_020_decided_by() -> None:
    assert "decided_by" not in Quick().describe()
    assert Judged().describe()["decided_by"] == "judge"
    debate = (ROOT / "examples" / "debate" / "debate_world.py").read_text(encoding="utf-8")
    assert 'decided_by = "judge"' in debate


AGENT_FILE = """\
from agentplaykit.core import Agent


class Word(Agent):
    def act(self, request):
        return {"action": "argument"}
"""


def test_ERR_009_terminal_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "word.py").write_text(AGENT_FILE, encoding="utf-8")
    (tmp_path / "s.yaml").write_text(
        "agentplay: 1\nname: w\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: word.py:Word}\n  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    assert main(["play", "s.yaml"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("forfeit: o wins in 3 steps")
    assert out[1].startswith("  why: x sent 3 rejected moves in a row; most often (3 times): ")
    assert out[1].endswith("[world.rejected]")
    assert out[2] == (
        "  try: add wrap: [format_hints] to the agent, set json_mode: true, or raise "
        "limits.max_illegal (now 3)"
    )


# ---------------- events, judge and evaluators (ERR-010..012, LOG-026) ----------------


def test_ERR_010_LOG_026_codes_in_events(tmp_path: Path) -> None:
    """Covers ERR-010, LOG-026."""
    log = tmp_path / "e.jsonl"
    run_episode(TicTacToe(), {"x": sloppy("ambiguous"), "o": RandomAgent()}, seed=1, log_path=log)
    agent_errors = [e for e in events(log) if e["type"] == "agent_error"]
    assert agent_errors and all(e["code"] == "agent.format" and e["fix"] for e in agent_errors)
    log2 = tmp_path / "w.jsonl"
    run_episode(TicTacToe(), {"x": sloppy("word_only"), "o": RandomAgent()}, seed=1, log_path=log2)
    rejected = [e for e in events(log2) if e["type"] == "step_result" and not e["ok"]]
    assert rejected and all(e["code"] == "world.rejected" for e in rejected)
    ok = [e for e in events(log2) if e["type"] == "step_result" and e["ok"]]
    assert all("code" not in e for e in ok)

    calls = {"n": 0}

    def handler(req: Dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            return 429, {"Retry-After": "0"}, {"error": {"message": "slow down"}}
        content = json.dumps(
            {"action": json.loads(req["json"]["messages"][1]["content"])["legal_actions"][0]}
        )
        return 200, {}, {"model": "m", "choices": [{"message": {"content": content}}]}

    log3 = tmp_path / "p.jsonl"
    with FakeServer(handler=handler) as srv:
        agent = ChatApiAgent(
            {"base_url": f"{srv.url}/v1", "model": "m", "retries": 2, "local": True}
        )
        agent.sleep = lambda s: None  # type: ignore[attr-defined]
        run_episode(TicTacToe(), {"x": agent, "o": RandomAgent()}, seed=1, log_path=log3)
    retried = [e for e in events(log3) if e["type"] == "provider_error"]
    assert retried and retried[0]["code"] == "provider.rate_limited" and retried[0]["fix"]
    schema = json.loads(
        (ROOT / "specs" / "schemas" / "runlog.schema.json").read_text(encoding="utf-8")
    )
    assert "explanation" in schema["$defs"]["run_end"]["properties"]
    assert "code" in schema["$defs"]["agent_error"]["properties"]


class Answers(Agent):
    """A scripted judge that gives the listed answers in turn."""

    def __init__(self, answers: List[Any]) -> None:
        super().__init__()
        self.answers, self.requests = list(answers), []  # type: ignore[var-annotated]

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.requests.append(request)
        return {
            "action": self.answers.pop(0),
            "usage": {"input_tokens": 10, "output_tokens": 2, "cost_usd": 0.01},
        }


def test_ERR_011_judge_tries_once_more(tmp_path: Path) -> None:
    log = tmp_path / "g.jsonl"
    run_episode(TicTacToe(), {"x": RandomAgent(), "o": RandomAgent()}, seed=1, log_path=log)
    good = {"passed": True, "score": 1.0, "reason": "fine"}
    judge = Answers(["passed", good])
    (result,) = run_evaluators(log, [JudgeEvaluator({"rubric": "?"}, agent=judge)])
    assert result["passed"] is True and len(judge.requests) == 2
    assert "instead of a verdict" in judge.requests[1]["last_error"]
    assert '"passed": true or false or null' in judge.requests[1]["notes"][0]
    assert result["usage"] == {"input_tokens": 20, "output_tokens": 4, "cost_usd": 0.02}
    stubborn = Answers(["passed", "passed"])
    (failed,) = run_evaluators(log, [JudgeEvaluator({"rubric": "?"}, agent=stubborn)])
    assert failed["code"] == "evaluator.invalid_result" and "larger judge model" in failed["fix"]
    assert failed["error"].startswith("the judge did not give a valid verdict after two tries")


def test_ERR_012_evaluator_failures_in_the_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "s.yaml").write_text(
        "agentplay: 1\nname: j\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/minimax}\n  - {id: o, use: scripted/random}\n"
        "evaluators:\n  - {use: judge, config: {rubric: '?', agent: {use: scripted/random}}}\n",
        encoding="utf-8",
    )
    main(["play", "s.yaml"])
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if x.startswith("  judge: error: "))
    assert line.endswith("[evaluator.invalid_result]") and " -> use a larger judge model" in line
    assert not CLASS_NAME.search(line)


# ---------------- crashes (ERR-013) ----------------


def test_ERR_013_crashes_are_reported_as_bugs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplaykit.cli import main as cli
    from agentplaykit.core import runner

    monkeypatch.chdir(tmp_path)
    (tmp_path / "s.yaml").write_text(
        "agentplay: 1\nname: c\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/random}\n  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )

    def broken(self: Any, aid: str, reply: Dict[str, Any]) -> None:
        raise RuntimeError("internal oops")

    monkeypatch.setattr(runner._Episode, "record_usage", broken)
    assert main(["play", "s.yaml"]) == 1
    err = capsys.readouterr().err
    assert "error: an unexpected problem in AgentPlay: internal oops" in err
    assert f"agentplaykit {__version__}, log runs" in err and err.rstrip().endswith(
        "[internal.bug]"
    )
    assert "Traceback" not in err and "github.com/thetejasmagade/agentplay/issues" in err
    assert main(["--debug", "play", "s.yaml"]) == 1
    assert "Traceback" in capsys.readouterr().err
    assert cli.EXIT_RUN == 1


# ---------------- surfaces (ERR-014..016) ----------------


def _browser() -> bool:
    if not shutil.which("node"):
        return False
    return (
        subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0
    )


BANNER_JS = """
const {chromium} = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage(); const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await p.goto(process.argv[2]); await p.waitForTimeout(200);
  const why = await p.$('#why');
  const out = { errors, visible: await why.isVisible(), text: await why.innerText(),
    href: await p.getAttribute('#why a', 'href'),
    events: await p.$$eval('#events li, #actions li', els => els.map(e => e.textContent)) };
  await p.keyboard.press('End'); await p.waitForTimeout(100);
  out.last = await p.$$eval('#actions li', els => els.map(e => e.textContent));
  console.log(JSON.stringify(out)); await b.close();
})();
"""


@pytest.mark.skipif(not _browser(), reason="needs node with the playwright package")
def test_ERR_014_banner_and_turn_list_in_the_browser(tmp_path: Path) -> None:
    log = tmp_path / "f.jsonl"
    run_episode(TicTacToe(), {"x": sloppy("word_only"), "o": RandomAgent()}, seed=3, log_path=log)
    page = write_run_page(log)
    script = tmp_path / "banner.js"
    script.write_text(BANNER_JS, encoding="utf-8")
    r = subprocess.run(
        ["node", str(script), page.as_uri()], capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["errors"] == [] and out["visible"]
    assert "x sent 3 rejected moves in a row" in out["text"] and "[world.rejected]" in out["text"]
    assert "Try: add wrap: [format_hints]" in out["text"]
    assert out["href"] == DOCS + "#world.rejected"
    assert any("[world.rejected]" in t for t in out["last"])


def test_ERR_014_viewer_code_is_present() -> None:
    js = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    assert "function renderWhy" in js and "function tryText" in js and "r.problems" in js


def test_ERR_015_summary_and_report_group_problems(tmp_path: Path) -> None:
    from agentplaykit.evals.summary import format_summary, run_many
    from agentplaykit.registry import Registry
    from agentplaykit.scenario import load_scenario

    (tmp_path / "word.py").write_text(AGENT_FILE, encoding="utf-8")
    s = tmp_path / "s.yaml"
    s.write_text(
        "agentplay: 1\nname: w\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: word.py:Word}\n  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    reg = Registry(entry_points=lambda group: [])
    summary = run_many(load_scenario(s, registry=reg), 3, out_dir=tmp_path / "runs", registry=reg)
    (group,) = summary["problems"]
    assert (group["code"], group["count"]) == ("world.rejected", 3)
    assert group["first"].endswith("w-0.jsonl") and group["fix"]
    assert "problems:  3x [world.rejected]" in format_summary(summary)
    report = build_report([tmp_path / "runs"])
    (rgroup,) = report["problems"]
    assert (rgroup["code"], rgroup["count"], rgroup["first"]) == ("world.rejected", 3, "w-0.jsonl")


def test_ERR_016_doctor_uses_codes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplaykit.cli import main as cli

    real = cli.metadata.version

    def version(dist: str) -> str:
        if dist in ("anthropic", "mcp", "transformers", "huggingface_hub", "torch"):
            raise cli.metadata.PackageNotFoundError(dist)
        return real(dist)

    monkeypatch.setattr(cli.metadata, "version", version)
    monkeypatch.setattr("shutil.which", lambda name: None)
    main(["doctor"])
    out = capsys.readouterr().out
    assert (
        'optional extra mcp: not installed -> pip install "agentplaykit[mcp]" [config.missing_extra]'
        in out
    )
    assert (  # installed by default (ADR-0014), so its fix is not the extra
        "Anthropic SDK: not installed (only the anthropic agent needs it) -> pip install anthropic"
        in out
    )
    assert "no Docker or Podman" in out and "[environment.runtime_missing]" in out


# ---------------- docs, golden texts, old logs (ERR-017..019) ----------------


def test_ERR_017_every_code_has_a_section() -> None:
    page = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    for code in CATALOG:
        assert f"### {code} {{#{code}}}" in page, code
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "troubleshooting.md" in nav
    assert all(record(code, "x")["docs"] == f"{DOCS}#{code}" for code in CATALOG)


def test_ERR_018_golden_texts(tmp_path: Path) -> None:
    log = tmp_path / "g.jsonl"
    with FakeServer((429, {}, json.loads(body("openrouter_429_upstream.json")))) as srv:
        agent = chat(srv.url, model="google/gemma-4-31b-it:free")
        run_episode(TicTacToe(), {"x": agent, "o": RandomAgent()}, seed=1, log_path=log)
    x = events(log)[-1]["explanation"]
    assert x["code"] == "provider.rate_limited"
    assert x["what"].startswith(
        f"x's model service failed: 429 from {srv.url}/v1/chat/completions: Provider returned "
        "error (Google AI Studio: google/gemma-4-31b-it:free is temporarily rate-limited "
        "upstream. Please retry shortly"
    )
    assert len(x["what"]) <= 300 and x["what"].endswith("...")  # ERR-003's cap
    assert error_text(body("openrouter_429_upstream.json")) == (
        "Provider returned error (Google AI Studio: google/gemma-4-31b-it:free is temporarily "
        "rate-limited upstream. Please retry shortly, or add your own key to accumulate your rate "
        "limits: https://openrouter.ai/settings/integrations)"
    )
    assert x["fix"] == (
        "free models have tight rate limits: wait a minute, pick another :free model, or add "
        "credits to raise the free limits"
    )


def test_ERR_019_old_logs_still_work(tmp_path: Path) -> None:
    old = [
        {"type": "agent_error", "message": "agent raised KeyError: 'x'"},
        {"type": "agent_error", "message": "could not find a JSON reply"},
        {"type": "provider_error", "message": "429 from https://x/v1/chat/completions: slow"},
        {"type": "step_result", "ok": False, "error": "taken"},
        {
            "type": "run_end",
            "reason": "aborted",
            "error": "provider failed for x: 401 from https://x: no",
        },
        {"type": "run_end", "reason": "world_error", "error": "w.apply raised ValueError: v"},
        {"type": "run_end", "reason": "finished"},
    ]
    codes = [infer_code(e) for e in old]
    assert codes == [
        "agent.crashed", "agent.format", "provider.rate_limited", "world.rejected",
        "provider.auth", "world.bug", "unknown",
    ]  # fmt: skip
    assert run_problem({"type": "run_end", "reason": "finished"}) is None
    assert run_problem(old[4])["code"] == "provider.auth"  # type: ignore[index]
    log = tmp_path / "old.jsonl"
    run_episode(TicTacToe(), {"x": sloppy("word_only"), "o": RandomAgent()}, seed=1, log_path=log)
    lines = []
    for line in log.read_text(encoding="utf-8").splitlines():  # strip every SPEC-023 field
        e = json.loads(line)
        for key in ("code", "fix", "explanation"):
            e.pop(key, None)
        lines.append(json.dumps(e))
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_run_page(log)
    report = build_report([log])
    assert report["problems"][0]["code"] == "world.rejected"
    assert group_errors([({"code": "a.b"}, "l1"), ({"code": "a.b"}, "l2")])[0]["count"] == 2
    assert sys.version_info >= (3, 8)
