# SPDX-License-Identifier: MIT
"""SPEC-007 CLI conformance (CLI-001..008, 010). Error messages are pinned here."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import List, Tuple

import pytest

from agentplaykit import __version__
from agentplaykit.cli.main import main
from agentplaykit.core import read_log

OK = textwrap.dedent(
    """\
    agentplay: 1
    name: tic-tac-toe-cli
    seed: 3
    world: {use: tic-tac-toe}
    agents:
      - {id: x, use: scripted/minimax}
      - {id: o, use: scripted/random}
    """
)


def cli(capsys: pytest.CaptureFixture[str], *args: str) -> Tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def scenario(text: str = OK, name: str = "s.yaml") -> str:
    Path(name).write_text(text, encoding="utf-8")
    return name


def test_CLI_001_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli(capsys, "--version")[:2] == (0, f"agentplaykit {__version__}\n")
    r = subprocess.run(
        [sys.executable, "-m", "agentplaykit", "--version"], capture_output=True, text=True
    )
    assert r.returncode == 0 and __version__ in r.stdout


def test_CLI_002_play_scenario(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(capsys, "play", scenario())
    assert code == 0 and "finished: x wins" in out
    log = Path("runs/tic-tac-toe-cli-3.jsonl")
    assert read_log(log).complete and str(log) in out


def test_CLI_002_play_demo_without_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(capsys, "play")
    assert code == 0 and "finished" in out and Path("runs/tic-tac-toe-demo-7.jsonl").exists()


def test_CLI_003_check_reports_all_problems(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli(capsys, "check", scenario()) == (
        0,
        "ok: tic-tac-toe-cli (world tic-tac-toe; agents x, o)\n",
        "",
    )
    bad = scenario(OK.replace("use: tic-tac-toe", "use: tic-tac-tow") + "colr: 1\n", "bad.yaml")
    code, out, err = cli(capsys, "check", bad)
    assert code == 2 and out == "" and err.count("error:") == 2


def test_CLI_004_env_list(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(capsys, "env", "list")
    lines = out.splitlines()
    assert code == 0 and lines[0].split() == ["NAME", "SOURCE", "DESCRIPTION"]
    assert any(line.split()[:2] == ["tic-tac-toe", "builtin"] for line in lines)
    assert any(line.split()[:2] == ["blank", "builtin"] for line in lines)


def test_CLI_005_doctor_never_prints_key_values(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXAMPLE_API_KEY", "super-secret-value")
    code, out, _ = cli(capsys, "doctor")
    assert code == 0 and "EXAMPLE_API_KEY" in out and "super-secret-value" not in out
    assert all(line.split()[0] in {"ok", "info", "FAIL"} for line in out.splitlines() if line)


@pytest.mark.parametrize(
    "world_use, expected",
    [("tic-tac-toe", 0), ("crash.py", 1)],
)
def test_CLI_006_exit_codes(
    capsys: pytest.CaptureFixture[str], world_use: str, expected: int
) -> None:
    Path("crash.py").write_text(
        "from agentplaykit.envs.tic_tac_toe import TicTacToe\n"
        "class Crash(TicTacToe):\n    def apply(self, agent, action):\n        raise RuntimeError('boom')\n"
    )
    assert (
        cli(capsys, "play", scenario(OK.replace("use: tic-tac-toe", f"use: {world_use}")))[0]
        == expected
    )


def test_CLI_006_forfeit_is_a_completed_run(capsys: pytest.CaptureFixture[str]) -> None:
    Path("bad_agent.py").write_text(
        "from agentplaykit.core import Agent\n"
        "class Bad(Agent):\n    def act(self, request):\n        return {'action': 99}\n"
    )
    code, out, _ = cli(capsys, "play", scenario(OK.replace("scripted/minimax", "bad_agent.py")))
    assert code == 0 and out.startswith("forfeit: o wins")


PINNED: List[Tuple[List[str], str]] = [
    (
        ["play", "nope.yaml"],
        "error: scenario file not found (nope.yaml) -> check the path, or run "
        "`agentplaykit play` with no arguments for a demo [config.invalid]",
    ),
    (
        ["check", "@typo"],
        'error: unknown world "tic-tac-tow": not a file, or a local, installed or built-in name '
        '(s.yaml:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list` [config.invalid]',
    ),
    (
        ["check", "@limts"],
        'error: unknown field "limts" (s.yaml:limts) -> did you mean "limits"? [config.invalid]',
    ),
    (
        ["check", "@yaml"],
        "error: invalid YAML: mapping values are not allowed here (s.yaml:line 2) "
        "-> fix the syntax near that line [config.invalid]",
    ),
    (
        ["play", "@players"],
        "error: the world needs agents x, o but the scenario lists x (s.yaml:agents) "
        "-> list one agent per player [config.invalid]",
    ),
]


@pytest.mark.parametrize("args, message", PINNED, ids=[p[1][7:40] for p in PINNED])
def test_CLI_007_error_messages(
    capsys: pytest.CaptureFixture[str], args: List[str], message: str
) -> None:
    """Covers CLI-007, RUN-014 (user mistakes give one line, no traceback)."""
    variants = {
        "@typo": OK.replace("use: tic-tac-toe", "use: tic-tac-tow"),
        "@limts": OK + "limts: {max_steps: 1}\n",
        "@yaml": "agentplay: 1\nname: a: b\n",
        "@players": OK.replace("  - {id: o, use: scripted/random}\n", ""),
    }
    if args[1] in variants:
        args = [args[0], scenario(variants[args[1]])]
    code, out, err = cli(capsys, *args)
    assert code == 2 and err == message + "\n"
    assert "Traceback" not in err


def test_CLI_007_debug_shows_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = cli(
        capsys, "--debug", "play", scenario(OK.replace("  - {id: o, use: scripted/random}\n", ""))
    )
    assert code == 2 and "Traceback" in err


def test_CLI_008_flags_override_and_are_logged(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = cli(
        capsys,
        "play",
        scenario(),
        "--seed",
        "11",
        "--max-steps",
        "2",
        "--max-cost",
        "0.5",
        "--out",
        "x/run.jsonl",
    )
    start = read_log("x/run.jsonl").events[0]
    assert code == 0 and out.startswith("step_limit")
    assert start["seed"] == 11 and start["limits"]["max_steps"] == 2
    assert start["limits"]["max_cost_usd"] == 0.5


def test_CLI_010_plain_output(capsys: pytest.CaptureFixture[str]) -> None:
    _, out, err = cli(capsys, "play", scenario())
    assert "\x1b[" not in out + err


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "guess"


def test_REG_009_example_world_and_agent_are_small_and_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Covers REG-009, ADP-006 (an agent written as a plain Python class)."""
    assert len((EXAMPLES / "guess_world.py").read_text().splitlines()) < 50
    assert len((EXAMPLES / "bisect_agent.py").read_text().splitlines()) < 30
    code, out, _ = cli(capsys, "play", str(EXAMPLES / "scenario.yaml"), "--out", "g.jsonl")
    assert code == 0 and out.startswith("finished: player wins"), out
    assert os.path.exists("g.jsonl")


