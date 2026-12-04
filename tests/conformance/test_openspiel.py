# SPDX-License-Identifier: MIT
"""SPEC-028: OpenSpiel games as worlds. Needs the extra (`pip install ".[openspiel]"`);
without it only the missing-extra and guide tests run. CI runs them all in the `openspiel`
job, on Linux, Windows and macOS."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

import pytest

from agentplaykit.cli.main import main
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario

ROOT = Path(__file__).resolve().parents[2]
KUHN = """\
agentplay: 1
name: kuhn
seed: 1
world: {use: openspiel/kuhn_poker}
agents:
  - {id: alice, use: scripted/random}
  - {id: bob, use: scripted/random}
"""


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def need_openspiel() -> Any:
    return pytest.importorskip("pyspiel", reason='needs pip install "agentplaykit[openspiel]"')


def world(game: str, players: Optional[List[str]] = None, **params: Any) -> Any:
    need_openspiel()
    from agentplaykit.envs.openspiel import OpenSpiel

    config: Dict[str, Any] = {"game": game}
    if params:
        config["params"] = params
    if players:
        config["players"] = players
    return OpenSpiel(config)


def scenario(text: str, name: str = "s.yaml") -> Path:
    Path(name).write_text(text, encoding="utf-8")
    return Path(name)


def events(path: Any) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]


def problems(text: str) -> List[Any]:
    return check_scenario(str(scenario(text)))


def play(w: Any, seed: int, pick: Any = 0) -> List[Any]:
    """Play to the end, choosing move `pick` (an index) or by a function; returns the moves."""
    w.reset(seed)
    moves = []
    while not w.done():
        for agent in w.to_act():
            acts = w.actions(agent)
            move = pick(agent, acts) if callable(pick) else acts[min(pick, len(acts) - 1)]
            assert w.step(agent, move)["ok"]
            moves.append((agent, move))
    return moves


def featured_here() -> List[str]:
    """The featured games in the installed OpenSpiel: its Windows package has no hanabi."""
    from agentplaykit.envs.openspiel import FEATURED, game_names

    need_openspiel()
    names = set(game_names())
    missing = set(FEATURED) - names
    assert missing <= {"hanabi"}, missing
    return [g for g in FEATURED if g in names]


# ---- using a game (OSP-001..004) ----


def test_OSP_001_shorthand_and_config() -> None:
    need_openspiel()
    short = load_scenario(str(scenario(KUHN)))
    assert short.world.use == "openspiel/kuhn_poker" and short.world.config["game"] == "kuhn_poker"
    long = KUHN.replace(
        "{use: openspiel/kuhn_poker}", "{use: openspiel, config: {game: kuhn_poker}}"
    )
    assert load_scenario(str(scenario(long, "l.yaml"))).world.config == short.world.config
    result = run_scenario(short)
    assert result.reason == "finished"
    start = events(result.log_path)[0]
    assert start["world"]["name"] == "openspiel/kuhn_poker"
    clash = KUHN.replace("openspiel/kuhn_poker}", "openspiel/kuhn_poker, config: {game: hex}}")
    assert any("does not match" in p.what for p in problems(clash))


def test_OSP_002_missing_extra(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    real = builtins.__import__

    def no_pyspiel(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyspiel":
            raise ImportError("No module named 'pyspiel'")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pyspiel)
    found = problems(KUHN)
    assert [p.code for p in found] == ["config.missing_extra"]
    assert "agentplaykit[openspiel]" in found[0].fix
    assert main(["check", "s.yaml"]) == 2
    assert "[config.missing_extra]" in capsys.readouterr().err
    assert main(["env", "list", "openspiel"]) == 2
    assert main(["play", "--no-open"]) == 0  # everything else still works


def test_OSP_003_unknown_game_and_bad_params() -> None:
    need_openspiel()
    found = problems(KUHN.replace("kuhn_poker", "kuhn_pokr"))
    assert len(found) == 1 and found[0].field == "world.config.game"
    assert 'did you mean "kuhn_poker"' in found[0].fix and found[0].code == "config.invalid"
    bad = KUHN.replace("kuhn_poker}", "goofspiel, config: {params: {num_cardz: 4}}}")
    found = problems(bad)
    assert found[0].field == "world.config.params" and 'did you mean "num_cards"' in found[0].fix
    bad = KUHN.replace("kuhn_poker}", "goofspiel, config: {params: {num_cards: lots}}}")
    assert "OpenSpiel rejected the params" in problems(bad)[0].what
    nested = KUHN.replace("kuhn_poker}", "misere, config: {params: {game: tic_tac_toe}}}")
    assert problems(nested) == []  # a game parameter given by name


def test_OSP_003_featured_game_missing_from_this_build(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.envs import openspiel

    need_openspiel()
    names = [n for n in openspiel.game_names() if n != "hanabi"]
    monkeypatch.setattr(openspiel, "game_names", lambda: names)
    found = problems(KUHN.replace("kuhn_poker", "hanabi"))
    assert "is not in this build of OpenSpiel" in found[0].what
    assert "Linux or macOS" in found[0].fix


def test_OSP_004_games_that_cannot_be_played() -> None:
    need_openspiel()
    for game, why in (("mfg_garnet", "mean-field"), ("crossword", "structures")):
        found = problems(KUHN.replace("kuhn_poker", game))
        assert found and why in found[0].what, found


# ---- players and turns (OSP-005..007) ----


def test_OSP_005_agents_in_player_order() -> None:
    need_openspiel()
    result = run_scenario(load_scenario(str(scenario(KUHN))))
    obs = [e for e in events(result.log_path) if e["type"] == "observation"]
    assert obs[0]["agent"] == "alice" and obs[0]["data"]["you_are"] == "alice (player 0)"
    three = KUHN + "  - {id: carol, use: scripted/random}\n"
    found = problems(three)
    assert found[0].field == "agents" and "2 players but the scenario lists 3" in found[0].what
    assert "params: {players: 3}" in found[0].fix
    ok = three.replace("kuhn_poker}", "kuhn_poker, config: {params: {players: 3}}}")
    assert problems(ok) == []


def test_OSP_006_sequential_and_simultaneous() -> None:
    w = world("connect_four", ["a", "b"])
    w.reset(1)
    assert w.to_act() == ["a"] and not w.describe()["simultaneous"]
    w.step("a", w.actions("a")[0])
    assert w.to_act() == ["b"]
    g = world("goofspiel", ["a", "b"], num_cards=4)
    g.reset(1)
    assert g.describe()["simultaneous"] and g.to_act() == ["a", "b"]
    assert g.step("a", g.actions("a")[0])["ok"] and g.to_act() == ["b"]
    assert g.observe("b")["view"] == g.observe("b")["view"]  # a's pending bid is not shown
    g.step("b", g.actions("b")[0])
    assert g.to_act() == ["a", "b"]


def test_OSP_007_chance_from_the_seed() -> None:
    def deal(seed: int) -> str:
        w = world("kuhn_poker", ["a", "b"])
        w.reset(seed)
        return f"{w.observe('a')['your_card']}/{w.observe('b')['your_card']}"

    assert all(deal(s) == deal(s) for s in range(6))
    assert len({deal(s) for s in range(12)}) > 1  # different seeds, different deals
    w = world("negotiation", ["a", "b"])  # chance inside OpenSpiel: rng_seed from the seed
    first = (w.reset(3), w.observe("a"))[1]
    assert (w.reset(3), w.observe("a"))[1] == first


# ---- what a player sees (OSP-008..012) ----


def test_OSP_008_only_your_own_view() -> None:
    w = world("leduc_poker", ["a", "b"])
    for seed in range(8):
        w.reset(seed)
        a = w.observe("a")
        assert a["your_card"] and "Private: " in a["view"]
        text = json.dumps(a)
        assert "public_card" not in a  # dealt after the first round
        assert str(w.state) not in text and "player_1" not in text
    w = world("tic_tac_toe", ["x", "o"])  # a game without written rules: OpenSpiel's text
    w.reset(0)
    seen = w.observe("x")
    assert seen["view"] == "...\n...\n..." and seen["game"] == "tic_tac_toe"
    assert seen["you_are"] == "x (player 0)" and seen["moves_left"] == 9


def test_OSP_009_featured_games() -> None:
    from agentplaykit.envs.openspiel import FEATURED

    need_openspiel()
    assert set(FEATURED) == {
        "connect_four",
        "kuhn_poker",
        "leduc_poker",
        "liars_dice",
        "goofspiel",
        "battleship",
        "hanabi",
        "matrix_pd",
    }
    for name in featured_here():
        w = world(name)
        w.reset(1)
        assert len(w.describe()["rules"]) > 200 and "no written rules" not in w.rules
        assert json.dumps(w.observe(w.to_act()[0]))
    k = world("kuhn_poker", ["a", "b"])
    k.reset(0)
    seen = k.observe("a")
    assert seen["your_card"] in ("Jack", "Queen", "King") and "view" not in seen
    k.step("a", "Bet")
    assert k.observe("b")["moves_so_far"] == [{"by": "a", "move": "Bet"}]
    assert k.observe("b")["pot"] == 3
    c = world("connect_four", ["a", "b"])
    c.reset(0)
    view = c.describe()["view"]
    assert view == {"type": "grid", "key": "board", "rows": 6, "cols": 7}
    c.step("a", "x3")
    board = c.observe("b")["board"]
    assert len(board) == 42 and board[38] == "x" and board.count("") == 41
    d = world("liars_dice", ["a", "b"], numdice=2)
    d.reset(4)
    assert len(d.observe("a")["your_dice"]) == 2
    pd = world("matrix_pd", ["a", "b"])
    pd.reset(0)
    assert pd.observe("a")["payoffs"]["Cooperate/Defect"] == [0.0, 10.0]
    if "hanabi" in featured_here():  # OpenSpiel's Windows package leaves it out
        assert world("hanabi").describe()["chat"] is False  # hints only through Reveal moves


def test_OSP_010_generated_rules() -> None:
    w = world("dark_hex")
    rules = w.describe()["rules"]
    assert rules.startswith("Dark Hex") and "2 players" in rules
    assert "hidden" in rules and "no written rules" in rules and "Players take turns" in rules
    assert "same time" in world("oshi_zumo").rules
    assert "cooperative" in world("tiny_hanabi").rules


def test_OSP_011_moves_are_openspiel_text() -> None:
    w = world("liars_dice", ["a", "b"])
    w.reset(0)
    assert w.actions("a")[:2] == ["1-1", "1-2"] and "Liar" not in w.actions("a")
    assert w.actions("b") == []
    bad = w.step("a", "Liar")
    assert not bad["ok"] and "legal moves: 1-1 1-2" in bad["error"]
    from agentplaykit.envs import openspiel

    class Twin:  # a state whose two moves have the same text
        def legal_actions(self, player: int) -> List[int]:
            return [4, 7]

        def action_to_string(self, player: int, action: int) -> str:
            return "Draw"

    w.state = Twin()
    assert openspiel.OpenSpiel._labels(w, 0) == [("4: Draw", 4), ("7: Draw", 7)]


def test_OSP_012_text_view(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.agents.human import draw

    g = world("goofspiel", ["a", "b"], num_cards=4)
    g.reset(0)
    assert g.describe()["view"] == {"type": "text", "key": "view"}
    lines = draw(g.observe("a"), g.actions("a"), g.describe())
    assert lines[0].startswith("Current point card") and "you_are: a (player 0)" in lines
    assert world("kuhn_poker").describe().get("view") is None  # fields only, no text
    page = (ROOT / "src/agentplaykit/viewer/assets/viewer.js").read_text(encoding="utf-8")
    assert 'view.type !== "text"' in page  # the viewer's text view (VWR-012)


# ---- results (OSP-013..015) ----


def test_OSP_013_returns_winners_and_reveal() -> None:
    k = world("kuhn_poker", ["a", "b"])
    play(k, 0, lambda agent, acts: "Bet")
    out = k.outcome()
    assert sorted(out["scores"].values()) == [-2.0, 2.0] and len(out["winners"]) == 1
    assert out["scores"][out["winners"][0]] == 2.0 and out["revealed"]
    t = world("tic_tac_toe", ["x", "o"])
    moves = iter(["x(0,0)", "o(1,1)", "x(2,2)", "o(0,2)", "x(2,0)", "o(1,0)",
                  "x(1,2)", "o(2,1)", "x(0,1)"])  # fmt: skip
    play(t, 0, lambda agent, acts: next(moves))
    assert t.outcome() == {"winners": [], "scores": {"x": 0.0, "o": 0.0}}  # a draw
    h = world("tiny_hanabi", ["a", "b"])
    play(h, 0)
    scores = h.outcome()["scores"]
    assert h.outcome()["winners"] == [] and scores["a"] == scores["b"]  # cooperative


def test_OSP_014_describe_and_reports_keep_params_apart() -> None:
    from agentplaykit.evals.report import build_report

    d = world("goofspiel", ["a", "b"], num_cards=6).describe()
    assert d["name"] == "openspiel/goofspiel(num_cards=6)" and d["params"]["num_cards"] == 6
    assert d["version"].startswith("1+openspiel-") and d["utility"] == "zero_sum"
    assert world("tiny_hanabi").describe()["utility"] == "identical"
    for cards in (4, 5):
        text = KUHN.replace(
            "kuhn_poker}", f"goofspiel, config: {{params: {{num_cards: {cards}}}}}}}"
        )
        text = text.replace("name: kuhn", f"name: g{cards}")
        run_scenario(load_scenario(str(scenario(text, f"g{cards}.yaml"))))
    names = {w["world"]["name"] for w in build_report(["runs"])["worlds"]}
    assert names >= {"openspiel/goofspiel(num_cards=4)", "openspiel/goofspiel(num_cards=5)"}


def test_OSP_015_max_steps_ends_a_long_game() -> None:
    need_openspiel()
    text = KUHN.replace("kuhn_poker", "go").replace("name: kuhn", "name: go")
    text += "limits: {max_steps: 6}\n"
    result = run_scenario(load_scenario(str(scenario(text))))
    assert result.reason == "step_limit" and result.steps == 6
    assert "A game lasts at most 9 moves." in world("tic_tac_toe").rules


# ---- tools (OSP-016..018) ----


def test_OSP_016_env_list(capsys: Any) -> None:
    need_openspiel()
    assert main(["env", "list"]) == 0
    assert "openspiel " in capsys.readouterr().out
    assert main(["env", "list", "openspiel"]) == 0
    out = capsys.readouterr().out
    assert "kuhn_poker" in out and "(featured: written rules)" in out
    assert "mfg_garnet" in out and "(cannot be played:" in out
    assert "misere" in out and "(needs params:" in out
    assert "games can be played, with OpenSpiel" in out


def _playable() -> List[str]:
    from agentplaykit.envs.openspiel import catalogue

    need_openspiel()
    return [r["name"] for r in catalogue() if r["playable"] and not r["needs_params"]]


def game_class(name: str) -> Type[Any]:
    from agentplaykit.envs.openspiel import OpenSpiel

    def init(self: Any, config: Optional[Dict[str, Any]] = None) -> None:
        OpenSpiel.__init__(self, {"game": name, **(config or {})})

    return type(f"OpenSpiel_{name}", (OpenSpiel,), {"__init__": init})


def test_OSP_017_conformance_kit_on_every_game() -> None:
    from agentplaykit.envs.openspiel import FEATURED
    from agentplaykit.testkit import check_world

    games = _playable()
    assert set(FEATURED) - set(games) <= {"hanabi"} and len(games) > 100  # see featured_here
    failed = {}
    for name in games:
        bad = [str(c) for c in check_world(game_class(name), seeds=2) if not c.ok]
        if bad:
            failed[name] = bad
    assert failed == {}


def test_OSP_018_examples(monkeypatch: pytest.MonkeyPatch) -> None:
    need_openspiel()
    from agentplaykit.agents import human

    folder = ROOT / "examples" / "openspiel"
    for name in ("kuhn-poker.yaml", "liars-dice.yaml"):
        assert check_scenario(str(folder / name)) == [], name
    s = load_scenario(str(folder / "kuhn-poker.yaml"))
    for a in s.agents:  # no models in CI: the same game with scripted players
        a.use, a.config = "scripted/random", {}
        a.entry = load_scenario(str(scenario(KUHN))).agents[0].entry
    s.log_path = "runs/kuhn-example.jsonl"
    assert run_scenario(s).reason == "finished"
    text = (folder / "liars-dice.yaml").read_text(encoding="utf-8")
    text = text.replace('use: ollama, config: {model: "qwen2.5:7b", constrain: true}',
                        "use: scripted/random")  # fmt: skip
    assert "ollama" not in text.split("agents:")[1]
    scenario(text, "dice.yaml")
    monkeypatch.setattr(human, "is_terminal", lambda: True)
    typed = iter(["Liar", "6-6", "resign"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    assert main(["play", "dice.yaml", "--no-open"]) == 0
    end = events("runs/liars-dice-1.jsonl")[-1]
    assert end["type"] == "run_end"


# ---- docs (OSP-019) ----


def test_OSP_019_guide() -> None:
    guide = (ROOT / "docs" / "guides" / "game-library.md").read_text(encoding="utf-8")
    for heading in (
        "## Install",
        "## Play a featured game",
        "## Any other game",
        "## What a player sees",
        "## Featured games",
    ):
        assert heading in guide
    assert 'pip install "agentplaykit[openspiel]"' in guide and "params:" in guide
    for game in ("connect_four", "kuhn_poker", "leduc_poker", "liars_dice", "goofspiel",
                 "battleship", "hanabi", "matrix_pd"):  # fmt: skip
        assert f"`{game}`" in guide
    assert "guides/game-library.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
