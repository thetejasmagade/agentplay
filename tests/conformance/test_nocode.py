# SPDX-License-Identifier: MIT
"""SPEC-029: worlds without code (world files of kind matrix, quiz and conversation)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List

import jsonschema
import pytest
import yaml

from agentplaykit.agents.human import HumanAgent
from agentplaykit.agents.scripted import LinesAgent, RandomAgent
from agentplaykit.cli.main import main
from agentplaykit.core import Agent, run_episode
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario
from agentplaykit.testkit import check_world
from agentplaykit.worlds.files import FileWorld, WorldFileError, check_file, world_class

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "no-code"

PD = """\
agentplay_world: 1
name: pd
kind: matrix
rules: Cooperate or defect.
players: [a, b]
moves: [cooperate, defect]
payoffs:
  cooperate/cooperate: [3, 3]
  cooperate/defect: [0, 5]
  defect/cooperate: [5, 0]
  defect/defect: [1, 1]
rounds: 3
"""

QUIZ = """\
agentplay_world: 1
name: quiz
kind: quiz
rules: Answer.
players: [p1, p2]
shuffle: false
questions:
  - {question: "Capital of France?", answer: Paris, accept: [paris france]}
  - {question: "12 x 12?", answer: 144, type: number, tolerance: 0.5, points: 2}
  - {question: "Red planet?", answer: Mars, choices: [Venus, Mars]}
"""

TALK = """\
agentplay_world: 1
name: talk
kind: conversation
rules: Talk, then decide.
players: [seller, buyer]
roles:
  seller: {public: You sell a bike., brief: SELLER-SECRET accept 150.}
  buyer: {public: You buy a bike., brief: BUYER-SECRET pay up to 180.}
turns: 2
max_chars: 40
final:
  moves: [deal, no deal]
  payoffs:
    deal/deal: [1, 1]
    deal/no deal: [0, 0]
    no deal/deal: [0, 0]
    no deal/no deal: [0, 0]
