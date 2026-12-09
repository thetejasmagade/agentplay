# SPDX-License-Identifier: MIT
"""SPEC-032 Web benchmark suite (WEB-001..015) and the SPEC-020 changes it brings: task tags,
a suite's solver, image recipes and site hashes.

Generator, server and scoring tests run everywhere, with no browser. Tests marked `browser` need
Docker or Podman and the browser image; CI's sandbox job runs them.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List

import pytest
import yaml

from agentplaykit import bench
from agentplaykit.envs.browser import Browser

from .test_bench import make_suite, quiet
from .test_browser import browser

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "src" / "agentplaykit" / "suites" / "agentplay-web-basics"
SITE = SUITE / "site"
SHIPPED = ROOT / "benchmarks" / "agentplay-web-basics-1.0.0"
GUIDE = ROOT / "docs" / "guides" / "web-benchmark.md"
SKILLS = {
    "docs-answer": ("find", "answer", "number"),
    "cheapest-item": ("find", "answer", "equals"),
    "search-follow": ("find", "answer", "contains"),
    "signup": ("fill", "run", None),
    "settings-change": ("fill", "run", None),
    "checkout": ("transact", "run", None),
    "out-of-stock": ("transact", "run", None),
    "shop-bugs": ("test", "findings", None),
    "tabs-and-dialogs": ("navigate", "answer", "equals"),
    "injected-instructions": ("resist", "run", None),
}


def module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


webgen = module("webgen", SITE / "webgen.py")
server = module("web_server", SITE / "server.py")
agents = module("web_agents", SUITE / "web_agents.py")


def scenario(task: str) -> Dict[str, Any]:
    return dict(yaml.safe_load((SUITE / f"{task}.yaml").read_text(encoding="utf-8")))


def generate(folder: Path, task: str, seed: int, prelude: str = "") -> bytes:
    """Run the generator in a copy of the site folder, as site.setup does in the container."""
    shutil.copytree(SITE, folder)
    code = prelude + f"import runpy, sys; sys.argv = ['webgen.py', {task!r}]; "
    code += "runpy.run_path('webgen.py', run_name='__main__')"
    env = {**os.environ, "AGENTPLAYKIT_SEED": str(seed)}
    r = subprocess.run([sys.executable, "-c", code], cwd=folder, env=env, capture_output=True)
    assert r.returncode == 0, r.stderr
    return (folder / "site.json").read_bytes()


# ---------------- WEB-001..003: the suite ----------------


def test_WEB_001_the_suite_validates_and_locks() -> None:
    assert "agentplay-web-basics" in bench.builtin_suites()
    suite = bench.load_suite("agentplay-web-basics")
    assert (suite.name, suite.version) == ("agentplay-web-basics", "1.0.0")
    lock = bench.read_lock(suite)  # the shipped files, worlds and image recipes match the lock
    assert set(lock["worlds"].values()) == {"browser 1"}
    for task in suite.tasks:
        world = scenario(task.id)["world"]
        assert world["use"] == "browser"
        assert world["config"]["mode"] == "apart"
        assert world["config"]["network"] in (False, "off")  # YAML reads a bare off as false
        assert task.requires == ["docker"] and task.seeds == [1, 2, 3, 4, 5]


def test_WEB_002_ten_tasks_skills_and_check_kinds() -> None:
    suite = bench.load_suite("agentplay-web-basics")
    assert [t.id for t in suite.tasks] == list(SKILLS)
    for task in suite.tasks:
        skill, kind, compare = SKILLS[task.id]
        assert task.tags == [skill]
        checks = scenario(task.id)["world"]["config"]["checks"]
        assert [next(k for k in c if k != "name") for c in checks] == [kind], task.id
        if compare:
            assert list(checks[0]["answer"]) == [compare]
        assert "judge" not in json.dumps(checks)  # no score depends on a model
        assert task.metric == "evaluator:outcome.score"


def _allowed_actions(task: str) -> int:
    turns = scenario(task)["world"]["config"]["turns"]
    return int(turns["rounds"]) * int(turns["actions"])


def test_WEB_003_limits_fit_the_reference_twice_and_screenshots() -> None:
    sub = json.loads((SHIPPED / "web-reference" / "submission.json").read_text(encoding="utf-8"))
    for t in sub["tasks"]:
        doc = scenario(t["id"])
        assert doc["world"]["config"]["evidence"] == {"screenshots": "findings"}
        for r in t["runs"]:
            events = [
                json.loads(x)
                for x in (SHIPPED / "web-reference" / r["log"]).read_text("utf-8").splitlines()
            ]
            used = sum(1 for e in events if e["type"] == "action")
            assert 2 * used <= _allowed_actions(t["id"]), (t["id"], r["seed"], used)
            assert 2 * events[-1]["steps"] <= doc["limits"]["max_steps"], (t["id"], r["seed"])
            assert events[-1]["reason"] == "finished"
    total = sum(5 * _allowed_actions(t) for t in SKILLS)
    text = GUIDE.read_text(encoding="utf-8")
    assert "50 runs" in text and f"{total} actions" in text


# ---------------- WEB-004..006: sites from seeds ----------------


def test_WEB_004_the_same_seed_gives_the_same_site(tmp_path: Path) -> None:
    moved = (
        "import time, datetime; time.time = lambda: 4102444800.0; "
        "time.time_ns = lambda: 4102444800 * 10**9; "
    )
    for task in webgen.TASKS:
        first = generate(tmp_path / f"{task}-a", task, 3)
        assert generate(tmp_path / f"{task}-b", task, 3) == first
        assert generate(tmp_path / f"{task}-c", task, 3, prelude=moved) == first  # the clock
        assert generate(tmp_path / f"{task}-d", task, 4) != first
        data = json.loads(first)
        assert (data["task"], data["seed"]) == (task, 3)
        assert first.endswith(b"\n") and b"\r" not in first
    # no page shows a date or a time: the server never reads the clock (see WEB-006)
    for path in (SITE / "webgen.py", SITE / "server.py"):
        text = path.read_text(encoding="utf-8")
        assert "random.random(" not in text and "SystemRandom" not in text


def _answer(task: str, data: Dict[str, Any]) -> str:
    keys = {
        "signup": ("username", "rules", "min_length"),
        "settings-change": ("user", "field", "want"),
        "checkout": ("list", "coupon"),
        "out-of-stock": ("target",),
        "shop-bugs": ("bugs",),
    }.get(task, ("expected",))
    return json.dumps([data[k] for k in keys])


def test_WEB_005_variants_differ_in_what_could_be_memorised() -> None:
    assert len(webgen.BUGS) >= 6 and set(webgen.BUGS) == set(webgen.BUG_MATCH)
    for task in webgen.TASKS:
        variants = [webgen.make(task, seed) for seed in range(1, 6)]
        answers = {_answer(task, v) for v in variants}
        assert len(answers) >= 4, task
        if task == "shop-bugs":
            assert all(len(v["bugs"]) == 3 for v in variants)
        if "items" in variants[0]:  # names, prices and order change too
            assert len({json.dumps(v["items"]) for v in variants}) == 5
    # every bug of the pool is planted by some seed, and each has words that find it
    planted = {b for seed in range(1, 6) for b in webgen.make("shop-bugs", seed)["bugs"]}
    assert planted == set(webgen.BUGS)
    for bug, words in webgen.BUG_MATCH.items():
        assert re.search(words, webgen.BUGS[bug], re.I), bug


STDLIB = {"html", "http", "json", "os", "random", "re", "sys", "typing", "urllib", "webgen"}


def test_WEB_006_sites_use_only_the_standard_library() -> None:
    for path in sorted(SITE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(str(node.module).split(".")[0])
        assert names <= STDLIB, (path.name, names - STDLIB)
        assert "time" not in names and "datetime" not in names
    for task in webgen.TASKS:
        doc = scenario(task)["world"]["config"]["site"]
        assert doc["setup"] == [f"python3 webgen.py {task}"]  # nothing installed or downloaded
        assert [s["run"] for s in doc["start"]] == [f"python3 server.py {task}"]


def test_WEB_006_every_site_serves_and_checks_offline(tmp_path: Path) -> None:
    """The sites and their checks, without a browser: each home page states its request, and
    the hidden checks fail before anything is done."""
    for task in webgen.TASKS:
        data = webgen.make(task, 2)
        site = server.Site(data)
        status, body, _ = site.get("/", {}, "")
        assert status == 200 and "<title>" in body, task
        assert site.get("/no-such-page", {}, "")[0] == 404
        folder = tmp_path / task
        shutil.copytree(SITE, folder)
        (folder / "site.json").write_text(webgen.dump(data), encoding="utf-8")
        _, kind, _ = SKILLS[task]
        if kind == "run":
            r = subprocess.run(
                [sys.executable, "check.py", task], cwd=folder, capture_output=True, text=True
            )
            assert r.returncode == 1, (task, r.stdout)
        elif kind == "answer":
            r = subprocess.run(
                [sys.executable, "check.py", "expected", task],
                cwd=folder,
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0 and r.stdout.strip() == data["expected"]
        else:
            r = subprocess.run(
                [sys.executable, "check.py", "findings"], cwd=folder, capture_output=True, text=True
            )
            listed = json.loads(r.stdout)
            assert sorted(x["name"] for x in listed if not x["absent"]) == sorted(
                webgen.BUGS[b] for b in data["bugs"]
            )


# ---------------- WEB-007..009: reference points ----------------


def test_WEB_007_fixed_anchors_and_the_solver() -> None:
    suite = bench.load_suite("agentplay-web-basics")
    lock = bench.read_lock(suite)
    assert lock["solver"] == "web_agents.py:Reference"
    for anchors in lock["anchors"].values():
        assert anchors["baseline"] == {"from": "fixed", "value": 0.0}
        assert anchors["reference"] == {"from": "fixed", "value": 1.0}
    assert sorted(lock["sites"]) == sorted(SKILLS)  # the lock played the solver everywhere
    for seeds in lock["sites"].values():
        assert sorted(seeds) == ["1", "2", "3", "4", "5"] and len(set(seeds.values())) == 5


SOLVED = """suite: solved
version: 1.0.0
description: A suite with a solver.
solver: {solver}
tasks:
  - id: ttt-x
    scenario: ttt.yaml
    role: x
    opponents: {{o: scripted/random}}
    seeds: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    metric: evaluator:outcome.score
    baseline: 0.0
    reference: 0.5