def test_CLI_011_play_runs_prints_summary(capsys: pytest.CaptureFixture[str]) -> None:
    text = OK + "evaluators:\n  - {use: outcome, config: {agent: x}}\n"
    code, out, _ = cli(capsys, "play", scenario(text), "--runs", "5", "--out", "many")
    assert code == 0
    assert out.splitlines()[0] == "tic-tac-toe-cli: 5 runs, seeds 3 to 7"
    assert "outcome" in out and "pass rate" in out
    assert (
        Path("many/tic-tac-toe-cli-summary.json").exists()
        and Path("many/tic-tac-toe-cli-3.jsonl").exists()
    )


def test_CLI_002_play_prints_evaluations(capsys: pytest.CaptureFixture[str]) -> None:
    text = OK + "evaluators:\n  - {use: outcome, config: {agent: x}}\n"
    code, out, _ = cli(capsys, "play", scenario(text))
    assert code == 0 and "  outcome: passed (score 1.0)" in out.splitlines()


def test_CLI_012_closed_output_pipe_exits_quietly(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import builtins

    real_print = builtins.print
    calls = {"n": 0}

    def closing_print(*args: object, **kwargs: object) -> None:
        if kwargs.get("file") is None:  # stdout only, like `| head -1`
            calls["n"] += 1
            if calls["n"] > 1:
                raise BrokenPipeError(32, "Broken pipe")
        real_print(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(builtins, "print", closing_print)
    code = main(["doctor"])
    _, err = capsys.readouterr()
    assert code == 1 and "Traceback" not in err and "BrokenPipeError" not in err


# ---------------- CLI-022: `agentplaykit` as a command by itself ----------------


def _user_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, venv: bool = False) -> Path:
    """A fake install whose command folder is not on PATH (pip install --user, or a venv)."""
    from agentplaykit.cli import command_path as cp

    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / cp.command_name()).write_text("", encoding="utf-8")
    monkeypatch.setattr(cp, "candidate_dirs", lambda: [folder])
    monkeypatch.setattr(cp.shutil, "which", lambda name: None)
    monkeypatch.setattr(cp, "in_venv", lambda: venv)
    real = cp.sysconfig.get_path
    monkeypatch.setattr(
        cp.sysconfig, "get_path", lambda name, *a: str(folder) if name == "scripts" else real(name)
    )
    monkeypatch.setenv("PATH", str(tmp_path / "elsewhere"))
    return folder


def test_CLI_022_doctor_and_path_name_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _user_install(tmp_path, monkeypatch)
    main(["doctor"])
    out = capsys.readouterr().out
    assert f"the agentplaykit command is in {folder}, which is not on PATH" in out
    assert "agentplaykit path --add" in out
    assert main(["path"]) == 0
    out = capsys.readouterr().out
    assert f"{folder} (not on PATH)" in out and "agentplaykit path --add" in out