"""


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def write(text: str, name: str) -> Path:
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text, encoding="utf-8")
    return Path(name)


def make(text: str, name: str = "w.yaml", **config: Any) -> FileWorld:
    return world_class(write(text, name))(config)


def edit(text: str, **changes: Any) -> str:
    doc = yaml.safe_load(text)
    for key, value in changes.items():
        if value is None:
            doc.pop(key, None)
        else:
            doc[key] = value
    return yaml.safe_dump(doc, sort_keys=False)


def problems(text: str, name: str = "w.yaml") -> List[Any]:
    return check_file(write(text, name))


def events(path: Any) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]


def scenario(world: str, agents: List[str], extra: str = "", name: str = "s.yaml") -> Path:
    lines = [f"  - {{id: {a}, use: scripted/random}}" for a in agents]
    text = f"agentplay: 1\nname: s\nseed: 1\nworld: {world}\nagents:\n" + "\n".join(lines)
    return write(text + "\n" + extra, name)


def lines(*say: str) -> LinesAgent:
    return LinesAgent({"lines": list(say)})


class First(Agent):
    """Plays the first legal move."""

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": request["actions"][0]}


class Fixed(Agent):
    """Plays the moves in order, one per turn."""

    def __init__(self, moves: List[str]) -> None:
        super().__init__({})
        self.moves = list(moves)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": self.moves.pop(0)}


class Recorder(Agent):
    """Remembers every request; plays the first listed move or says hello."""

    def __init__(self) -> None:
        super().__init__({})
        self.requests: List[Dict[str, Any]] = []

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        self.requests.append(request)
        actions = request["actions"]
        return {"action": actions[0] if isinstance(actions, list) else "hello"}


def play(world: Any, agents: Dict[str, Agent], seed: int = 1) -> List[Dict[str, Any]]:
    run_episode(world, agents, seed=seed, log_path="run.jsonl")
    return events("run.jsonl")


def end(evs: List[Dict[str, Any]]) -> Dict[str, Any]:
    return [e for e in evs if e["type"] == "run_end"][0]


# ---- the file ----


def test_NCW_001_minimal_files_of_each_kind() -> None:
    for text in (PD, QUIZ, TALK):
        w = make(text)
        d = w.describe()
        assert d["version"] == "1" and d["rules"] and d["kind"] == yaml.safe_load(text)["kind"]
    assert make(edit(PD, version=3)).describe()["version"] == "3"
    assert make(PD).chat is True and make(edit(PD, chat=False)).chat is False
    quiz = make(edit(QUIZ, players=3))
    assert quiz.agents() == ["p1", "p2", "p3"]
    for missing in ("name", "kind", "rules", "players"):
        found = problems(edit(PD, **{missing: None}))
        assert any(f == missing or missing in w for f, w, _ in found), (missing, found)
    found = problems(PD.replace("agentplay_world: 1", "agentplay_world: 2"))
    assert found[0][0] == "agentplay_world"


def test_NCW_002_used_from_a_scenario_with_overrides() -> None:
    write(PD, "worlds/pd.yaml")
    path = scenario("{use: worlds/pd.yaml, config: {rounds: 5}}", ["a", "b"])
    assert check_scenario(path) == []
    result = run_scenario(load_scenario(str(path)))
    evs = events(result.log_path)
    assert evs[0]["world"]["name"] == "pd" and evs[0]["world"]["kind"] == "matrix"
    assert len([e for e in evs if e["type"] == "step_result" and e.get("rewards")]) == 5
    bad = scenario("{use: worlds/pd.yaml, config: {kind: quiz, rounds: 0}}", ["a", "b"])
    found = check_scenario(bad)
    fields = sorted(p.field for p in found)
    assert "world.config.kind" in fields and any(f.endswith("rounds") for f in fields)
    assert check_scenario(scenario("{use: worlds/pd.yaml}", ["a", "c"]))[0].field == "agents"
    missing = check_scenario(scenario("{use: worlds/nope.yaml}", ["a", "b"]))
    assert "not found" in missing[0].what
    write("envs:\n  pd: worlds/pd.yaml\n", "agentplaykit.yaml")  # a local name (REG-010)
    named = scenario("{use: pd}", ["a", "b"])
    assert check_scenario(named) == []


def test_NCW_003_no_code_runs_and_data_stays_in_the_folder() -> None:
    evil = PD + "extra: !!python/object/apply:os.system ['echo hacked']\n"
    found = problems(evil)
    assert found and "YAML" in found[0][1]
    with pytest.raises(WorldFileError):
        make(evil)
    write("question,answer\nQ?,A\n", "secret.csv")
    found = problems(edit(QUIZ, questions=None, questions_file="../secret.csv"), "sub/w.yaml")
    assert "outside the world file's folder" in found[0][1]
    found = problems(edit(QUIZ, questions=None, questions_file="data.txt"))
    assert "not a data file" in found[0][1]
    # read when it loads, never while it plays (ENV-018)
    write("question,answer\nQ?,A\n", "q.csv")
    w = make(edit(QUIZ, questions=None, questions_file="q.csv"))
    Path("q.csv").unlink()
    w.reset(1)
    assert w.observe("p1")["question"] == "Q?"


def test_NCW_004_every_problem_with_its_field_and_hints(capsys: Any) -> None:
    text = edit(PD, kind="matrx")
    assert problems(text)[0][2] == 'did you mean "matrix"?'
    text = edit(PD, payofs={}, rounds="two")
    text = text.replace("cooperate/defect:", "cooperate/defekt:")
    found = {f: (w, fix) for f, w, fix in problems(text)}
    assert found["payofs"][1] == 'did you mean "payoffs"?'
    assert found["rounds"][0].startswith("must be a whole number")
    assert found["payoffs.cooperate/defekt"][1] == 'did you mean "defect"?'
    assert "cooperate/defect" in found["payoffs"][0]  # the missing joint move is listed
    write(text, "prisoners.yaml")
    assert main(["check", "prisoners.yaml"]) == 2
    err = capsys.readouterr().err
    assert "(prisoners.yaml:payoffs.cooperate/defekt)" in err and "[config.invalid]" in err
    write(PD, "pd.yaml")
    assert main(["check", "pd.yaml"]) == 0
    assert "ok: pd (matrix world from pd.yaml; players a, b)" in capsys.readouterr().out
    # the published JSON Schema accepts the examples and the starters, and catches mistakes
    schema = json.loads((ROOT / "specs/schemas/world.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    for path in [*EXAMPLES.glob("*.yaml"), Path("pd.yaml")]:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if "agentplay_world" in doc:
            assert list(validator.iter_errors(doc)) == [], path
    assert list(validator.iter_errors(yaml.safe_load(edit(PD, payofs={}))))


def test_NCW_005_names_versions_and_hashes() -> None:
    data = "question,answer\nQ?,A\n"
    write(data, "q.csv")
    text = edit(QUIZ, questions=None, questions_file="q.csv", version="2")
    write(text, "quiz.yaml")
    result = run_scenario(load_scenario(str(scenario("{use: quiz.yaml}", ["p1", "p2"]))))
    world = events(result.log_path)[0]["world"]
    assert world["name"] == "quiz" and world["version"] == "2" and world["kind"] == "quiz"
    assert world["files"] == {
        # the bytes on disk (Windows writes \r\n line endings)
        "quiz.yaml": hashlib.sha256(Path("quiz.yaml").read_bytes()).hexdigest(),
        "q.csv": hashlib.sha256(Path("q.csv").read_bytes()).hexdigest(),
    }
    assert main(["report", str(result.log_path)]) == 0


# ---- matrix ----


def test_NCW_006_moves_and_payoffs() -> None:
    found = problems(edit(PD, payoffs={"cooperate/cooperate": [3, 3]}))
    missing = [w for f, w, _ in found if f == "payoffs"][0]
    assert "3 combination(s)" in missing and "defect/defect" in missing
    by_player = edit(
        PD,
        moves={"a": ["up", "down"], "b": ["left"]},
        payoffs={"up/left": {"a": 1, "b": 2}, "down/left": [0, 0]},
    )
    assert problems(by_player) == []
    w = make(by_player)
    w.reset(1)
    assert w.actions("a") == ["up", "down"] and w.actions("b") == ["left"]
    assert make(edit(PD, rounds=None)).world.get("rounds", 1) == 1
    assert problems(edit(PD, payoffs={**yaml.safe_load(PD)["payoffs"], "a/b/c": [1, 1]}))


def test_NCW_007_simultaneous_rounds_totals_and_winners() -> None:
    w = make(PD)
    assert w.describe()["simultaneous"] is True
    w.reset(1)
    assert w.to_act() == ["a", "b"]
    before = w.observe("b")
    w.step("a", "defect")
    assert w.observe("b") == before  # not the other's choice this round
    w.step("b", "cooperate")
    obs = w.observe("b")
    assert obs["round"] == 2 and obs["your_total"] == 0.0
    assert obs["history"][0]["moves"] == {"a": "defect", "b": "cooperate"}
    hidden = make(edit(PD, show_history=False))
    hidden.reset(1)
    hidden.step("a", "defect")
    hidden.step("b", "defect")
    assert "history" not in hidden.observe("a")
    evs = play(make(PD), {"a": Fixed(["defect"] * 3), "b": Fixed(["cooperate"] * 3)})
    assert end(evs)["outcome"]["winners"] == ["a"]
    assert end(evs)["outcome"]["scores"] == {"a": 15.0, "b": 0.0}
    evs = play(make(PD), {"a": Fixed(["defect"] * 3), "b": Fixed(["defect"] * 3)})
    assert end(evs)["outcome"]["winners"] == []


# ---- quiz ----


@pytest.mark.parametrize("fmt", ["csv", "json", "jsonl", "yaml"])
def test_NCW_008_questions_from_each_data_format(fmt: str) -> None:
    rows = [
        {"question": "Q1?", "answer": "A", "accept": ["alpha"]},
        {"question": "Q2?", "answer": 3, "type": "number"},
        {"question": "Q3?", "answer": "x", "choices": ["x", "y"]},
    ]
    if fmt == "csv":
        text = "question,answer,accept,type,choices\nQ1?,A,alpha,,\nQ2?,3,,number,\nQ3?,x,,,x|y\n"
    elif fmt == "json":
        text = json.dumps({"questions": rows})
    elif fmt == "jsonl":
        text = "\n".join(json.dumps(r) for r in rows)
    else:
        text = yaml.safe_dump(rows)
    write(text, f"q.{fmt}")
    w = make(edit(QUIZ, questions=None, questions_file=f"q.{fmt}"))
    w.reset(1)
    assert [q["question"] for q in w.questions] == ["Q1?", "Q2?", "Q3?"]
    assert isinstance(w.actions("p1"), dict)
    w.step("p1", "alpha")
    w.step("p2", "a")
    w.step("p1", 3)
    w.step("p2", "3.0")
    assert w.actions("p1") == ["x", "y"]
    assert w.totals == {"p1": 2.0, "p2": 2.0}
    found = problems(edit(QUIZ, questions=[{"question": "Q?", "anwser": "A"}]))
    assert any("did you mean" in fix for _, _, fix in found)


def test_NCW_009_matching_sampling_shuffling_and_feedback() -> None:
    w = make(QUIZ)
    w.reset(1)
    w.step("p1", "  PARIS!  ")
    w.step("p2", "paris france")
    w.step("p1", 144.4)
    w.step("p2", "145")
    assert w.totals == {"p1": 3.0, "p2": 1.0}
    assert "right" not in json.dumps(w.observe("p1")).lower()  # no feedback by default
    fb = make(edit(QUIZ, feedback=True))
    fb.reset(1)
    fb.step("p1", "Paris")
    fb.step("p2", "Rome")
    assert fb.observe("p1")["past"][0]["right"] is True
    many = [{"question": f"Q{i}?", "answer": str(i)} for i in range(30)]
    text = edit(QUIZ, questions=many, ask=5, shuffle=True)
    orders = []
    for seed in (1, 1, 2):
        s = make(text)
        s.reset(seed)
        orders.append([q["question"] for q in s.questions])
    assert len(orders[0]) == 5 and orders[0] == orders[1] and orders[0] != orders[2]
    plain = make(edit(QUIZ, questions=many, ask=5, shuffle=False))
    plain.reset(1)
    picked = [int(q["question"][1:-1]) for q in plain.questions]
    assert picked == sorted(picked) and picked != [0, 1, 2, 3, 4]


def test_NCW_010_every_player_answers_and_accuracy() -> None:
    w = make(QUIZ)
    w.reset(1)
    assert w.to_act() == ["p1", "p2"] and w.describe()["simultaneous"] is True
    w.step("p1", "Paris")
    assert "Paris" not in json.dumps(w.observe("p2"))
    evs = play(
        make(QUIZ), {"p1": Fixed(["Paris", "144", "Mars"]), "p2": Fixed(["Rome", "1", "Venus"])}
    )
    outcome = end(evs)["outcome"]
    assert outcome["scores"] == {"p1": 4.0, "p2": 0.0} and outcome["winners"] == ["p1"]
    assert outcome["accuracy"]["p1"] == {"correct": 3, "asked": 3, "wrong": []}
    assert outcome["accuracy"]["p2"]["correct"] == 0
    assert len(outcome["accuracy"]["p2"]["wrong"]) == 3


# ---- conversation ----


def test_NCW_011_turns_and_length() -> None:
    w = make(TALK)
    w.reset(1)
    assert w.to_act() == ["seller"] and w.actions("seller")["maxLength"] == 40
    assert not w.step("seller", "x" * 41)["ok"]
    assert not w.step("seller", "   ")["ok"]
    for who in ("seller", "buyer", "seller", "buyer"):
        assert w.to_act() == [who]
        assert w.step(who, f"hi from {who}")["ok"]
    assert w.to_act() == ["seller", "buyer"] and w.actions("buyer") == ["deal", "no deal"]
    assert make(edit(TALK, turns=None)).world.get("turns", 4) == 4
    assert problems(edit(TALK, roles={"seller": {"brief": "x"}}))  # no role for the buyer


def test_NCW_012_briefs_are_private() -> None:
    w = make(TALK)
    w.reset(1)
    w.step("seller", "Hello there")
    seen = json.dumps(w.observe("buyer"))
    assert "BUYER-SECRET" in seen and "SELLER-SECRET" not in seen
    assert "You sell a bike." in seen and "Hello there" in seen
    assert w.observe("buyer")["turns_left"] == 2
    assert "BUYER-SECRET" not in json.dumps(w.observe("seller"))


def test_NCW_013_final_choice_or_judge() -> None:
    agents: Dict[str, Agent] = {"seller": lines("hi"), "buyer": lines("hello")}
    evs = play(make(TALK), agents)
    final = [e for e in evs if e["type"] == "step_result" and e.get("rewards")]
    assert len(final) == 1 and "Final choice" in final[0]["info"]["summary"]
    judged = make(edit(TALK, final=None))
    assert judged.describe()["decided_by"] == "judge"
    evs = play(judged, {"seller": lines("hi"), "buyer": lines("hello")})
    assert end(evs)["outcome"]["winners"] == []


# ---- making and testing one ----


@pytest.mark.parametrize("kind", ["matrix", "quiz", "conversation"])
def test_NCW_014_starters_pass_check_play_and_test(
    kind: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    assert main(["new", "world", "my-world", "--kind", kind]) == 0
    assert "agentplaykit test my-world.yaml" in capsys.readouterr().out
    monkeypatch.chdir("my-world")
    text = Path("my-world.yaml").read_text(encoding="utf-8")
    assert text.startswith("# my-world: a world without code.") and f"kind: {kind}" in text
    assert main(["check", "my-world.yaml"]) == 0
    assert main(["check", "scenario.yaml"]) == 0
    assert main(["play", "scenario.yaml"]) == 0
    assert main(["test", "my-world.yaml"]) == 0
    assert "all 13 checks passed" in capsys.readouterr().out
    assert main(["new", "agent", "x", "--kind", kind]) == 2


@pytest.mark.parametrize("text", [PD, QUIZ, TALK])
def test_NCW_015_the_conformance_kit(text: str, capsys: Any) -> None:
    failed = [str(c) for c in check_world(world_class(write(text, "w.yaml")), 3) if not c.ok]
    assert failed == []
    assert main(["test", "w.yaml"]) == 0
    assert "WorldFile_w (world) from w.yaml" in capsys.readouterr().out


def typing(lines: List[str]) -> Callable[[str], str]:
    it: Iterator[str] = iter(lines)

    def ask(prompt: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def person(world: FileWorld, typed: List[str]) -> HumanAgent:
    agent = HumanAgent({}, ask=typing(typed), show=lambda text: None)
    agent.see_world(world.describe())
    return agent


def test_NCW_016_agents_get_rules_and_people_play_every_kind() -> None:
    rec = Recorder()
    play(make(PD), {"a": rec, "b": First()})
    assert rec.requests[0]["rules"].startswith("Cooperate or defect.")
    w = make(PD)
    evs = play(w, {"a": person(w, ["defect", "cooperate", "defect"]), "b": First()})
    mine = [e["action"] for e in evs if e["type"] == "action" and e["agent"] == "a"]
    assert mine == ["defect", "cooperate", "defect"]
    q = make(QUIZ)
    evs = play(q, {"p1": person(q, ["Paris", "144", "Mars"]), "p2": RandomAgentOrText()})
    assert end(evs)["outcome"]["accuracy"]["p1"]["correct"] == 3
    t = make(TALK)
    evs = play(t, {"seller": person(t, ["Hi", "200?", "deal"]), "buyer": lines("150")})
    said = [e["info"]["chat"] for e in evs if e["type"] == "step_result" and "chat" in e["info"]]
    assert said[:2] == ["Hi", "150"]
    assert [e for e in evs if e["type"] == "action" and e["agent"] == "seller"][-1][
        "action"
    ] == "deal"


class RandomAgentOrText(Agent):
    """A random legal move from a list, else a fixed text."""

    def reset(self, seed: int, agent_id: str) -> None:
        self.random = RandomAgent({})
        self.random.reset(seed, agent_id)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if isinstance(request["actions"], list):
            return self.random.act(request)
        return {"action": "no idea"}


def test_NCW_017_the_viewer_shows_each_kind() -> None:
    script = (ROOT / "src/agentplaykit/viewer/assets/viewer.js").read_text(encoding="utf-8")
    assert "r.info.summary" in script and "r.info.chat" in script
    for text, agents, want in (
        (PD, {"a": First(), "b": First()}, "Round 1: a cooperate, b cooperate"),
        (QUIZ, {"p1": lines("Paris"), "p2": lines("Rome")}, 'p1 "Paris" right; p2 "Rome" wrong'),
    ):
        w = make(text)
        assert w.describe()["view"] == {"type": "text", "key": "view"}
        evs = play(w, agents)
        summaries = [e["info"].get("summary") for e in evs if e["type"] == "step_result"]
        assert any(s and want in s for s in summaries), summaries
        obs = [e for e in evs if e["type"] == "observation"][0]
        assert isinstance(obs["data"]["view"], str) and obs["data"]["view"]
    evs = play(make(TALK), {"seller": lines("Hello"), "buyer": lines("Hi")})
    chat = [e["info"]["chat"] for e in evs if e["type"] == "step_result" and "chat" in e["info"]]
    assert chat == ["Hello", "Hi", "Hello", "Hi"]
    assert main(["view", "run.jsonl", "--no-open", "--out", "run.html"]) == 0


# ---- examples and docs ----


@pytest.mark.parametrize("name", ["prisoners", "capitals", "job-offer"])
def test_NCW_018_the_examples_run(name: str) -> None:
    path = EXAMPLES / f"{name}-scenario.yaml"
    assert check_scenario(path) == []
    s = load_scenario(str(path))
    assert all(a.use.startswith("scripted/") for a in s.agents)  # no key
    result = run_scenario(s)
    evs = events(result.log_path)
    assert end(evs)["reason"] == "finished"
    doc = yaml.safe_load((EXAMPLES / f"{name}.yaml").read_text(encoding="utf-8"))
    if name == "prisoners":
        assert doc["rounds"] == 10
    if name == "capitals":
        rows = (EXAMPLES / doc["questions_file"]).read_text(encoding="utf-8").splitlines()
        assert doc["questions_file"].endswith(".csv") and len(rows) - 1 >= 20
        assert end(evs)["outcome"]["accuracy"]["you"]["asked"] >= 20
    if name == "job-offer":
        assert doc["final"] and all(r["brief"] for r in doc["roles"].values())


def test_NCW_019_the_guide() -> None:
    guide = (ROOT / "docs/guides/worlds-without-code.md").read_text(encoding="utf-8")
    for heading in (
        "## A game of choices and payoffs",
        "## A quiz",
        "## A conversation",
        "## Every field",
        "## What each player sees",
        "## When to write a Python world",
    ):
        assert heading in guide, heading
    for field in ("show_history", "questions_file", "tolerance", "max_chars", "final", "chat"):
        assert f"`{field}`" in guide, field
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "guides/worlds-without-code.md" in nav
