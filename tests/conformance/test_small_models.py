# SPDX-License-Identifier: MIT
"""SPEC-025: small-model reliability (constrained output and lenient reading)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.prompting import parse_text_reply, reply_schema
from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import AgentError, ProviderError, read_log, run_episode
from agentplaykit.core.log import validate_log
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.behaviour import BehaviourEvaluator
from agentplaykit.evals.report import competitor_key
from agentplaykit.registry import REGISTRY, Registry
from agentplaykit.scenario import ScenarioError, load_scenario, prepare
from agentplaykit.testkit import SloppyModel

from .fakes import FakeServer

REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9},
    "actions": [0, 4, 8],
    "rules": "Tic-tac-toe.",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {},
}


def chat(content: str = '{"action": 4}', tool: Any = None) -> Any:
    message: Dict[str, Any] = {"role": "assistant", "content": content}
    if tool is not None:
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"type": "function", "function": {"name": "act", "arguments": tool}}],
        }
    body = {"model": "m", "choices": [{"message": message}], "usage": {}}
    return (200, {}, body)


def agent(url: str, use: str = "chat_api", **config: Any) -> Any:
    registry = Registry(entry_points=lambda group: [])
    entry = registry.find("agent", use)
    assert entry is not None
    cls = registry.load(entry)
    return cls({"model": "m", "base_url": url + "/v1", "retries": 0, "api_key_env": None, **config})


def events(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ---------------- constrained output (REL-001..005) ----------------


@pytest.mark.parametrize("use", ["chat_api", "ollama", "openrouter"])
def test_REL_001_ADP_027_constrain_sends_a_schema(use: str) -> None:
    with FakeServer(chat()) as srv:
        reply = agent(srv.url, use, constrain=True).act(dict(REQUEST))
        body = srv.requests[0]["json"]
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["name"] == "reply"
    assert fmt["json_schema"]["schema"]["properties"]["action"]["enum"] == [0, 4, 8]
    assert reply["action"] == 4 and reply["meta"]["read"] == "json"


def test_REL_001_config_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match='both "constrain" and "json_mode"') as both:
        ChatApiAgent(
            {
                "model": "m",
                "base_url": "http://localhost:1/v1",
                "constrain": True,
                "json_mode": True,
            }
        )
    assert "use one" in both.value.fix
    with pytest.raises(ConfigError, match='"constrain" must be true or false'):
        ChatApiAgent({"model": "m", "base_url": "http://localhost:1/v1", "constrain": "yes"})
    scenario = tmp_path / "s.yaml"
    scenario.write_text(
        "agentplay: 1\nname: s\nworld: {use: tic-tac-toe}\nagents:\n"
        "  - {id: x, use: scripted/random, config: {constrain: true}}\n"
        "  - {id: o, use: scripted/random}\n",
        encoding="utf-8",
    )
    with pytest.raises(ScenarioError) as err:
        prepare(load_scenario(scenario), REGISTRY)
    text = str(err.value)
    assert 'does not support "constrain"' in text and "agents[0].config.constrain" in text
    assert "chat_api" in text and "ollama" in text


def test_REL_002_schema_shape_and_same_prompt() -> None:
    schema = reply_schema([0, 4, 8])
    assert list(schema["properties"]) == ["reasoning", "action", "say"]
    assert schema["required"] == ["action"] and schema["additionalProperties"] is False
    text_moves = {"type": "string", "maxLength": 50}
    assert reply_schema(text_moves)["properties"]["action"]["maxLength"] == 50
    assert reply_schema(text_moves)["properties"]["action"]["type"] == "string"
    with FakeServer(chat()) as srv:
        agent(srv.url).act(dict(REQUEST))
        agent(srv.url, constrain=True).act(dict(REQUEST))
        plain, constrained = (r["json"] for r in srv.requests)
    assert plain["messages"] == constrained["messages"]  # ADP-003: only the format changes
    assert "response_format" not in plain


def test_REL_003_tool_mode_requires_the_act_call() -> None:
    with FakeServer(chat(tool='{"action": 8}')) as srv:
        reply = agent(srv.url, tool_calls=True, constrain=True).act(dict(REQUEST))
        body = srv.requests[0]["json"]
    assert body["tool_choice"] == {"type": "function", "function": {"name": "act"}}
    params = body["tools"][0]["function"]["parameters"]
    assert params["properties"]["action"]["enum"] == [0, 4, 8]
    assert "response_format" not in body
    assert reply["action"] == 8 and reply["meta"]["read"] == "tool"


def test_REL_004_RPT_002_recorded_and_keyed_apart(tmp_path: Path) -> None:
    log = tmp_path / "c.jsonl"
    sloppy = SloppyModel({"constrain": True})
    run_episode(TicTacToe(), {"x": sloppy, "o": RandomAgent()}, seed=1, log_path=log)
    agents = {a["id"]: a for a in events(log)[0]["agents"]}
    assert agents["x"]["capabilities"]["constrained"] is True
    assert "constrained" not in agents["o"]["capabilities"]
    assert competitor_key(
        {"use": "ollama", "model": "q", "capabilities": {"constrained": True}}
    ) == ("ollama:q+constrained")
    wrapped = {
        "use": "ollama",
        "model": "q",
        "wrap": [{"name": "memory"}],
        "capabilities": {"constrained": True},
    }
    assert competitor_key(wrapped) == "ollama:q+memory+constrained"
    assert competitor_key({"use": "ollama", "model": "q", "capabilities": {}}) == "ollama:q"
    assert ChatApiAgent(
        {"model": "m", "base_url": "http://localhost:1/v1", "constrain": True}
    ).capabilities()["constrained"]


def test_REL_005_ERR_006_no_structured_output() -> None:
    old = (400, {}, {"error": {"message": "invalid response_format type: json_schema"}})
    with FakeServer(old) as srv, pytest.raises(ProviderError) as err:
        agent(srv.url, "ollama", constrain=True).act(dict(REQUEST))
    assert err.value.code == "provider.no_structured_output" and not err.value.retryable
    assert err.value.fix and "constrain" in err.value.fix and "Ollama, version 0.5" in err.value.fix
    # without constrain, the same answer is a plain bad request
    with FakeServer(old) as srv, pytest.raises(ProviderError) as plain:
        agent(srv.url, "ollama").act(dict(REQUEST))
    assert plain.value.code == "provider.bad_request"
    other = (400, {}, {"error": {"message": "model is required"}})
    with FakeServer(other) as srv, pytest.raises(ProviderError) as unrelated:
        agent(srv.url, "ollama", constrain=True).act(dict(REQUEST))
    assert unrelated.value.code == "provider.bad_request"


# ---------------- lenient reading (REL-006..010) ----------------


def read(text: str, actions: Any = None, strict: bool = False) -> Dict[str, Any]:
    return parse_text_reply(text, [0, 4, 8] if actions is None else actions, strict)


def test_REL_006_ADP_026_each_reading_in_order() -> None:
    assert read('{"action": 4}')["meta"]["read"] == "json"
    assert read('Here:\n```json\n{"action": 8}\n```')["meta"]["read"] == "text"
    assert read("4")["action"] == 4 and read("4")["meta"]["read"] == "bare"
    assert read('{"move": 4}') == {"action": 4, "meta": {"read": "other_key"}}
    assert read('{"Action": 8, "reasoning": "corner"}')["meta"]["read"] == "other_key"
    assert read('{"answer": "4"}')["action"] == 4  # numbers as text, as before
    assert read('{"action": [4]}') == {"action": 4, "meta": {"read": "list"}}
    assert read("I will take square 8 now.") == {"action": 8, "meta": {"read": "prose"}}
    # the readings of earlier versions come first
    assert read('{"move": 0} then {"action": 4}')["action"] == 4
    # a list that is itself a legal action stays as it is
    assert read('{"action": [1, 2]}', [[1, 2], [3]])["action"] == [1, 2]
    # two other keys are not clear, and prose with JSON in it is not read as prose
    with pytest.raises(AgentError):
        read('{"move": 4, "choice": 8}')
    with pytest.raises(AgentError):
        read('I like 4. {"note": "x"}')
    chess = ["e4", "Nf3", "O-O", "O-O-O", "Qxf7#"]
    assert read("Castling long: O-O-O.", chess)["action"] == "O-O-O"
    assert read("qxf7 mates", chess)["action"] == "Qxf7#"
    assert read("I play nf3+", chess)["action"] == "Nf3"
    with pytest.raises(AgentError):  # "e4" inside "Ne4" is not a whole word
        read("I play Ne4", ["e4", "d4"])


def test_REL_007_two_moves_named() -> None:
    with pytest.raises(AgentError) as err:
        read("rock beats scissors, so rock", ["rock", "paper", "scissors"])
    assert (
        str(err.value)
        == 'your reply names both "rock" and "scissors"; reply like {"action": "rock"}'
    )
    with pytest.raises(AgentError, match='names "rock", "paper" and "scissors"'):
        read("rock, paper or scissors?", ["rock", "paper", "scissors"])


def test_REL_008_strict_replies() -> None:
    for text in ('{"move": 4}', "I take 4"):
        with pytest.raises(AgentError, match="could not find a JSON reply"):
            read(text, strict=True)
    assert read('{"action": [4]}', strict=True)["action"] == [4]  # sent on as it is
    assert read('{"action": 4}', strict=True)["action"] == 4
    with FakeServer(chat("I take 4")) as srv:
        assert agent(srv.url).act(dict(REQUEST))["meta"]["read"] == "prose"
        with pytest.raises(AgentError):
            agent(srv.url, strict_replies=True).act(dict(REQUEST))
    with pytest.raises(ConfigError, match="strict_replies"):
        ChatApiAgent({"model": "m", "base_url": "http://localhost:1/v1", "strict_replies": 1})


def sloppy_log(tmp_path: Path) -> Path:
    log = tmp_path / "s.jsonl"
    x = SloppyModel({"mistakes": ["prose", "wrong_key"], "rate": 0.6})
    run_episode(RPS({"rounds": 6}), {"a": x, "b": RandomAgent()}, seed=2, log_path=log)
    return log


def test_REL_009_LOG_027_read_in_the_log(tmp_path: Path) -> None:
    log = sloppy_log(tmp_path)
    assert validate_log(log) == []
    actions = [e for e in events(log) if e["type"] == "action"]
    reads = {e["read"] for e in actions if e["agent"] == "a"}
    assert reads <= {"json", "other_key", "prose"} and len(reads) > 1
    assert all("read" not in e for e in actions if e["agent"] == "b")  # scripted agents


def test_REL_010_BHV_001_lenient_read_rate(tmp_path: Path) -> None:
    log = sloppy_log(tmp_path)
    evs = events(log)
    actions = [e for e in evs if e["type"] == "action" and e["agent"] == "a"]
    lenient = [e["seq"] for e in actions if e["read"] in ("other_key", "list", "prose")]
    result = BehaviourEvaluator().evaluate(read_log(log))
    rate = result["details"]["behaviours"]["a"]["lenient_read"]
    assert rate == {"true": len(lenient), "opportunities": len(actions), "evidence": lenient}
    assert "lenient_read" not in result["details"]["behaviours"]["b"]
    assert "lenient_read" in result["details"]["definitions"]


# ---------------- the sloppy model (REL-015) ----------------


def test_REL_015_SCF_008_sloppy_constrain_and_builtin_name() -> None:
    m = SloppyModel({"constrain": True, "rate": 1.0})
    assert m.mistakes == ["repeat"] and m.capabilities()["constrained"] is True
    m.reset(1, "x")
    for _ in range(5):
        assert m.act(dict(REQUEST))["meta"]["read"] == "json"
    entry = REGISTRY.find("agent", "testkit/sloppy")
    assert entry is not None and REGISTRY.load(entry) is SloppyModel
    ambiguous = SloppyModel({"mistakes": ["ambiguous"], "rate": 1.0, "recover_after": 9})
    with pytest.raises(AgentError, match="names both"):
        ambiguous.act(dict(REQUEST))


# ---------------- the model check (REL-011..014, CLI-020) ----------------

BAD_BOT = """# SPDX-License-Identifier: MIT
from agentplaykit.core import Agent