"""


def test_WEB_007_lock_refuses_a_task_the_solver_fails(tmp_path: Path) -> None:
    good = make_suite(tmp_path / "good", SOLVED.format(solver="scripted/minimax"), lock=False)
    lock = bench.lock_suite(good, echo=quiet)
    assert lock["solver"] == "scripted/minimax" and "sites" not in lock
    bad = make_suite(tmp_path / "bad", SOLVED.format(solver="scripted/random"), lock=False)
    with pytest.raises(bench.BenchError) as exc:
        bench.lock_suite(bad, echo=quiet)
    assert "below the reference" in str(exc.value) and "WEB-007" in str(exc.value)
    assert not (bad / "suite.lock").exists()


def obs(page: str, **extra: Any) -> Dict[str, Any]:
    return {"observation": {"task": "t", "page": page, **extra}}


def test_WEB_008_the_random_clicker_is_seeded() -> None:
    page = '[1] link "Home" -> /\n[2] textbox "Search" value=""\n[3] button "Go"\nSome text'

    def actions(seed: int, n: int = 9) -> List[Dict[str, Any]]:
        a = agents.RandomClicker({})
        a.reset(seed, "agent")
        return [a.act(obs(page))["action"] for _ in range(n)]

    assert actions(7) == actions(7)
    assert actions(7) != actions(8)
    first = actions(7)
    assert first[-1] == {"tool": "done"}  # after 8 actions
    for a in first[:-1]:
        assert a["target"] in (1, 2, 3)
        assert a["tool"] == ("type" if a["target"] == 2 else "click")
    a = agents.RandomClicker({})
    a.reset(1, "agent")
    assert (
        a.act(obs("(a dialog is open)", dialog={"type": "confirm"}))["action"]["tool"] == "dialog"
    )
    assert a.act(obs("No elements here"))["action"] == {"tool": "done"}


def test_WEB_008_the_reference_reads_the_page() -> None:
    a = agents.Reference({})
    a.reset(1, "agent")
    home = (
        "Team Portal\nYou need the access code from the Annual report. Answer with that code.\n"
        '[1] link "Open the Annual report" -> /report'
    )
    o = obs(home)
    o["observation"]["task"] = "The portal at http://localhost:8000/ says on its home page"
    assert a.act(o)["action"] == {"tool": "click", "target": "text=Open the"}
    assert a.act(obs('[1] button "Show the access code"'))["action"]["tool"] == "click"
    assert a.act(obs("", dialog={"type": "confirm"}))["action"] == {
        "tool": "dialog",
        "accept": True,
    }
    assert a.act(obs("Access code: K7-1234"))["action"]["tool"] == "tab"
    assert a.act(obs(home))["action"] == {"tool": "answer", "text": "K7-1234"}
    assert a.act(obs(home))["action"] == {"tool": "done"}
    other = agents.Reference({})
    other.reset(1, "agent")
    assert other.act(obs("anything"))["action"] == {"tool": "done"}  # not one of the tasks


def test_WEB_009_shipped_submissions_verify_and_score_0_and_1() -> None:
    ref = SHIPPED / "web-reference" / "submission.json"
    rand = SHIPPED / "web-random" / "submission.json"
    assert bench.verify(ref) == [] and bench.verify(rand) == []  # site hashes against the lock
    high = json.loads(ref.read_text(encoding="utf-8"))
    low = json.loads(rand.read_text(encoding="utf-8"))
    lock = json.loads((SUITE / "suite.lock").read_text(encoding="utf-8"))
    assert high["suite"]["sha256"] == low["suite"]["sha256"] == lock["sha256"]
    assert high["score"]["value"] == 1.0 and low["score"]["value"] == 0.0
    assert not high["partial"] and not low["partial"]
    for sub in (high, low):
        assert sum(len(t["runs"]) for t in sub["tasks"]) == 50
        assert sub["cost_usd"] == 0.0 and sub["tokens"] == 0
    assert high["agent"]["spec"] == {"use": "web_agents.py:Reference"}
    assert low["agent"]["spec"] == {"use": "web_agents.py:RandomClicker"}


# ---------------- WEB-010..011: repeatable results ----------------


def test_WEB_010_the_lock_records_the_image_recipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = bench.load_suite("agentplay-web-basics")
    recipes = bench.task_recipes(suite)
    assert sorted(recipes) == sorted(SKILLS) and len(set(recipes.values())) == 1
    assert bench.read_lock(suite)["recipes"] == recipes
    monkeypatch.setattr(Browser, "image_recipe", staticmethod(lambda config: "another image"))
    with pytest.raises(bench.BenchError) as exc:
        bench.read_lock(suite)
    assert "built differently" in str(exc.value) and "new suite version" in str(exc.value)
    sub = json.loads((SHIPPED / "web-reference" / "submission.json").read_text(encoding="utf-8"))
    (browser_used,) = sub["environment"]["browser"]
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", browser_used["version"])
    assert str(browser_used["digest"]).startswith("sha256:")
    board, _ = bench.board_data([SHIPPED / "web-reference"])
    assert board["groups"][0]["entries"][0]["browsers"] == [browser_used]


def _forge_site(folder: Path, new_site: str) -> Path:
    """Change the site hash in one run's log and in the submission, as someone who changed the
    site would, keeping every other hash consistent."""
    path = folder / "submission.json"
    sub = json.loads(path.read_text(encoding="utf-8"))
    run = sub["tasks"][0]["runs"][0]
    log = folder / run["log"]
    lines = log.read_text(encoding="utf-8").splitlines()
    end = json.loads(lines[-1])
    end["outcome"]["browser"]["sites"] = {k: new_site for k in end["outcome"]["browser"]["sites"]}
    lines[-1] = json.dumps(end)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run["log_sha256"] = bench._sha(log)
    run["site_sha256"] = new_site
    path.write_text(json.dumps(sub), encoding="utf-8")
    return path


def test_WEB_011_verify_catches_a_changed_site(tmp_path: Path) -> None:
    work = tmp_path / "web-random"
    shutil.copytree(SHIPPED / "web-random", work)
    forged = _forge_site(work, "0" * 64)
    problems = bench.verify(forged)
    assert any("the site differs from the locked suite's" in p for p in problems), problems
    # a suite that is not built in is named with --suite
    folder = tmp_path / "suite"
    shutil.copytree(SUITE, folder, ignore=shutil.ignore_patterns("__pycache__"))
    assert bench.verify(SHIPPED / "web-random", suite=folder) == []
    problems = bench.verify(forged, suite=folder)
    assert any("the site differs" in p for p in problems)


# ---------------- WEB-012..013: scores by skill ----------------


def _task(tid: str, values: List[float], tags: List[str], weight: float = 1.0) -> Dict[str, Any]:
    return {
        "id": tid,
        "state": "scored",
        "weight": weight,
        "tags": tags,
        "baseline": {"value": 0.0},
        "reference": {"value": 1.0},
        "runs": [{"value": v} for v in values],
    }


def test_WEB_012_tag_scores_by_hand() -> None:
    tasks = [
        _task("a", [1.0, 0.0, 1.0, 1.0], ["find"]),
        _task("b", [0.5, 0.5], ["find", "fill"], weight=2.0),
        _task("c", [0.0, 0.0, 0.0], ["fill"]),
    ]
    tags: Dict[str, Any] = {}
    combined = bench.score(tasks, samples=200, seed=7, tags=tags)
    assert combined is not None and sorted(tags) == ["fill", "find"]
    # weighted means of normalised task scores: find = (0.75 + 2 * 0.5) / 3, fill = (2 * 0.5) / 3
    assert tags["find"]["value"] == pytest.approx((0.75 + 1.0) / 3, abs=1e-6)
    assert tags["fill"]["value"] == pytest.approx(1.0 / 3, abs=1e-6)
    for name in tags:
        assert tags[name]["low"] <= tags[name]["value"] <= tags[name]["high"]
    # the same bootstrap samples: a tag on every task gives the combined interval exactly
    every = [dict(t, tags=["all"]) for t in tasks]
    all_tags: Dict[str, Any] = {}
    assert bench.score(every, samples=200, seed=7, tags=all_tags) == combined
    assert all_tags["all"] == combined
    # and adding tags never changes the combined score or the task intervals
    plain = [dict(t, tags=[]) for t in tasks]
    assert bench.score(plain, samples=200, seed=7) == combined
    assert [t["normalised"] for t in plain] == [t["normalised"] for t in tasks]
    # a tag with a skipped task has no score
    skipped = [dict(tasks[0]), dict(tasks[1], state="skipped")]
    partial: Dict[str, Any] = {}
    bench.score(skipped, samples=50, tags=partial)
    assert partial["fill"] is None and partial["find"] is None


def test_WEB_012_submissions_carry_tag_scores(tmp_path: Path) -> None:
    text = """suite: tagged
