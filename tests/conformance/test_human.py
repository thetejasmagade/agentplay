# SPDX-License-Identifier: MIT
"""SPEC-027: play it yourself (the `human` agent)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest

import agentplaykit.agents.human as human
from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.human import HumanAgent, draw, read_move
from agentplaykit.cli.main import main
from agentplaykit.core import Agent, AgentError, run_episode
from agentplaykit.envs.chess import Chess
from agentplaykit.envs.rps import RPS
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.report import competitor_key
from agentplaykit.registry import REGISTRY

TTT = """\
agentplay: 1
name: ttt
seed: 1
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/random}
  - {id: o, use: scripted/random}
"""


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def events(path: Any) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]


def typing(lines: List[str]) -> Callable[[str], str]:
    """A person typing these lines, one per prompt; then Ctrl+D."""
    it: Iterator[str] = iter(lines)

    def ask(prompt: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def person(
    lines: List[str], config: Optional[Dict[str, Any]] = None
) -> Tuple[HumanAgent, List[str]]:
    shown: List[str] = []
    return HumanAgent(config or {}, ask=typing(lines), show=shown.append), shown


def keyboard(monkeypatch: pytest.MonkeyPatch, lines: List[str]) -> List[str]:
    """Typed input for the CLI: a terminal that types these lines."""
    monkeypatch.setattr(human, "is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", typing(lines))
    return lines


class Talker(Agent):
    """Plays the first legal move, with a secret plan and a public message."""

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "action": request["actions"][0],
            "reasoning": "SECRET-PLAN",
            "say": [{"to": "*", "text": "your move"}],
        }


def play(agents: Dict[str, Agent], world: Any = None, seed: int = 1) -> List[Dict[str, Any]]:
    world = world or TicTacToe()
    for agent in agents.values():
        if isinstance(agent, HumanAgent):
            agent.see_world(world.describe())
    run_episode(world, agents, seed=seed, log_path="run.jsonl")
    return events("run.jsonl")


# ---- the agent ----


def test_HUM_001_builtin_name_cost_and_capabilities() -> None:
    entry = REGISTRY.find("agent", "human")
    assert entry is not None and REGISTRY.load(entry) is HumanAgent
    agent, _ = person([], {"name": "tejas"})
    assert agent.model == "tejas" and agent.capabilities()["human"] is True
    assert person([])[0].model == "you"
    for bad in ("", 3, "x" * 41):
        with pytest.raises(ConfigError, match='"name"'):
            HumanAgent({"name": bad}, ask=typing([]))
    with pytest.raises(ConfigError, match='"interface"'):
        HumanAgent({"interface": "phone"}, ask=typing([]))
    assert competitor_key({"use": "human", "model": "tejas"}) == "human:tejas"
    agent, _ = person(["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    evs = play({"x": agent, "o": Talker()})
    usage = [e for e in evs if e["type"] == "usage" and e["agent"] == "x"]
    assert usage and all(e["cost_usd"] == 0 and not e.get("input_tokens") for e in usage)
    assert not [e for e in evs if e["type"] == "warning"]  # cost is known: zero


def test_HUM_002_shown_only_the_request() -> None:
    agent, shown = person(["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    play({"x": agent, "o": Talker()})
    text = "\n".join(shown)
    assert "you are x" in text and "Tic-tac-toe on a 3x3 board" in text  # rules, once
    assert text.count("Tic-tac-toe on a 3x3 board") == 1
    assert "o: your move" in text  # its inbox
    assert "SECRET-PLAN" not in text  # never another agent's reasoning


def test_HUM_003_input_refused_by_the_agent() -> None:
    agent, shown = person(["hello", "9", "4", "I take 8", "2", "6", "1", "3", "5", "7"])
    evs = play({"x": agent, "o": Talker()})
    text = "\n".join(shown)
    assert "hello is not a legal move; legal moves: 0 1 2 3 4 5 6 7 8" in text
    assert "9 is not a legal move" in text
    mine = [e for e in evs if e.get("agent") == "x"]
    assert not [e for e in mine if e["type"] == "agent_error"]
    assert all(e["ok"] for e in mine if e["type"] == "step_result")  # never illegal
    actions = [e["action"] for e in mine if e["type"] == "action"]
    assert actions[:2] == [4, 8]  # "I take 8" read as prose (SPEC-025 REL-006)
    assert read_move("e4", ["e4", "d4"]) == "e4"
    with pytest.raises(AgentError, match="names both"):
        read_move("e4 or d4", ["e4", "d4"])
    schema = {"type": "integer", "minimum": 1, "maximum": 5}
    assert read_move("3", schema) == 3
    text = {"type": "string", "minLength": 1, "maxLength": 10}
    assert read_move(" 144 ", text) == "144"  # free text stays text, even a number
    with pytest.raises(AgentError, match="not a legal move"):
        read_move("x" * 11, text)
    with pytest.raises(AgentError, match="not a legal move"):
        read_move("9", schema)


def test_HUM_004_messages_with_a_move() -> None:
    agent, shown = person(["> good luck", ">@o just you", "4", "0", "8", "2", "6", "1", "3"])
    evs = play({"x": agent, "o": Talker()})
    sent = [e for e in evs if e["type"] == "message" and e["from"] == "x"]
    assert [(m["to"], m["text"]) for m in sent] == [("*", "good luck"), ("o", "just you")]
    assert sent[0]["step"] == 0  # sent with the first move
    assert "  (sent with your move)" in shown


def test_HUM_005_resign_and_ctrl_c(monkeypatch: pytest.MonkeyPatch) -> None:
    agent, _ = person(["4", "resign"])
    evs = play({"x": agent, "o": Talker()})
    forfeit = [e for e in evs if e["type"] == "forfeit"]
    assert forfeit == [{**forfeit[0], "agent": "x", "reason": "resigned"}]
    end = evs[-1]
    assert end["reason"] == "forfeit" and end["outcome"]["winners"] == ["o"]
    assert end["explanation"]["what"] == "x resigned"
    Path("s.yaml").write_text(TTT, encoding="utf-8")
    keyboard(monkeypatch, [])  # Ctrl+D at the first prompt stops the run, as Ctrl+C does

    def interrupt(prompt: str) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)
    assert main(["play", "s.yaml", "--human", "x"]) == 130


# ---- the terminal ----


def test_HUM_006_drawing_and_commands() -> None:
    lines = draw(
        {"board": [None, "x", None, None, "o", None, None, None, None], "you": "o"},
        [0, 2, 3, 5, 6, 7, 8],
        TicTacToe().describe(),
    )
    assert lines[:3] == ["   0 | x | 2", "   3 | o | 5", "   6 | 7 | 8"]
    assert "you: o" in lines
    chess = Chess()
    chess.reset(1)
    white = draw(chess.observe("white"), chess.actions("white"), chess.describe())
    assert white[0] == "  8  r n b q k b n r" and white[7] == "  1  R N B Q K B N R"
    assert white[8] == "     a b c d e f g h" and not any("fen" in x for x in white)
    black = draw(chess.observe("black"), chess.actions("black"), chess.describe())
    assert black[0] == "  1  R N B K Q B N R" and black[8] == "     h g f e d c b a"
    rps = draw({"round": 1}, ["rock", "paper", "scissors"], RPS().describe())
    assert rps == ["{", '  "round": 1', "}"]  # no grid view: JSON
    many = [f"m{i}" for i in range(41)]
    agent, shown = person(["?", "rules", "m40"])
    request = {"agent_id": "a", "observation": {}, "actions": many, "rules": "RULES-TEXT"}
    assert agent.act(request)["action"] == "m40"
    assert "41 legal moves; type ? to list them" in shown
    assert "legal moves: " + " ".join(many) in shown  # after ?
    assert shown.count("RULES-TEXT") == 2  # at the start and after `rules`
    assert any("your move" in s for s in shown) is False  # the prompt goes to input()


def test_HUM_007_no_terminal(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setattr(human, "is_terminal", lambda: False)
    Path("s.yaml").write_text(TTT, encoding="utf-8")
    assert main(["play", "s.yaml", "--human"]) == 2
    err = capsys.readouterr().err
    assert "needs a terminal" in err and "--live" in err and "[human.no_terminal]" in err
    assert not Path("runs/ttt-1.jsonl").exists()  # stopped before the first turn


# ---- running ----


def test_HUM_012_play_human(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    """`play s.yaml --human o` in the terminal (SPEC-007 CLI-021)."""
    Path("s.yaml").write_text(TTT, encoding="utf-8")
    keyboard(monkeypatch, ["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    assert main(["play", "s.yaml", "--human", "o"]) == 0
    start = events("runs/ttt-1.jsonl")[0]
    seats = {a["id"]: a for a in start["agents"]}
    assert seats["o"]["kind"] == "human" and seats["x"]["kind"] == "scripted"
    keyboard(monkeypatch, ["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    assert main(["play", "s.yaml", "--human"]) == 0  # default: the first agent
    assert {a["id"]: a["kind"] for a in events("runs/ttt-1.jsonl")[0]["agents"]}["x"] == "human"
    capsys.readouterr()
    assert main(["play", "s.yaml", "--human", "z"]) == 2
    err = capsys.readouterr().err
    assert '--human names agent "z", but the agents are x, o' in err
    keyboard(monkeypatch, ["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    assert main(["play", "--human"]) == 0  # the demo: you are o against minimax
    out = capsys.readouterr().out
    assert "you play o against a perfect player" in out and "tic-tac-toe: you are o." in out
    assert "the game is over:" in out
    direct = TTT.replace("{id: o, use: scripted/random}", "{id: o, use: human}")
    Path("d.yaml").write_text(direct, encoding="utf-8")
    keyboard(monkeypatch, ["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    assert main(["play", "d.yaml"]) == 0


def test_HUM_013_time_limit_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    Path("s.yaml").write_text(TTT, encoding="utf-8")
    moves = ["4", "0", "8", "2", "6", "1", "3", "5", "7"]
    keyboard(monkeypatch, moves)
    assert main(["play", "s.yaml", "--human"]) == 0
    assert events("runs/ttt-1.jsonl")[0]["limits"]["max_seconds"] is None
    Path("t.yaml").write_text(TTT + "limits: {max_seconds: 900}\n", encoding="utf-8")
    keyboard(monkeypatch, moves)
    assert main(["play", "t.yaml", "--human"]) == 0
    assert events("runs/ttt-1.jsonl")[0]["limits"]["max_seconds"] == 900
    keyboard(monkeypatch, moves * 2)
    assert main(["play", "s.yaml", "--human", "--runs", "2", "--out", "many"]) == 0
    logs = sorted(Path("many").glob("*.jsonl"))
    assert len(logs) == 2 and all(events(p)[-1]["type"] == "run_end" for p in logs)


def test_HUM_014_refused_where_many_games_play(tmp_path: Path, capsys: Any) -> None:
    from agentplaykit import bench, experiments, modelcheck
    from agentplaykit.evals.tournament import run_tournament
    from agentplaykit.scenario import ScenarioError, load_scenario

    Path("ttt.yaml").write_text(TTT, encoding="utf-8")
    Path("exp.yaml").write_text(
        "agentplay: 1\nexperiment: e\nscenarios: [ttt.yaml]\nseeds: 1\nseating: all\n"
        "entrants:\n  - {name: me, use: human}\n  - {name: bot, use: scripted/random}\n",
        encoding="utf-8",
    )
    with pytest.raises(experiments.ExperimentError) as exp_err:
        experiments.load_experiment("exp.yaml")
    assert exp_err.value.problems[0].code == "human.not_here"
    assert main(["experiment", "run", "exp.yaml"]) == 2
    assert "[human.not_here]" in capsys.readouterr().err and not Path("runs/e").exists()
    with pytest.raises(bench.BenchError) as check_err:
        modelcheck.check_model({"use": "human"}, echo=lambda _: None)
    assert check_err.value.problems[0].code == "human.not_here"
    assert main(["bench", "run", "agentplay-basics", "--agent", "human"]) == 2
    assert "[human.not_here]" in capsys.readouterr().err
    Path("t.yaml").write_text(
        "agentplay: 1\nname: t\nseed: 1\nworld: {use: tic-tac-toe}\n"
        "tournament:\n  roles: [x, o]\n  entrants:\n    - {name: me, use: human}\n"
        "    - {name: bot, use: scripted/random}\n",
        encoding="utf-8",
    )
    with pytest.raises(ScenarioError) as t_err:
        run_tournament(load_scenario("t.yaml"), echo=lambda _: None)
    assert t_err.value.problems[0].code == "human.not_here"
    assert main(["play", "t.yaml"]) == 2
    assert "[human.not_here]" in capsys.readouterr().err


def test_HUM_015_log_and_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.evals.report import build_report
    from agentplaykit.viewer import write_run_page

    text = TTT.replace("seed: 1\n", "seed: 1\nevaluators: [{use: behaviour}, {use: strategy}]\n")
    Path("s.yaml").write_text(text, encoding="utf-8")
    keyboard(monkeypatch, ["4", "0", "8", "2", "6", "1", "3", "5", "7"])
    assert main(["play", "s.yaml", "--human", "x", "--no-open"]) == 0
    evs = events("runs/ttt-1.jsonl")
    me = next(a for a in evs[0]["agents"] if a["id"] == "x")
    assert me["use"] == "human" and me["model"] == "you" and me["capabilities"]["human"]
    assert all(e["reasoning"] is None for e in evs if e["type"] == "action" and e["agent"] == "x")
    keys = {
        c["key"] for w in build_report(["runs/ttt-1.jsonl"])["worlds"] for c in w["competitors"]
    }
    assert "human:you" in keys
    assert write_run_page(Path("runs/ttt-1.jsonl")).is_file()


def test_HUM_016_guide() -> None:
    root = Path(__file__).resolve().parents[2]
    guide = (root / "docs" / "guides" / "play-yourself.md").read_text(encoding="utf-8")
    for heading in (
        "## Tic-tac-toe in the terminal",
        "## Chess in the browser",
        "## What you see, and what you do not",
        "## Terminal commands",
    ):
        assert heading in guide
    assert "agentplaykit play --human" in guide and "scripted/chess" in guide
    assert "--live" in guide and "examples/chess/vs-level-1.yaml" in guide
    assert (root / "examples" / "chess" / "vs-level-1.yaml").is_file()
    for command in ("`?`", "`rules`", "`> text`", "`>@id text`", "`resign`", "Ctrl+C"):
        assert command in guide
    nav = (root / "mkdocs.yml").read_text(encoding="utf-8")
    assert "guides/play-yourself.md" in nav


# ---- the browser (HUM-008..011) ----


def wait_for_turn(desk: Any, step: Optional[int] = None, timeout: float = 10) -> Dict[str, Any]:
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        turn = desk.pending()["turn"]
        if turn is not None and (step is None or turn["step"] != step):
            return dict(turn)
        time.sleep(0.01)
    raise AssertionError("no human turn arrived")


class LiveGame:
    """A tic-tac-toe game in a thread: a browser human (x) against Talker (o), with its live
    server, as `play --human --live` sets it up."""

    def __init__(self, tmp: Path, world: Any = None, grace: float = 5) -> None:
        import threading

        from agentplaykit.agents.human import Desk
        from agentplaykit.viewer.live import LiveServer

        self.log = tmp / "live.jsonl"
        self.desk = Desk()
        self.server = LiveServer([self.log], desk=self.desk, grace=grace)
        self.url = self.server.start()
        self.port = self.server.address[1]
        self.world = world or TicTacToe()
        me = HumanAgent({"interface": "browser"}, desk=self.desk)
        me.see_world(self.world.describe())
        self.thread = threading.Thread(
            target=run_episode,
            args=(self.world, {"x": me, "o": Talker()}),
            kwargs={"seed": 3, "log_path": self.log},
            daemon=True,
        )
        self.thread.start()

    def move(
        self,
        body: Any,
        *,
        origin: Optional[str] = "own",
        ctype: str = "application/json",
        host: Optional[str] = None,
        path: str = "move",
        raw: Optional[bytes] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = raw if raw is not None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": ctype, "Content-Length": str(len(data))}
        if origin is not None:
            headers["Origin"] = f"http://127.0.0.1:{self.port}" if origin == "own" else origin
        if host is not None:
            headers["Host"] = host
        token = self.url.rstrip("/").rsplit("/", 1)[1]
        conn.request("POST", f"/{token}/{path}", body=data, headers=headers)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8")
        try:
            return resp.status, json.loads(text)
        except ValueError:
            return resp.status, {"text": text}

    def get(self, path: str) -> Tuple[int, Any]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        token = self.url.rstrip("/").rsplit("/", 1)[1]
        conn.request("GET", f"/{token}/{path}")
        resp = conn.getresponse()
        text = resp.read().decode("utf-8")
        return resp.status, (json.loads(text) if resp.status == 200 else text)

    def finish(self) -> None:
        """Answer every remaining turn with its first legal move."""
        while self.thread.is_alive():
            turn = self.desk.pending()["turn"]
            if turn is None:
                self.thread.join(0.01)
                continue
            self.move({"agent": "x", "step": turn["step"], "action": turn["actions"][0]})
        self.server.wait_until_done(10)

    def close(self) -> None:
        self.desk.close()
        self.server.stop()


def test_HUM_008_chess_moves_by_squares(tmp_path: Path) -> None:
    from agentplaykit.agents.human import Desk

    chess = Chess()
    chess.reset(1)
    desk = Desk()
    me = HumanAgent({"interface": "browser"}, desk=desk)
    me.see_world(chess.describe())
    me.reset(1, "white")
    squares = me._clicks({"observation": chess.observe("white"), "actions": chess.actions("white")})
    assert squares["squares"]["e2e4"] == "e4" and squares["squares"]["g1f3"] == "Nf3"
    assert set(squares["squares"].values()) == set(chess.actions("white"))
    from agentplaykit.envs.chess import Position

    promo = "8/P7/8/8/8/8/8/k6K w - - 0 1"  # a7 promotes; to a queen or rook gives check
    legal = [Position(promo).san(m) for m in Position(promo).legal()]
    moves = me._clicks({"observation": {"fen": promo}, "actions": legal})
    four = sorted((k, v) for k, v in moves["squares"].items() if k.startswith("a7a8"))
    assert four == [("a7a8b", "a8=B"), ("a7a8n", "a8=N"), ("a7a8q", "a8=Q+"), ("a7a8r", "a8=R+")]
    assert TicTacToe().describe()["view"]["type"] == "grid"  # cells are clickable (indices)
    page = (Path(human.__file__).parent.parent / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    for needed in ("play-moves", "play-say", "play-resign", "squares", "Promote to which piece?"):
        assert needed in page


def test_HUM_009_hidden_until_the_end(tmp_path: Path) -> None:
    from agentplaykit.viewer.live import hide

    seats = {"x"}
    assert hide({"type": "observation", "agent": "o", "data": {"a": 1}, "seen": {}}, seats) == {
        "type": "observation",
        "agent": "o",
        "data": None,
        "hidden": True,
    }
    assert hide({"type": "observation", "agent": "x", "data": {"a": 1}}, seats)["data"] == {"a": 1}
    assert hide({"type": "action", "agent": "o", "reasoning": "plan"}, seats)["reasoning"] is None
    private = {"type": "message", "from": "o", "to": "z", "text": "secret"}
    assert hide(private, seats) is None
    assert hide({**private, "to": "x"}, seats) == {**private, "to": "x"}
    assert hide({**private, "to": "*"}, seats) is not None
    assert hide({"type": "message_dropped", "from": "o", "to": "z", "text": "t"}, seats) is None
    game = LiveGame(tmp_path)
    try:
        import threading

        from .test_viewer import SSE

        got: List[Any] = []
        reader = threading.Thread(target=lambda: got.extend(SSE(game.url, 30).events()))
        reader.start()
        game.finish()
        reader.join(30)
    finally:
        game.close()
    runs = [i for i, (name, _) in enumerate(got) if name == "run"]
    assert len(runs) == 2  # the game, then the whole run again after run_end
    during = [d for name, d in got[runs[0] + 1 : runs[1]] if name == "message"]
    after = [d for name, d in got[runs[1] + 1 :] if name == "message"]
    assert during[-1]["type"] == "run_end"
    assert not [d for d in during if d.get("reasoning") == "SECRET-PLAN"]
    assert all(
        d["data"] is None for d in during if d["type"] == "observation" and d["agent"] == "o"
    )
    assert after == events(game.log)  # the full replay after the end
    assert any(d.get("reasoning") == "SECRET-PLAN" for d in after)


def test_HUM_010_an_answered_turn_is_no_longer_pending() -> None:
    """Between an accepted move and the agent waking, the page must not see that turn again."""
    import threading

    from agentplaykit.agents.human import Desk

    desk = Desk()
    desk.seat("x")
    got: List[Dict[str, Any]] = []
    waiter = threading.Thread(
        target=lambda: got.append(desk.post({"agent_id": "x", "step": 0, "actions": ["a"]}))
    )
    with desk.lock:  # hold the lock so the waiting agent cannot clear the turn itself
        waiter.start()
        desk.lock.wait(5)  # released while post() adds its turn
        assert desk.turn is not None
        assert desk.submit({"agent": "x", "step": 0, "action": "a"}) == (200, "ok")
        assert desk.turn is None
        assert desk.submit({"agent": "x", "step": 0, "action": "a"})[0] == 409
    waiter.join(5)
    assert got == [{"action": "a"}]


def test_HUM_010_turn_and_move_endpoints(tmp_path: Path) -> None:
    game = LiveGame(tmp_path)
    try:
        turn = wait_for_turn(game.desk)
        status, seen = game.get("turn")
        assert status == 200 and seen["human"] == ["x"] and seen["turn"]["agent"] == "x"
        assert seen["turn"]["actions"] == list(range(9)) and "rules" in seen["turn"]
        ok = {"agent": "x", "step": turn["step"], "action": 4}
        refused = [
            game.move(ok, origin=None),  # no Origin: not from the page
            game.move(ok, origin="http://evil.example.com"),
            game.move(ok, origin="http://127.0.0.1:1"),
            game.move(ok, ctype="text/plain"),  # a simple cross-site form post
            game.move(ok, raw=b"{" + b" " * (64 * 1024) + b"}"),
            game.move(ok, host="evil.example.com"),
            game.move(ok, path="events"),
            game.move(None, raw=b"not json"),
            game.move({**ok, "step": turn["step"] + 1}),
            game.move({**ok, "agent": "o"}),
            game.move({**ok, "action": 99}),
            game.move({**ok, "say": "hi"}),
            game.move({"agent": "x", "step": turn["step"]}),
        ]
        assert [s for s, _ in refused] == [
            403,
            403,
            403,
            415,
            413,
            403,
            405,
            400,
            409,
            409,
            422,
            400,
            400,
        ]
        assert "not a legal move" in refused[10][1]["reason"]
        assert game.desk.pending()["turn"] == turn  # nothing changed
        status, answer = game.move({**ok, "say": [{"to": "*", "text": "hi"}]})
        assert (status, answer) == (200, {"ok": True, "reason": "ok"})
        assert game.move(ok)[0] == 409  # the same move twice
        nxt = wait_for_turn(game.desk, turn["step"])
        assert game.move({"agent": "x", "step": nxt["step"], "resign": True})[0] == 200
        game.thread.join(10)
    finally:
        game.close()
    evs = events(game.log)
    assert [e for e in evs if e["type"] == "message" and e["from"] == "x"][0]["text"] == "hi"
    assert [e["reason"] for e in evs if e["type"] == "forfeit"] == ["resigned"]


def test_HUM_011_server_waits_for_the_person(tmp_path: Path) -> None:
    import time

    game = LiveGame(tmp_path, grace=0.05)
    try:
        wait_for_turn(game.desk)
        time.sleep(0.5)  # ten times the grace period
        assert not game.server.wait_until_done(0)
        assert game.get("turn")[0] == 200
        game.finish()
        assert game.server.wait_until_done(5)  # VWR-025 once the run has ended
    finally:
        game.close()


def test_HUM_008_009_play_in_a_browser(tmp_path: Path) -> None:
    from .test_viewer_browser import _browser_available, browse

    if not _browser_available():
        pytest.skip("needs node with the playwright package")
    game = LiveGame(tmp_path, grace=10)
    try:
        out = browse("human", game.url)
        game.thread.join(10)
    finally:
        game.close()
    assert out["errors"] == []
    assert "finished" in out["finalResult"] and not out["playVisible"]
    assert out["buttons"] == 1 and out["clicked"] >= 1  # a move button, then board cells
    moves = [e for e in events(game.log) if e["type"] == "action" and e["agent"] == "x"]
    assert len(moves) == out["moves"]
    assert "hello from the page" in out["chat"]  # the message went with the first move
    assert out["hiddenSeen"] and not out["leakedReasoning"]  # HUM-009, while playing
    assert out["revealed"]  # the full replay once the game is over


def test_HUM_012_play_human_live_from_the_command_line(tmp_path: Path) -> None:
    """`play --human --live` with no terminal: the person plays through the page's endpoints
    (SPEC-007 CLI-021)."""
    import http.client
    import re
    import subprocess
    import sys
    import time

    proc = subprocess.Popen(
        [sys.executable, "-m", "agentplaykit", "play", "--human", "--live", "--no-open"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,  # no terminal: fine in the browser (HUM-007 is terminal only)
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        url = ""
        head: List[str] = []
        for _ in range(5):
            head.append(proc.stdout.readline())
            m = re.search(r"(http://127\.0\.0\.1:(\d+)/([A-Za-z0-9_-]+)/)", head[-1])
            if m:
                url, port, token = m.group(1), int(m.group(2)), m.group(3)
                break
        assert url
        import threading

        from .test_viewer import SSE

        page: List[Any] = []  # a connected page, as a person has one open
        reader = threading.Thread(target=lambda: page.extend(SSE(url, 60).events()), daemon=True)
        reader.start()
        played = 0
        deadline = time.monotonic() + 30
        while proc.poll() is None and time.monotonic() < deadline:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", f"/{token}/turn")
                turn = json.loads(conn.getresponse().read())["turn"]
            except (OSError, ValueError):
                break  # the server stopped: the game is over
            if turn is None:
                time.sleep(0.02)
                continue
            assert turn["agent"] == "o"  # the demo: you are o
            body = json.dumps({"agent": "o", "step": turn["step"], "action": turn["actions"][0]})
            conn.request(
                "POST",
                f"/{token}/move",
                body=body,
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
            )
            assert conn.getresponse().status == 200
            played += 1
        proc.wait(60)  # then read through the same buffered stream readline() used
        out, err = proc.stdout.read(), (proc.stderr.read() if proc.stderr else "")
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    assert played >= 1 and "play your moves in the page" in "".join(head) + out
    reader.join(10)
    assert [name for name, _ in page][-1] == "end"
    start = events(next((tmp_path / "runs").glob("*.jsonl")))[0]
    assert {a["id"]: a["kind"] for a in start["agents"]} == {"x": "scripted", "o": "human"}