class Bad(Agent):
    def act(self, request):
        return {"action": "not a move"}
"""


def run_check(tmp_path: Path, agent: Dict[str, Any], **options: Any) -> Any:
    from agentplaykit.modelcheck import check_model

    lines: List[str] = []
    code, rows = check_model(agent, out=tmp_path / "mc", echo=lines.append, **options)
    return code, rows, "\n".join(lines)


def test_REL_011_variants_worlds_and_seeds(tmp_path: Path) -> None:
    from agentplaykit.modelcheck import ModelCheckError, variants

    code, rows, out = run_check(tmp_path, {"use": "testkit/sloppy", "config": {"rate": 0.4}})
    assert code == 0
    assert [r.label for r in rows] == ["as configured", "+format_hints", "+constrained"]
    assert all(r.games == 6 for r in rows)  # 3 worlds x 2 games (one in each role)
    logs = sorted((tmp_path / "mc" / "testkit-sloppy").rglob("*.jsonl"))
    assert len(logs) == 18
    starts = [json.loads(p.read_text(encoding="utf-8").splitlines()[0]) for p in logs]
    assert {s["world"]["name"] for s in starts} == {"tic-tac-toe", "rps", "chess"}
    opponents = {a["use"] for s in starts for a in s["agents"] if "name" not in a}
    assert opponents == {"scripted/random"}
    assert {s["seed"] for s in starts} == {1}  # fixed seeds: the same openings every time
    chess = next(s for s in starts if s["world"]["name"] == "chess")
    assert chess["world"]  # max_moves 10, stopped games go to material
    # a check again plays the same games (the logs are reused, EXP-008)
    again = run_check(tmp_path, {"use": "testkit/sloppy", "config": {"rate": 0.4}})[1]
    assert [(r.replies, r.legal_first) for r in again] == [(r.replies, r.legal_first) for r in rows]
    entrants, skipped = variants({"use": "scripted/random", "wrap": ["format_hints"]})
    assert [e["name"] for e in entrants] == ["as-configured"]
    assert "already uses format_hints" in skipped["+format_hints"]
    assert "does not support constrain" in skipped["+constrained"]
    entrants, _ = variants({"use": "ollama", "config": {"model": "q", "json_mode": True}})
    assert entrants[2]["config"] == {"model": "q", "constrain": True}  # json_mode dropped
    code, rows, _ = run_check(
        tmp_path, {"use": "testkit/sloppy"}, games=1, worlds=["rps"], workers=2
    )
    assert all(r.games == 2 for r in rows)
    with pytest.raises(ModelCheckError, match="unknown world go"):
        run_check(tmp_path, {"use": "testkit/sloppy"}, worlds=["go"])


def test_REL_012_plan_cost_and_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.modelcheck import priced, write_experiment

    _, _, out = run_check(tmp_path, {"use": "testkit/sloppy"}, worlds=["rps"])
    assert out.splitlines()[0] == (
        "model check: testkit/sloppy, 6 games (1 world x 2 games x 3 variants), local, cost $0"
    )
    assert priced({"use": "openai", "config": {"model": "m"}})
    assert priced({"use": "ollama", "config": {"model": "m", "price": {"input_per_mtok": 1}}})
    assert not priced({"use": "ollama", "config": {"model": "m"}})
    path = write_experiment(
        {"use": "openai", "config": {"model": "m"}}, [], ["rps"], 2, tmp_path / "e", 0.5
    )
    assert "max_total_cost_usd: 0.5" in path.read_text(encoding="utf-8")
    monkeypatch.setattr("agentplaykit.modelcheck.priced", lambda ref: True)
    _, _, out = run_check(tmp_path / "b", {"use": "testkit/sloppy"}, worlds=["rps"], budget=0.25)
    assert "at most $6.00" in out.splitlines()[0]
    assert "stops starting games at $0.25" in out.splitlines()[0]


def test_REL_013_table_recommendation_and_logs(tmp_path: Path) -> None:
    from agentplaykit.evals.report import build_report

    code, rows, out = run_check(
        tmp_path, {"use": "testkit/sloppy", "config": {"rate": 0.5, "recover_after": 2}}
    )
    header = next(line for line in out.splitlines() if line.startswith("variant"))
    for column in (
        "games",
        "moves",
        "readable",
        "legal 1st",
        "lenient",
        "forfeits",
        "s/move",
        "cost",
    ):
        assert column in header
    plain, _, constrained = rows
    assert constrained.readable == constrained.replies and constrained.lenient == 0
    assert plain.readable < plain.replies or plain.lenient > 0
    assert "Recommended: " in out and "In a scenario:" in out and "  - id: x" in out
    assert "    use: testkit/sloppy" in out
    folder = tmp_path / "mc" / "testkit-sloppy"
    assert f"agentplaykit report {folder}" in out
    report = build_report(sorted(folder.rglob("*.jsonl")))
    keys = {c["key"] for w in report["worlds"] for c in w["competitors"]}
    assert {"as-configured", "format-hints", "constrained"} <= keys


def test_REL_014_CLI_020_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from agentplaykit.cli.main import main

    bot = tmp_path / "bad_bot.py"
    bot.write_text(BAD_BOT, encoding="utf-8")
    code, rows, out = run_check(tmp_path, {"use": f"{bot}:Bad"}, worlds=["tic-tac-toe"], games=1)
    assert code == 1 and all(r.forfeits == r.games for r in rows)
    assert "cannot yet play reliably" in out
    assert "most common error: action must be a cell number 0-8, got 'not a move'" in out
    assert "try a larger model" in out
    good = main(
        [
            "model",
            "check",
            "--agent",
            "testkit/sloppy",
            "--worlds",
            "rps",
            "--games",
            "1",
            "--out",
            str(tmp_path / "cli"),
        ]
    )
    assert good == 0 and "Recommended:" in capsys.readouterr().out
    assert (
        main(
            [
                "model",
                "check",
                "--agent",
                f"{bot}:Bad",
                "--worlds",
                "rps",
                "--games",
                "1",
                "--out",
                str(tmp_path / "cli2"),
            ]
        )
        == 1
    )
    assert (
        main(
            [
                "model",
                "check",
                "--agent",
                "testkit/sloppy",
                "--worlds",
                "go",
                "--out",
                str(tmp_path / "cli3"),
            ]
        )
        == 2
    )
    assert "unknown world go" in capsys.readouterr().err