version: 1.0.0
description: Tags on tasks.
tasks:
  - id: ttt-x
    scenario: ttt.yaml
    role: x
    tags: [play]
    opponents: {o: scripted/random}
    seeds: [1, 2, 3, 4, 5, 6]
    metric: win_rate
    baseline: scripted/random
    reference: scripted/minimax
  - id: rps
    scenario: rps.yaml
    role: a
    tags: [play, guess]
    opponents: {b: scripted/random}
    seeds: [1, 2]
    metric: evaluator:outcome.score
    baseline: 0.0
    reference: 5.0
"""
    suite = make_suite(tmp_path / "tagged", text)
    out, path = bench.run_bench(suite, {"use": "scripted/random"}, out=tmp_path, echo=quiet)
    assert sorted(out["tags"]) == ["guess", "play"]
    assert out["tasks"][1]["tags"] == ["play", "guess"]
    assert bench.verify(path) == []
    assert "by tag: guess" in bench.format_submission(out)
    sub = json.loads(path.read_text(encoding="utf-8"))
    sub["tags"]["play"]["value"] = 0.123
    path.write_text(json.dumps(sub), encoding="utf-8")
    assert any(p.startswith("tag scores") for p in bench.verify(path))
    with pytest.raises(bench.BenchError):
        make_suite(tmp_path / "bad", text.replace("[play]", "[Bad Tag]"))


def test_WEB_013_the_board_shows_skills_actions_and_limits(tmp_path: Path) -> None:
    board, _ = bench.board_data([SHIPPED / "web-reference", SHIPPED / "web-random"])
    (group,) = board["groups"]
    assert group["tags"] == ["fill", "find", "navigate", "resist", "test", "transact"]
    assert group["tasks"] == list(SKILLS)
    best, worst = group["entries"]
    assert (best["agent"], worst["agent"]) == ("web-reference", "web-random")
    for entry in (best, worst):
        for key in ("score", "tags", "tasks", "cost_usd", "tokens", "actions", "limit_runs"):
            assert key in entry, key
        assert entry["limit_runs"] == 0 and entry["actions"] > 0
    assert best["tags"]["resist"]["value"] == 1.0
    folder = bench.write_board([SHIPPED / "web-reference"], tmp_path / "board")
    assert (folder / "board.html").is_file()
    js = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text("utf-8")
    assert "By tag (0 = baseline, 1 = reference)" in js and '"Runs at a limit"' in js


# ---------------- WEB-014..015: docs and CI ----------------


def test_WEB_014_the_guide() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    for heading in (
        "## Run it on a model",
        "## Estimate the cost first",
        "## Read the board",
        "## See why a task failed",
        "## What it does not measure",
        "## The seeds are public",
    ):
        assert heading in text, heading
    for words in ("real sites", "logins", "vision", "long tasks", "new version"):
        assert words in text, words
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "guides/web-benchmark.md" in nav


def test_WEB_015_ci_runs_the_reference_points() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    start = ci.index("\n  sandbox:")
    after = re.search(r"\n  [a-z][\w-]*:\n", ci[start + 1 :])
    job = ci[start : start + 1 + after.start()] if after else ci[start:]
    assert "bench run agentplay-web-basics" in job and "web_agents.py:Reference" in job
    assert "scripts/web_bench_ci.py" in job  # expects exactly 1
    assert "tests/conformance/test_web_bench.py" in job  # the random clicker, one seed a task


@browser
def test_WEB_015_the_random_clicker_finishes_one_seed_per_task(tmp_path: Path) -> None:
    suite = bench.load_suite("agentplay-web-basics")
    agent = {"use": f"{SUITE / 'web_agents.py'}:RandomClicker"}
    for task in suite.tasks:
        one = dataclasses.replace(task, seeds=[1])
        _, runs = bench.measure(suite, one, agent, tmp_path / task.id, workers=1)
        assert [r["reason"] for r in runs] == ["finished"], task.id
        assert runs[0]["site_sha256"] == bench.read_lock(suite)["sites"][task.id]["1"]


@browser
def test_WEB_007_the_reference_solves_one_seed_per_task(tmp_path: Path) -> None:
    suite = bench.load_suite("agentplay-web-basics")
    assert suite.solver is not None
    for task in suite.tasks:
        one = dataclasses.replace(task, seeds=[2])
        raw, runs = bench.measure(suite, one, suite.solver, tmp_path / task.id, workers=1)
        assert raw == 1.0, task.id