@pytest.mark.skipif(sys.platform == "win32", reason="Windows writes the user's registry PATH")
def test_CLI_022_add_writes_the_shell_startup_file_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplaykit.cli import command_path as cp

    folder = _user_install(tmp_path, monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(cp.Path, "home", staticmethod(lambda: home))
    for shell, name in (("/bin/zsh", ".zshrc"), ("/usr/bin/fish", "agentplaykit.fish")):
        monkeypatch.setenv("SHELL", shell)
        assert main(["path", "--add"]) == 0
        assert main(["path", "--add"]) == 0  # nothing twice
        out = capsys.readouterr().out
        assert "added to" in out and "already in" in out and "open a new terminal" in out
        rc = next(home.rglob(name))
        assert rc.read_text(encoding="utf-8").count(str(folder)) == 1
    assert 'export PATH="' + str(folder) + ':$PATH"' in (home / ".zshrc").read_text(
        encoding="utf-8"
    )


def test_CLI_022_inactive_venv_is_activated_not_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agentplaykit.cli import command_path as cp

    _user_install(tmp_path, monkeypatch, venv=True)
    monkeypatch.setattr(cp, "add", lambda *a, **k: pytest.fail("must not change PATH"))
    assert main(["path", "--add"]) == 2
    out = capsys.readouterr().out
    assert "virtual environment" in out and "activate" in out


def test_CLI_022_tip_only_for_python_m_on_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentplaykit.cli import command_path as cp

    _user_install(tmp_path, monkeypatch)
    tip = cp.tip("/x/agentplaykit/__main__.py", True, {})
    assert tip is not None and "python -m agentplaykit path --add" in tip
    assert cp.tip("/x/agentplaykit/__main__.py", False, {}) is None  # piped: no tip
    assert cp.tip("/usr/bin/agentplaykit", True, {}) is None  # the command itself works
    assert cp.tip("/x/agentplaykit/__main__.py", True, {cp.TIP_ENV: "1"}) is None
    monkeypatch.setattr(cp.shutil, "which", lambda name: "/usr/bin/agentplaykit")
    assert cp.tip("/x/agentplaykit/__main__.py", True, {}) is None


# ---------------- CLI-023: the examples ship in the package ----------------

ROOT = Path(__file__).resolve().parents[2]


def test_CLI_023_example_lists_the_shipped_examples(capsys: pytest.CaptureFixture[str]) -> None:
    from agentplaykit import shipped_examples as ex

    names = dict(ex.listing())
    on_disk = {p.name for p in (ROOT / "examples").iterdir() if p.name != "__pycache__"}
    assert set(names) == on_disk  # every example, nothing else
    assert all(names[n] for n in names), [n for n in names if not names[n]]  # each described
    assert main(["example"]) == 0
    out = capsys.readouterr().out
    assert "treasure" in out and "A random walker hunts for treasure" in out


def test_CLI_023_example_copies_runs_and_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["example", "treasure"]) == 0
    assert "next: agentplaykit play examples/treasure/scenario.yaml" in capsys.readouterr().out
    assert not list(tmp_path.rglob("__pycache__"))  # caches are never copied
    assert main(["play", "examples/treasure/scenario.yaml", "--out", "runs/t.jsonl"]) == 0
    capsys.readouterr()
    mine = tmp_path / "examples" / "treasure" / "treasure_world.py"
    mine.write_text("# my edits\n", encoding="utf-8")
    assert main(["example", "treasure"]) == 0
    assert "already here (nothing overwritten)" in capsys.readouterr().out
    assert mine.read_text(encoding="utf-8") == "# my edits\n"


def test_CLI_023_example_brings_the_examples_it_refers_to(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["example", "experiment", "--dir", str(tmp_path / "ex")]) == 0
    assert (
        tmp_path / "ex" / "tic-tac-toe-chat" / "scenario.yaml"
    ).is_file()  # ../tic-tac-toe-chat/
    assert main(["example", "--all", "--dir", str(tmp_path / "all")]) == 0
    from agentplaykit import shipped_examples as ex

    assert {p.name for p in (tmp_path / "all").iterdir()} == {n for n, _ in ex.listing()}
    assert main(["example", "nope", "--dir", str(tmp_path / "x")]) == 2
    assert 'no example named "nope"' in capsys.readouterr().err


def test_CLI_023_missing_example_path_names_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["play", "examples/arena/scenario.yaml"]) == 2
    assert "agentplaykit example arena" in capsys.readouterr().err
    assert main(["check", "examples/not-an-example/scenario.yaml"]) == 2
    assert "agentplaykit example" not in capsys.readouterr().err


def test_CLI_023_the_wheel_includes_the_examples() -> None:
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert (
        '[tool.hatch.build.targets.wheel.force-include]\n"examples" = "agentplaykit/examples"'
        in project
    )
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci[ci.index("\n  pip-install:") :]
    assert "agentplaykit example treasure" in job and "examples/treasure/scenario.yaml" in job
