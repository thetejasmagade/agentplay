# SPDX-License-Identifier: MIT
"""SPEC-020 benchmark suites (BEN-001..013), CLI-019 and the scripted/biased bot (ADP-013)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import jsonschema
import pytest

from agentplaykit import bench
from agentplaykit.agents.scripted import BiasedAgent
from agentplaykit.cli.main import main
from agentplaykit.core import load_schema

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "benchmarks" / "agentplay-basics-1.0.0"
BASICS = ROOT / "src" / "agentplaykit" / "suites" / "agentplay-basics"

TTT = """agentplay: 1
name: ttt
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/random}
  - {id: o, use: scripted/random}
evaluators:
  - {use: outcome, config: {agent: x}}
limits: {max_steps: 30}
"""

RPS = """agentplay: 1
name: rps
world: {use: rps, config: {rounds: 5}}
agents:
  - {id: a, use: scripted/random}
  - {id: b, use: scripted/random}
evaluators:
  - {use: outcome, config: {agent: a}}
"""

SUITE = """suite: tiny
version: 1.0.0
description: A small suite for tests.
tasks:
  - id: ttt-x
    scenario: ttt.yaml
    role: x
    opponents: {o: scripted/random}
    seeds: [1, 2, 3, 4, 5, 6]
    metric: win_rate
    baseline: scripted/random
    reference: scripted/minimax
  - id: rps
    scenario: rps.yaml
    role: a
    opponents: {b: {use: scripted/biased, config: {favourite: rock, p: 0.8}}}
    seeds: [1, 2, 3, 4]
    metric: evaluator:outcome.score
    baseline: 0.0
    reference: 5.0
    weight: 2
