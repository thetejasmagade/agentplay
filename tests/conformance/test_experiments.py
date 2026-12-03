# SPDX-License-Identifier: MIT
"""SPEC-019 Experiments (EXP-001..013), with CLI-018 and RPT-022."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import jsonschema
import pytest

from agentplaykit.cli.main import main
from agentplaykit.core import load_schema, read_log
from agentplaykit.evals.report import build_report, collect_logs
from agentplaykit.experiments import (
    ExperimentError,
    check_experiment,
    format_plan,
    load_experiment,
    plan,
    provider_of,
    read_manifest,
    run_experiment,
    set_path,
    status,
)
from agentplaykit.scenario import load_scenario, run_scenario

from .fakes import FakeServer

TTT = """\
agentplay: 1
name: ttt
seed: 1
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/random}
  - {id: o, use: scripted/random}
"""


def write(folder: Path, experiment: str, scenario: str = TTT) -> Path:
    (folder / "ttt.yaml").write_text(scenario, encoding="utf-8")
    path = folder / "exp.yaml"
    path.write_text(experiment, encoding="utf-8")
    return path


def quiet(text: str) -> None:
    pass


def normalised(log: Path) -> List[Dict[str, Any]]:
    out = []
    for e in read_log(log).events:
        for key in ("ts", "run_id", "duration_s"):
            e.pop(key, None)
        out.append(e)
    return out


SMALL = """\
agentplay: 1
experiment: small
scenarios: [ttt.yaml]
entrants:
  - {name: minimax, use: scripted/minimax}
  - {name: random, use: scripted/random}
  - {name: random+memory, use: scripted/random, wrap: [memory]}
seating: all
vary:
  limits.max_illegal: [3, 5]
seeds: 2
"""


# ---------------- the experiment file (EXP-001, EXP-002) ----------------


def test_EXP_001_cells_from_seating_vary_and_seeds(tmp_path: Path) -> None:
    exp = load_experiment(write(tmp_path, SMALL))
    assert exp.name == "small" and len(exp.cells) == 6 * 2  # 6 seatings x 2 values
    assert all(c.seeds == [1, 2] for c in exp.cells)  # the scenario's seed and the next
    first = exp.cells[0]
    assert first.seating == {"x": "minimax", "o": "random"}
    assert first.vary == {"limits.max_illegal": 3}
    assert first.doc["agents"][0] == {"id": "x", "name": "minimax", "use": "scripted/minimax"}
    assert first.doc["limits"]["max_illegal"] == 3
    assert first.label == "ttt x=minimax o=random max_illegal=3"
    assert len({c.id for c in exp.cells}) == 12

    each = load_experiment(write(tmp_path, SMALL.replace("seating: all", "seating: each")))
    assert len(each.cells) == 2 * 3 * 2  # roles x entrants x values
    assert {tuple(c.seating) for c in each.cells} == {("x",), ("o",)}
    fixed = load_experiment(
        write(
            tmp_path,
            "agentplay: 1\nexperiment: f\nscenarios: [ttt.yaml]\nseeds: [7, 9]\n"
            "limits: {max_steps: 50}\nvary: {world.config.x: [1], agents.o.config.say: [[hi]]}\n",
        )
    )
    assert len(fixed.cells) == 1 and fixed.cells[0].seeds == [7, 9]
    doc = fixed.cells[0].doc
    assert doc["limits"]["max_steps"] == 50 and doc["world"]["config"] == {"x": 1}
    assert doc["agents"][1]["config"] == {"say": ["hi"]}


@pytest.mark.parametrize(
    "text,where",
    [
        ("agentplay: 1\nexperiment: Bad Name\nscenarios: [ttt.yaml]\nseeds: 1\n", "experiment"),
        ("agentplay: 1\nexperiment: x\nscenarios: [ttt.yaml]\n", ""),
        (
            "agentplay: 1\nexperiment: x\nscenarios: [ttt.yaml]\nseeds: 1\nvary: {rounds: [1]}\n",
            "vary",
        ),
        ("agentplay: 1\nexperiment: x\nscenarios: [ttt.yaml]\nseeds: 1\nseating: all\n", "seating"),
        (
            "agentplay: 1\nexperiment: x\nscenarios: [ttt.yaml]\nseeds: 1\nseating: all\n"
            "entrants: [{use: scripted/random}, {use: scripted/minimax}]\n",
            "entrants",
        ),
        ("agentplay: 1\nexperiment: x\nscenarios: [nope.yaml]\nseeds: 1\n", "scenarios[0]"),
        (
            "agentplay: 1\nexperiment: x\nscenarios: [ttt.yaml]\nseeds: 1\nvary: {agents.z.use: [a]}\n",
            "vary.agents.z.use",
        ),
    ],
)
def test_EXP_001_problems(tmp_path: Path, text: str, where: str) -> None:
    with pytest.raises(ExperimentError) as info:
        load_experiment(write(tmp_path, text))
    assert any(p.field.startswith(where) for p in info.value.problems), info.value.problems
    schema = load_schema("experiment.schema.json")
    assert schema["required"] == ["agentplay", "experiment", "scenarios", "seeds"]


def test_EXP_001_set_path() -> None:
    doc: Dict[str, Any] = {"agents": [{"id": "x"}], "limits": {}}
    set_path(doc, "limits.max_steps", 5)
    set_path(doc, "agents.x.config.temperature", 0.3)
    assert doc == {
        "agents": [{"id": "x", "config": {"temperature": 0.3}}],
        "limits": {"max_steps": 5},
    }
    with pytest.raises(KeyError):
        set_path(doc, "agents.y.use", "a")


def test_EXP_002_check_reports_cell_problems_without_importing(tmp_path: Path) -> None:
    (tmp_path / "boom.py").write_text("raise SystemExit('imported!')\n", encoding="utf-8")
    text = SMALL.replace(
        "  - {name: random, use: scripted/random}\n",
        "  - {name: random, use: scripted/randomm}\n  - {name: boom, use: boom.py:X}\n",
    )
    problems = check_experiment(write(tmp_path, text))
    assert problems and all(p.field.startswith("cell ttt ") for p in problems)
    assert any('unknown agent "scripted/randomm"' in p.what for p in problems)
    assert check_experiment(write(tmp_path, SMALL)) == []


# ---------------- planning and running (EXP-003..007) ----------------


def test_EXP_003_plan(tmp_path: Path) -> None:
    path = write(tmp_path, SMALL)
    exp = load_experiment(path)
    p = plan(exp, tmp_path / "runs")
    assert (p["runs"], p["left"], len(p["cells"])) == (24, 24, 12)
    assert p["max_cost_usd"] == 24.0 and p["expected_cost_usd"] is None
    text = format_plan(p)
    assert "12 cells, 24 runs, 24 left" in text and "at most $24.00" in text
    assert "no earlier runs to estimate" in text
    run_experiment(path, tmp_path / "runs", echo=quiet)
    later = plan(exp, tmp_path / "runs")
    assert later["left"] == 0 and later["expected_cost_usd"] == 0.0
    assert later["estimated_from"] == 24
    unbounded = load_experiment(write(tmp_path, SMALL + "limits: {max_cost_usd: null}\n"))
    assert "no upper bound" in format_plan(plan(unbounded, tmp_path / "other"))


def test_EXP_004_runs_play_exactly_as_play_does(tmp_path: Path) -> None:
    path = write(tmp_path, SMALL)
    manifest = run_experiment(path, tmp_path / "runs", echo=quiet)
    folder = tmp_path / "runs" / "small"
    exp = load_experiment(path)
    cell = exp.cells[0]
    log = folder / cell.id / "ttt-2.jsonl"
    assert log.is_file() and {r["state"] for r in manifest["runs"]} == {"done"}
    (tmp_path / "cell.yaml").write_text(cell.text, encoding="utf-8")
    scenario = load_scenario(tmp_path / "cell.yaml")
    import dataclasses

    direct = run_scenario(dataclasses.replace(scenario, seed=2, log_path=str(tmp_path / "d.jsonl")))
    assert direct.reason == "finished"
    assert normalised(log) == normalised(tmp_path / "d.jsonl")


def test_EXP_005_workers_give_identical_logs(tmp_path: Path) -> None:
    path = write(tmp_path, SMALL)
    run_experiment(path, tmp_path / "one", echo=quiet)
    run_experiment(path, tmp_path / "three", workers=3, echo=quiet)
    a = sorted((tmp_path / "one" / "small").glob("*/*.jsonl"))
    b = sorted((tmp_path / "three" / "small").glob("*/*.jsonl"))
    assert len(a) == len(b) == 24
    assert [x.relative_to(tmp_path / "one") for x in a] == [
        y.relative_to(tmp_path / "three") for y in b
    ]
    assert all(normalised(x) == normalised(y) for x, y in zip(a, b))


def test_EXP_005_providers() -> None:
    assert provider_of({"use": "scripted/random"}) is None
    assert provider_of({"use": "ollama"}) is None and provider_of({"use": "transformers"}) is None
    assert provider_of({"use": "my.py:Agent"}) is None
    assert provider_of({"use": "openrouter"}) == "openrouter"
    remote = {"use": "chat_api", "config": {"base_url": "https://inference.do-ai.run/v1"}}
    assert provider_of(remote) == "chat_api:inference.do-ai.run"
    assert provider_of({"use": "chat_api", "config": {"base_url": "http://localhost:1/v1"}}) is None
    assert provider_of({**remote, "config": {**remote["config"], "local": True}}) is None


def hosted_server() -> Any:
    """A fake hosted model that counts how many requests are in flight at once."""
    state = {"now": 0, "most": 0}
    lock = threading.Lock()

    def handler(req: Dict[str, Any]) -> Any:
        with lock:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        user = json.loads(req["json"]["messages"][1]["content"])
        content = json.dumps({"action": user["legal_actions"][0]})
        return (
            200,
            {},
            {
                "model": "fake-model",
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
            },
        )

    return FakeServer(handler=handler), state


def hosted_experiment(url: str, extra: str = "") -> str:
    return (
        "agentplay: 1\nexperiment: hosted\nscenarios: [ttt.yaml]\nseeds: 4\n"
        "entrants:\n"
        f"  - {{name: fake, use: openai, config: {{base_url: '{url}/v1', model: m, retries: 0,"
        " price: {input_per_mtok: 10, output_per_mtok: 10}}}\n"
        "  - {name: random, use: scripted/random}\n"
        "seating: all\n" + extra
    )


def test_EXP_005_cap_per_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-cap")
    server, state = hosted_server()
    with server as srv:
        path = write(tmp_path, hosted_experiment(srv.url, "max_parallel_per_provider: 1\n"))
        manifest = run_experiment(path, tmp_path / "runs", workers=4, echo=quiet)
    assert {r["state"] for r in manifest["runs"]} == {"done"}
    assert state["most"] == 1  # 4 workers, but never more than 1 game at the provider


def test_EXP_005_warns_about_transformers_copies(tmp_path: Path) -> None:
    text = (
        "agentplay: 1\nexperiment: hf\nscenarios: [ttt.yaml]\nseeds: 1\n"
        "vary: {agents.x.use: [transformers]}\n"
    )
    lines: List[str] = []
    run_experiment(write(tmp_path, text), tmp_path / "runs", workers=2, echo=lines.append)
    assert any("each worker loads its own copy of a transformers model" in x for x in lines)


def test_EXP_006_budget_stops_new_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-budget")
    server, _ = hosted_server()
    lines: List[str] = []
    with server as srv:
        path = write(tmp_path, hosted_experiment(srv.url, "max_total_cost_usd: 0.01\n"))
        manifest = run_experiment(path, tmp_path / "runs", echo=lines.append)
    states = [r["state"] for r in manifest["runs"]]
    assert states.count("done") >= 1 and states.count("not played") >= 1
    assert sum(r.get("cost_usd") or 0 for r in manifest["runs"]) >= 0.01
    assert any("budget of $0.01 reached" in x for x in lines)


BROKEN = """\
# SPDX-License-Identifier: MIT
from agentplaykit.envs.tic_tac_toe import TicTacToe