"""


def quiet(_: str) -> None:
    return None


def make_suite(folder: Path, suite: str = SUITE, lock: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ttt.yaml").write_text(TTT, encoding="utf-8")
    (folder / "rps.yaml").write_text(RPS, encoding="utf-8")
    (folder / "suite.yaml").write_text(suite, encoding="utf-8")
    if lock:
        bench.lock_suite(folder, echo=quiet)
    return folder


def submit(suite: Path, out: Path, agent: str = "scripted/random", **kw: Any) -> Path:
    _, path = bench.run_bench(suite, bench.parse_agent(agent), out=out, echo=quiet, **kw)
    return path


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Path]:
    root = tmp_path_factory.mktemp("bench")
    suite = make_suite(root / "tiny")
    random_sub = submit(suite, root / "runs")
    minimax_sub = submit(suite, root / "runs", "scripted/minimax")
    return {"root": root, "suite": suite, "random": random_sub, "minimax": minimax_sub}


# ---------------- BEN-001..003: suites, locks and versions ----------------


def test_BEN_001_suite_schema_and_checks(tmp_path: Path) -> None:
    jsonschema.Draft202012Validator.check_schema(load_schema("suite.schema.json"))
    suite = bench.load_suite(make_suite(tmp_path / "ok", lock=False))
    assert [t.id for t in suite.tasks] == ["ttt-x", "rps"]
    assert suite.tasks[1].weight == 2.0 and suite.tasks[1].reference == 5.0
    assert suite.tasks[0].baseline == {"use": "scripted/random"}

    bad = SUITE.replace("metric: win_rate", "metric: wins").replace("role: a", "role: z")
    bad = bad.replace("opponents: {o: scripted/random}", "opponents: {q: scripted/random}")
    with pytest.raises(bench.BenchError) as exc:
        bench.load_suite(make_suite(tmp_path / "schema", bad.replace("role: z", "role: a"), False))
    assert "tasks.0.metric" in str(exc.value) and "[config.invalid]" in str(exc.value)
    with pytest.raises(bench.BenchError) as exc:
        bench.load_suite(
            make_suite(tmp_path / "slots", bad.replace("metric: wins", "metric: win_rate"), False)
        )
    text = str(exc.value)
    assert "rps.yaml has no agent 'z'" in text and "use one of: a, b" in text
    assert "'q' is not another agent slot of ttt.yaml" in text
    no_tasks = "suite: x\nversion: 1.0\ndescription: d\ntasks: []\n"
    with pytest.raises(bench.BenchError) as exc:
        bench.load_suite(make_suite(tmp_path / "empty", no_tasks, False))
    assert "version" in str(exc.value) and "tasks" in str(exc.value)


def test_BEN_002_lock_records_and_refuses_changes(tmp_path: Path) -> None:
    folder = make_suite(tmp_path / "s")
    lock = json.loads((folder / "suite.lock").read_text(encoding="utf-8"))
    assert lock["suite"] == "tiny" and lock["version"] == "1.0.0"
    assert sorted(lock["files"]) == ["rps.yaml", "suite.yaml", "ttt.yaml"]
    assert lock["sha256"] == bench.files_sha(bench.suite_files(folder))
    assert lock["worlds"] == {"ttt-x": "tic-tac-toe 1", "rps": "rps 1"}
    anchors = lock["anchors"]
    assert anchors["ttt-x"]["baseline"]["from"] == "scripted/random"
    assert anchors["ttt-x"]["reference"] == {"value": 1.0, "from": "scripted/minimax"}
    assert anchors["rps"]["baseline"] == {"value": 0.0, "from": "fixed"}
    assert bench.read_lock(bench.load_suite(folder)) == lock

    # a changed file needs a new version
    (folder / "ttt.yaml").write_text(TTT.replace("30", "31"), encoding="utf-8")
    (folder / "extra.txt").write_text("x", encoding="utf-8")
    with pytest.raises(bench.BenchError) as exc:
        bench.run_bench(folder, {"use": "scripted/random"}, out=tmp_path / "r", echo=quiet)
    text = str(exc.value)
    assert "ttt.yaml (changed)" in text and "extra.txt (new)" in text
    assert "a changed suite needs a new version" in text and "raise `version`" in text
    # a world whose version changed needs a new version too
    (folder / "ttt.yaml").write_text(TTT, encoding="utf-8")
    (folder / "extra.txt").unlink()
    worlds = {"ttt-x": "tic-tac-toe 2", "rps": "rps 1"}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bench, "task_worlds", lambda suite: worlds)
        with pytest.raises(bench.BenchError) as exc:
            bench.read_lock(bench.load_suite(folder))
    assert "tic-tac-toe 2 (locked: tic-tac-toe 1)" in str(exc.value)
    # no lock at all
    (folder / "suite.lock").unlink()
    with pytest.raises(bench.BenchError) as exc:
        bench.read_lock(bench.load_suite(folder))
    assert "has no suite.lock" in str(exc.value) and "bench lock" in str(exc.value)


def test_BEN_002_lock_refuses_equal_anchors(tmp_path: Path) -> None:
    same = SUITE.replace("reference: scripted/minimax", "reference: scripted/random")
    with pytest.raises(bench.BenchError) as exc:
        make_suite(tmp_path / "s", same)
    assert "both score" in str(exc.value) and "cannot tell agents apart" in str(exc.value)


def test_BEN_003_versions_are_ranked_apart(tiny: Dict[str, Path], tmp_path: Path) -> None:
    other = json.loads(tiny["random"].read_text(encoding="utf-8"))
    other["suite"]["version"] = "1.1.0"
    copy = tmp_path / "other" / "submission.json"
    copy.parent.mkdir()
    copy.write_text(json.dumps(other), encoding="utf-8")
    board, _ = bench.board_data([tiny["random"], tiny["minimax"], copy])
    groups = [
        (g["suite"], g["version"], [e["agent"] for e in g["entries"]]) for g in board["groups"]
    ]
    assert groups == [
        ("tiny", "1.0.0", ["scripted-minimax", "scripted-random"]),
        ("tiny", "1.1.0", ["scripted-random"]),
    ]
    assert board["groups"][1]["entries"][0]["rank"] == 1


# ---------------- BEN-004..008: running and scoring ----------------


def test_BEN_004_run_writes_a_submission(tiny: Dict[str, Path], tmp_path: Path) -> None:
    sub = json.loads(tiny["random"].read_text(encoding="utf-8"))
    jsonschema.validate(sub, load_schema("submission.schema.json"))
    folder = tiny["random"].parent
    assert folder == tiny["root"] / "runs" / "tiny-1.0.0" / "scripted-random"
    assert (folder / "experiment.json").is_file()  # through the experiment machinery
    lock = json.loads((tiny["suite"] / "suite.lock").read_text(encoding="utf-8"))
    assert sub["suite"] == {"name": "tiny", "version": "1.0.0", "sha256": lock["sha256"]}
    assert sub["agent"]["spec"] == {"use": "scripted/random"}
    assert [len(t["runs"]) for t in sub["tasks"]] == [6, 4]
    for t in sub["tasks"]:
        for r in t["runs"]:
            assert len(r["log_sha256"]) == 64 and (folder / r["log"]).is_file()
    # resumable: a second run plays nothing
    lines: List[str] = []
    bench.run_bench(
        tiny["suite"], {"use": "scripted/random"}, out=tiny["root"] / "runs", echo=lines.append
    )
    assert "0 to play" in lines[0]
    # the agent's config is redacted, and a local file path is not recorded
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("BENCH_TEST_KEY", "sk-very-secret")
        agent = {
            "use": "scripted/random",
            "config": {"api_key_env": "BENCH_TEST_KEY", "n": "sk-very-secret"},
        }
        out, _ = bench.run_bench(tiny["suite"], agent, name="keyed", out=tmp_path, echo=quiet)
    assert "sk-very-secret" not in json.dumps(out) and "[REDACTED]" in json.dumps(out)
    assert bench.agent_name({"use": "ollama", "config": {"model": "qwen2.5:3b"}}) == "qwen2.5-3b"
    assert bench.agent_name({"use": "/x/my_bot.py:Bot"}) == "my_bot-bot"
    assert bench.parse_agent('{use: ollama, config: {model: "m"}}') == {
        "use": "ollama",
        "config": {"model": "m"},
    }
    with pytest.raises(bench.BenchError):
        bench.parse_agent("{config: {}}")


def test_BEN_005_metrics_and_normalisation_by_hand() -> None:
    end = {"outcome": {"winners": ["x"], "scores": {"x": 1.0}}}
    assert bench.run_value("win_rate", "x", end, []) == 1.0
    assert bench.run_value("win_rate", "o", end, []) == 0.0
    passed = [{"name": "a", "passed": True}, {"name": "b", "passed": None}]
    assert bench.run_value("pass_rate", "x", end, passed) == 1.0
    assert bench.run_value("pass_rate", "x", end, passed + [{"name": "c", "passed": False}]) == 0.0
    assert bench.run_value("pass_rate", "x", end, [{"name": "b", "passed": None}]) == 0.0
    evals = [{"name": "j", "score": 0.25, "passed": True, "details": {"moves": 7}}]
    assert bench.run_value("evaluator:j.score", "x", end, evals) == 0.25
    assert bench.run_value("evaluator:j.passed", "x", end, evals) == 1.0
    assert bench.run_value("evaluator:j.moves", "x", end, evals) == 7.0
    assert bench.run_value("evaluator:j.missing", "x", end, evals) == 0.0
    assert bench.run_value("evaluator:other.score", "x", end, evals) == 0.0

    def task(values: List[float], b: float, r: float, w: float = 1.0) -> Dict[str, Any]:
        return {
            "id": "t",
            "state": "scored",
            "weight": w,
            "baseline": {"value": b},
            "reference": {"value": r},
            "runs": [{"value": v} for v in values],
        }

    tasks = [task([1, 0, 1, 1], 0.5, 1.0), task([0.2, 0.2], 0.0, 0.1, 3.0)]
    combined = bench.score(tasks)
    assert tasks[0]["raw"]["value"] == 0.75 and tasks[0]["normalised"]["value"] == 0.5
    # not clipped: twice the reference
    assert tasks[1]["normalised"]["value"] == 2.0
    assert combined is not None and combined["value"] == round((0.5 + 3 * 2.0) / 4, 6)
    below = [task([0, 0], 0.5, 1.0)]
    assert bench.score(below) == {"value": -1.0, "low": -1.0, "high": -1.0}


def test_BEN_006_bootstrap_repeats_exactly(tiny: Dict[str, Path]) -> None:
    sub = json.loads(tiny["random"].read_text(encoding="utf-8"))
    assert sub["bootstrap"] == {"samples": 1000, "seed": bench.BOOTSTRAP_SEED, "confidence": 0.95}
    tasks = [
        {
            "id": "t",
            "state": "scored",
            "weight": 1.0,
            "baseline": {"value": 0.0},
            "reference": {"value": 1.0},
            "runs": [{"value": v} for v in (0.13, 0.9, 0.42, 0.77, 0.05, 0.61, 0.33, 0.58)],
        }
    ]
    first = bench.score(json.loads(json.dumps(tasks)))
    again = bench.score(json.loads(json.dumps(tasks)))
    assert first == again
    # pinned: the same numbers on every Python version and platform (ADR-0012)
    assert first == {"value": 0.47375, "low": 0.2675, "high": 0.655}
    assert bench.score(json.loads(json.dumps(tasks)), seed=1) == {
        "value": 0.47375,
        "low": 0.26875,
        "high": 0.65625,
    }
    for t in sub["tasks"]:
        assert t["normalised"]["low"] <= t["normalised"]["value"] <= t["normalised"]["high"]


def test_BEN_007_partial_submissions(tiny: Dict[str, Path], tmp_path: Path) -> None:
    needs = SUITE.replace("    weight: 2\n", "    weight: 2\n    requires: [docker]\n")
    folder = make_suite(tmp_path / "s", needs)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bench, "requirement_missing", lambda name: "needs Docker (test)")
        out, path = bench.run_bench(folder, {"use": "scripted/random"}, out=tmp_path, echo=quiet)
    assert out["partial"] is True and out["score"] is None
    assert out["skipped"] == [{"task": "rps", "reason": "it needs Docker (test)"}]
    assert out["tasks"][0]["normalised"] is not None and out["tasks"][1]["raw"] is None
    assert "partial, no combined score (1 task skipped)" in bench.format_submission(out)
    assert bench.verify(path) == []

    # a run that fails skips its task (the rps anchors are numbers, so locking plays no rps)
    crash = make_suite(tmp_path / "c", lock=False)
    (crash / "bad.py").write_text(BAD_WORLD, encoding="utf-8")
    (crash / "rps.yaml").write_text(RPS.replace("use: rps,", "use: bad.py:Bad,"), encoding="utf-8")
    bench.lock_suite(crash, echo=quiet)
    out, _ = bench.run_bench(crash, {"use": "scripted/random"}, out=tmp_path / "c-runs", echo=quiet)
    assert out["partial"] and out["skipped"][0]["task"] == "rps"
    assert "seed 2 failed" in out["skipped"][0]["reason"]


BAD_WORLD = """# SPDX-License-Identifier: MIT
from agentplaykit.envs.rps import RPS