class Broken(TicTacToe):
    def observe(self, agent):
        raise RuntimeError("world bug")
"""


def test_EXP_007_failures_continue_unless_asked(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text(BROKEN, encoding="utf-8")
    text = (
        "agentplay: 1\nexperiment: mixed\nscenarios: [ttt.yaml]\nseeds: 2\n"
        "vary: {world.use: [broken.py:Broken, tic-tac-toe]}\n"
    )
    path = write(tmp_path, text)
    manifest = run_experiment(path, tmp_path / "runs", echo=quiet)
    states = [r["state"] for r in manifest["runs"]]
    assert states == ["failed", "failed", "done", "done"]
    failed = manifest["runs"][0]
    assert failed["reason"] == "world_error" and "world bug" in failed["error"]
    stopped = run_experiment(path, tmp_path / "stop", stop_on_error=True, echo=quiet)
    assert [r["state"] for r in stopped["runs"]] == [
        "failed",
        "not played",
        "not played",
        "not played",
    ]


# ---------------- resuming and records (EXP-008..010) ----------------


def test_EXP_008_resume_interrupt_and_fresh(tmp_path: Path) -> None:
    path = write(tmp_path, SMALL)
    out = tmp_path / "runs"
    seen: List[str] = []

    def interrupt_after_three(line: str) -> None:
        seen.append(line)
        if sum(1 for x in seen if ": finished" in x) == 3:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_experiment(path, out, echo=interrupt_after_three)
    manifest = read_manifest(out / "small")  # valid JSON after Ctrl+C
    assert [r["state"] for r in manifest["runs"]].count("done") == 3
    lines: List[str] = []
    resumed = run_experiment(path, out, echo=lines.append)
    assert "3 already done, 21 to play" in lines[0]
    assert all(r["state"] == "done" for r in resumed["runs"])
    cut = out / "small" / resumed["runs"][5]["log"]
    cut.write_text(cut.read_text(encoding="utf-8")[:300], encoding="utf-8")
    lines.clear()
    run_experiment(path, out, echo=lines.append)
    assert "23 already done, 1 to play" in lines[0]
    fresh = run_experiment(path, out, fresh=True, echo=quiet)
    assert (out / "small-2" / "experiment.json").is_file() and len(fresh["runs"]) == 24


def test_EXP_009_manifest_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-test-manifest-0123456789"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    server, _ = hosted_server()
    with server as srv:
        path = write(tmp_path, hosted_experiment(srv.url, "max_total_cost_usd: 100\n"))
        manifest = run_experiment(path, tmp_path / "runs", echo=quiet)
    exp = load_experiment(path)
    assert manifest["file_sha256"] == exp.sha256
    assert [c["scenario_sha256"] for c in manifest["cells"]] == [c.sha256 for c in exp.cells]
    assert set(manifest["versions"]) == {"agentplaykit", "python", "platform"}
    assert manifest["model_revisions"] == ["fake-model"]
    agents = manifest["cells"][0]["agents"]
    assert agents[0]["use"] in ("openai", "scripted/random")
    text = (tmp_path / "runs" / "hosted" / "experiment.json").read_text(encoding="utf-8")
    assert secret not in text
    for run in manifest["runs"]:
        log = tmp_path / "runs" / "hosted" / run["log"]
        assert read_log(log).events[0]["scenario_sha256"] == next(
            c["scenario_sha256"] for c in manifest["cells"] if c["id"] == run["cell"]
        )


def test_EXP_010_changed_cells_never_mix(tmp_path: Path) -> None:
    path = write(tmp_path, SMALL)
    run_experiment(path, tmp_path / "runs", echo=quiet)
    before = {c.id for c in load_experiment(path).cells}
    write(tmp_path, SMALL.replace("[3, 5]", "[3, 7]"))
    after = load_experiment(path)
    changed = [c for c in after.cells if c.id not in before]
    assert len(changed) == 6 and all(c.vary["limits.max_illegal"] == 7 for c in changed)
    p = plan(after, tmp_path / "runs")
    assert p["left"] == 12  # the 6 new cells x 2 seeds; the unchanged cells are done


# ---------------- results (EXP-011..013, RPT-022, CLI-018) ----------------


def test_EXP_011_RPT_022_report_reads_the_manifest(tmp_path: Path) -> None:
    """Covers EXP-011, RPT-022."""
    path = write(tmp_path, SMALL)
    run_experiment(path, tmp_path / "runs", echo=quiet)
    folder = tmp_path / "runs" / "small"
    assert len(collect_logs([folder])) == 24  # from every cell's folder
    report = build_report([folder])
    jsonschema.validate(report, load_schema("report.schema.json"))
    (section,) = report["experiments"]
    assert (section["name"], section["runs"], section["cells"]) == ("small", 24, 12)
    (setting,) = section["settings"]
    assert setting["setting"] == "limits.max_illegal"
    assert [v["value"] for v in setting["values"]] == [3, 5]
    three = setting["values"][0]["worlds"][0]["competitors"]
    assert {c["key"] for c in three} == {"minimax", "random", "random+memory"}
    minimax = next(c for c in three if c["key"] == "minimax")
    assert minimax["runs"] == 8 and minimax["score_rate"]["value"] == 1.0
    assert minimax["rating"] is not None and minimax["cost_mean_usd"] == 0.0
    js = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "agentplaykit"
        / "viewer"
        / "assets"
        / "viewer.js"
    ).read_text(encoding="utf-8")
    assert "renderExperiment" in js


def test_EXP_012_status(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text(BROKEN, encoding="utf-8")
    text = (
        "agentplay: 1\nexperiment: mixed\nscenarios: [ttt.yaml]\nseeds: 2\n"
        "vary: {world.use: [broken.py:Broken, tic-tac-toe]}\n"
    )
    run_experiment(write(tmp_path, text), tmp_path / "runs", echo=quiet)
    s = status(tmp_path / "runs" / "mixed")
    assert (s["runs"], s["done"], s["failed"], s["left"]) == (4, 2, 2, 0)
    (group,) = s["errors"]  # grouped by code (SPEC-023 ERR-015)
    assert (group["code"], group["count"]) == ("world.bug", 2) and "world bug" in group["what"]
    assert group["fix"] and group["first"].endswith(".jsonl")


def test_EXP_013_api_returns_the_manifest(tmp_path: Path) -> None:
    manifest = run_experiment(write(tmp_path, SMALL), tmp_path / "runs", workers=1, echo=quiet)
    assert manifest == read_manifest(tmp_path / "runs" / "small")
    assert manifest["experiment"] == "small" and len(manifest["runs"]) == 24


def test_CLI_018_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(tmp_path, SMALL)
    monkeypatch.chdir(tmp_path)
    assert main(["check", str(path)]) == 0
    assert "ok: experiment small (12 cells, 24 runs)" in capsys.readouterr().out
    assert main(["experiment", "plan", str(path)]) == 0
    assert "12 cells, 24 runs, 24 left" in capsys.readouterr().out
    assert main(["experiment", "run", str(path), "--workers", "2"]) == 0
    assert "done 24, failed 0, not played 0" in capsys.readouterr().out
    assert main(["experiment", "status", "runs/small"]) == 0
    assert "24 done, 0 failed, 0 left of 24 runs" in capsys.readouterr().out
    assert main(["experiment", "status", "runs/nothing"]) == 2
    assert "no experiment manifest" in capsys.readouterr().err
    bad = write(tmp_path, SMALL.replace("seeds: 2", "seeds: 0"))
    assert main(["check", str(bad)]) == 2
    assert main(["experiment", "run", str(bad)]) == 2


def test_EXP_001_the_example_experiment_is_valid() -> None:
    example = Path(__file__).resolve().parents[2] / "examples" / "experiment" / "tic-tac-toe.yaml"
    assert check_experiment(example) == []
    exp = load_experiment(example)
    assert len(exp.cells) == 12 and sum(len(c.seeds) for c in exp.cells) == 120


def test_EXP_009_scenario_on_another_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # On Windows a scenario on another drive than the experiment file has no relative path
    # (`agentplaykit model check` with its output on C: and the package on D:).
    import os

    import agentplaykit.experiments as experiments

    def other_drive(path: str, start: str = os.curdir) -> str:
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(experiments.os.path, "relpath", other_drive)
    path = write(tmp_path, "agentplay: 1\nexperiment: drive\nscenarios: [ttt.yaml]\nseeds: 1\n")
    manifest = run_experiment(path, tmp_path / "runs", echo=quiet)
    exp = load_experiment(path)
    assert [c["scenario"] for c in manifest["cells"]] == [
        Path(c.scenario).resolve().as_posix() for c in exp.cells
    ]