class Bad(RPS):
    def reset(self, seed):
        if seed == 2:
            raise RuntimeError("boom")
        super().reset(seed)
"""


def test_BEN_008_verify_catches_edits(tiny: Dict[str, Path], tmp_path: Path) -> None:
    assert bench.verify(tiny["random"]) == []
    work = tmp_path / "copy"
    shutil.copytree(tiny["random"].parent, work)
    sub = json.loads((work / "submission.json").read_text(encoding="utf-8"))
    first = sub["tasks"][0]["runs"][0]
    log = work / first["log"]
    log.write_text(log.read_text(encoding="utf-8").replace('"seed"', '"seed" '), encoding="utf-8")
    problems = bench.verify(work)
    assert any("does not match its hash" in p for p in problems)

    shutil.rmtree(work)
    shutil.copytree(tiny["random"].parent, work)
    sub["tasks"][0]["runs"][0]["value"] = 1.0 - first["value"]
    sub["score"]["value"] = 0.99
    (work / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    problems = bench.verify(work)
    assert any(f"seed {first['seed']}: value" in p for p in problems)
    assert any(p.startswith("score ") for p in problems)

    shutil.rmtree(work)
    shutil.copytree(tiny["random"].parent, work)
    evals = sorted(work.rglob("*.eval.json"))[0]
    evals.write_text(evals.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert any("eval.json does not match its hash" in p for p in bench.verify(work))


# ---------------- BEN-009..010: the built-in suite and its submissions ----------------


def test_BEN_009_builtin_suite_runs_with_no_key(tmp_path: Path) -> None:
    assert "agentplay-basics" in bench.builtin_suites()
    suite = bench.load_suite("agentplay-basics")
    assert (suite.name, suite.version) == ("agentplay-basics", "1.0.0")
    lock = bench.read_lock(suite)  # the shipped files match the shipped lock
    ids = [t.id for t in suite.tasks]
    assert ids == [
        "ttt-x-vs-random",
        "ttt-o-vs-random",
        "ttt-x-vs-minimax",
        "ttt-o-vs-minimax",
        "rps-vs-biased",
        "treasure",
        "guess",
        "negotiation",
        "sandbox-hello",
    ]
    assert [t.requires for t in suite.tasks][-1] == ["docker"]
    for anchors in lock["anchors"].values():  # scripted agents or fixed numbers only
        for a in anchors.values():
            assert a["from"] == "fixed" or a["from"].startswith(("scripted/", "basics_agents.py"))
    with pytest.MonkeyPatch.context() as mp:
        for key in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
            mp.delenv(key, raising=False)
        mp.setattr(bench, "requirement_missing", lambda name: "needs Docker (test)")
        out, path = bench.run_bench(
            "agentplay-basics", {"use": "scripted/random"}, out=tmp_path, echo=quiet
        )
    assert out["skipped"] == [{"task": "sandbox-hello", "reason": "it needs Docker (test)"}]
    assert all(t["normalised"]["value"] == 0.0 for t in out["tasks"] if t["state"] == "scored")
    assert out["cost_usd"] == 0.0 and bench.verify(path) == []


def test_BEN_010_shipped_submissions_score_0_and_1() -> None:
    random_sub = SHIPPED / "scripted-random" / "submission.json"
    reference = SHIPPED / "reference" / "submission.json"
    assert bench.verify(random_sub) == [] and bench.verify(reference) == []
    low = json.loads(random_sub.read_text(encoding="utf-8"))
    high = json.loads(reference.read_text(encoding="utf-8"))
    lock = json.loads((BASICS / "suite.lock").read_text(encoding="utf-8"))
    assert low["suite"]["sha256"] == high["suite"]["sha256"] == lock["sha256"]
    for t in low["tasks"]:
        if t["baseline"]["from"] == "scripted/random":
            assert t["normalised"]["value"] == 0.0, t["id"]
    for t in high["tasks"]:
        assert t["normalised"]["value"] == 1.0, t["id"]
    assert not high["partial"] and high["score"]["value"] == 1.0
    assert not low["partial"] and low["score"]["value"] == 0.0


def test_ADP_013_biased_bot_is_deterministic_and_free() -> None:
    def moves(seed: int) -> List[str]:
        bot = BiasedAgent({"favourite": "rock", "p": 0.7})
        bot.reset(seed, "b")
        return [bot.act({"actions": ["rock", "paper", "scissors"]})["action"] for _ in range(200)]

    assert moves(3) == moves(3) and moves(3) != moves(4)
    share = moves(3).count("rock") / 200
    assert 0.7 < share < 0.9  # 0.7 + 0.3 / 3
    sure = BiasedAgent({"favourite": "paper", "p": 1.0})
    sure.reset(1, "a")
    assert {sure.act({"actions": ["rock", "paper"]})["action"] for _ in range(20)} == {"paper"}
    assert BiasedAgent.kind == "scripted"


# ---------------- BEN-011..013: leaderboards and docs ----------------


def fake_submission(folder: Path, name: str, value: float, low: float, high: float) -> Path:
    sub = json.loads((SHIPPED / "scripted-random" / "submission.json").read_text(encoding="utf-8"))
    sub["agent"]["name"] = name
    sub["score"] = {"value": value, "low": low, "high": high}
    for t in sub["tasks"]:
        t["runs"] = []
    path = folder / name / "submission.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(sub), encoding="utf-8")
    return path


def test_BEN_011_board_ranks_and_marks_overlaps(tmp_path: Path) -> None:
    subs = [
        fake_submission(tmp_path, "a", 0.5, 0.3, 0.7),
        fake_submission(tmp_path, "b", 0.6, 0.45, 0.75),
        fake_submission(tmp_path, "c", 0.1, 0.0, 0.2),
    ]
    partial = json.loads(subs[2].read_text(encoding="utf-8"))
    partial.update(score=None, partial=True, skipped=[{"task": "guess", "reason": "budget"}])
    partial["agent"]["name"] = "d"
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "submission.json").write_text(json.dumps(partial), encoding="utf-8")
    board, _ = bench.board_data(subs + [tmp_path / "d"])
    (group,) = board["groups"]
    order = [(e["rank"], e["agent"], e["close_to_next"]) for e in group["entries"]]
    assert order == [(1, "b", True), (2, "a", False), (3, "c", False), (None, "d", False)]
    assert group["notes"] == ["b and a: intervals overlap, not clearly different"]
    entry = group["entries"][0]
    for key in ("cost_usd", "tokens", "model_revisions", "created", "tasks", "score"):
        assert key in entry
    assert "partial: no combined score" in bench.format_board(board)


def test_BEN_012_board_page_rules_and_replay_links(tmp_path: Path) -> None:
    subs = [SHIPPED / "scripted-random", SHIPPED / "reference"]
    folder = bench.write_board(subs, tmp_path / "board")
    html = (folder / "board.html").read_text(encoding="utf-8")
    board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
    assert "connect-src 'none'" in html and "default-src 'none'" in html  # SPEC-012 rules
    assert '<script type="application/json" id="agentplay-board">' in html
    assert "http://" not in html.replace("http://www.w3.org", "")
    pages = [
        r["page"]
        for g in board["groups"]
        for e in g["entries"]
        for t in e["tasks"].values()
        for r in t["runs"]
    ]
    assert len(pages) == 166 and len(set(pages)) == 166
    for page in pages:
        assert page.startswith("replays/") and (folder / page).is_file()
    js = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    assert "function renderLeaderboard" in js and "function replayLink" in js


BOARD_JS = """
const {chromium} = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage(); const errors = [];
  p.on('pageerror', e => errors.push(String(e)));
  await p.goto(process.argv[2]); await p.waitForTimeout(200);
  const rows = await p.$$eval('#board-groups table:first-of-type tbody tr', r => r.map(x => x.textContent));
  await p.click('a[href="#runs-0-0-guess"]'); await p.waitForTimeout(200);
  const open = await p.evaluate(() => document.getElementById('runs-0-0-guess').closest('details').open);
  await p.click('#runs-0-0-guess a'); await p.waitForLoadState();
  console.log(JSON.stringify({errors, rows, open, title: await p.title()})); await b.close();
})();
"""


def _browser() -> bool:
    if not shutil.which("node"):
        return False
    return (
        subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0
    )


@pytest.mark.skipif(not _browser(), reason="needs node with the playwright package")
def test_BEN_012_board_in_the_browser(tmp_path: Path) -> None:
    folder = bench.write_board([SHIPPED / "reference", SHIPPED / "scripted-random"], tmp_path)
    script = tmp_path / "board.js"
    script.write_text(BOARD_JS, encoding="utf-8")
    r = subprocess.run(
        ["node", str(script), (folder / "board.html").as_uri()],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["errors"] == [] and out["open"]
    assert out["rows"][0].startswith("1reference1.00") and "scripted-random" in out["rows"][1]
    assert out["title"].startswith("guess · guess-1.jsonl")


def test_BEN_013_docs_explain_publishing_and_overfitting() -> None:
    text = (ROOT / "docs" / "guides" / "benchmarks.md").read_text(encoding="utf-8")
    for phrase in ("GitHub Pages", "Hugging Face Space", "seeds are public", "overfit", "Held-out"):
        assert phrase in text, phrase
    assert "guides/benchmarks.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")


# ---------------- CLI-019 ----------------


def test_CLI_019_bench_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = make_suite(tmp_path / "s", lock=False)
    assert main(["bench", "lock", str(folder)]) == 0
    assert "locked tiny 1.0.0" in capsys.readouterr().out
    assert (
        main(
            [
                "bench",
                "run",
                str(folder / "suite.yaml"),
                "--agent",
                "scripted/random",
                "--out",
                str(tmp_path / "r"),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "tiny 1.0.0 · scripted-random: score" in out and "submission.json" in out
    sub = tmp_path / "r" / "tiny-1.0.0" / "scripted-random" / "submission.json"
    assert main(["bench", "verify", str(sub)]) == 0
    assert "matches its logs" in capsys.readouterr().out
    assert main(["bench", "board", str(sub), "--out", str(tmp_path / "b")]) == 0
    assert "board.html" in capsys.readouterr().out and (tmp_path / "b" / "board.html").is_file()

    data = json.loads(sub.read_text(encoding="utf-8"))
    data["tokens"] = 5
    sub.write_text(json.dumps(data), encoding="utf-8")
    assert main(["bench", "verify", str(sub.parent)]) == 1
    assert "does not match its logs (1 difference)" in capsys.readouterr().err

    assert main(["bench", "run", "no-such-suite", "--agent", "scripted/random"]) == 2
    err = capsys.readouterr().err
    assert (
        "no suite with this name" in err and "agentplay-basics" in err and "[config.invalid]" in err
    )
