# SPDX-License-Identifier: MIT
"""The `agentplaykit` command (SPEC-007).

Exit codes: 0 success (the run ended and its log was written), 1 run problem
(world_error or aborted), 2 usage or scenario error, 3 environment problem.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import pkgutil
import sys
import tempfile
import traceback
from importlib import metadata
from pathlib import Path
from typing import Any, List, Optional

from agentplaykit import __version__

EXIT_OK, EXIT_RUN, EXIT_USAGE, EXIT_ENV = 0, 1, 2, 3
EXIT_HELP = """exit codes:
  0  success: the run ended and its log was written (also for forfeits and limits)
  1  run problem: the world crashed or a provider failed (world_error, aborted)
  2  usage or scenario error
  3  environment problem (see `agentplaykit doctor`)
"""


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def cmd_play(args: argparse.Namespace) -> int:
    from agentplaykit.scenario import load_scenario, load_scenario_text

    if args.scenario:
        scenario = load_scenario(args.scenario)
    else:
        data = pkgutil.get_data("agentplaykit", "scenarios/demo.yaml") or b""
        scenario = load_scenario_text(data.decode("utf-8"), "<built-in demo>")
        print(f"demo: {scenario.description}")
    # Flags override the scenario; run_start records the effective values (CLI-008).
    if args.seed is not None:
        scenario.seed = args.seed
    if args.out:
        scenario.log_path = args.out
    if args.max_steps is not None:
        scenario.limits["max_steps"] = args.max_steps
    if args.max_cost is not None:
        scenario.limits["max_cost_usd"] = args.max_cost
    many = args.runs is not None and args.runs > 1
    out_dir = Path(args.out or "runs")
    if many:
        logs = [out_dir / f"{scenario.name}-{scenario.seed + i}.jsonl" for i in range(args.runs)]
        summary_path: Optional[Path] = out_dir / f"{scenario.name}-summary.json"
    else:
        logs = [Path(scenario.log_path or f"runs/{scenario.name}-{scenario.seed}.jsonl")]
        summary_path = None
    live = _start_live(logs, summary_path, args) if args.live else None
    try:
        code = _play(scenario, args, many, out_dir)
        if live is not None:
            _finish_live(live, logs, summary_path)
        return code
    finally:
        if live is not None:
            live.stop()


def _start_live(logs: List[Path], summary: Optional[Path], args: argparse.Namespace) -> Any:
    """Start the live page before the first turn (VWR-019)."""
    from agentplaykit.viewer.live import LiveServer

    # These files are about to be rewritten; remove old copies so the page never shows a
    # previous run. Only .jsonl logs and the summary are ever removed.
    for path in [*logs, *([summary] if summary else [])]:
        if path.suffix in (".jsonl", ".json") and path.is_file():
            path.unlink()
    live = LiveServer(logs, summary=summary)
    url = live.start()
    print(f"live: {url}", flush=True)
    if not args.no_open:
        _open_in_browser(url)
    return live


def _finish_live(live: Any, logs: List[Path], summary: Optional[Path]) -> None:
    """Wait for the page to get the end of the run, then write the static page(s) (VWR-022)."""
    from agentplaykit.viewer import write_run_page, write_summary_pages

    print("live: run finished; waiting for the page to catch up (Ctrl+C to stop)", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        live.wait_until_done()
    if summary is not None and summary.is_file():
        print(f"page -> {write_summary_pages(summary)}")
    elif logs and logs[0].is_file():
        print(f"page -> {write_run_page(logs[0])}")


def _open_in_browser(target: str) -> None:
    import webbrowser

    with contextlib.suppress(Exception):  # a missing browser must not fail the command
        webbrowser.open(target)


def _play(scenario: Any, args: argparse.Namespace, many: bool, out_dir: Path) -> int:
    from agentplaykit.scenario import run_scenario

    if many:
        from agentplaykit.evals.summary import format_summary, run_many

        summary = run_many(scenario, args.runs, out_dir=out_dir)
        print(format_summary(summary, str(out_dir / f"{scenario.name}-summary.json")))
        failed = {"world_error", "aborted"} & set(summary["reasons"])
        return EXIT_RUN if failed else EXIT_OK

    result = run_scenario(scenario)

    outcome = result.outcome
    if outcome is None:
        verdict = "no result"
    elif not outcome.get("winners"):
        verdict = "draw"
    else:
        winners = outcome["winners"]
        verdict = f"{', '.join(winners)} {'wins' if len(winners) == 1 else 'win'}"
    print(
        f"{result.reason}: {verdict} in {result.steps} steps, "
        f"cost ${result.total_cost_usd:.4f} -> {result.log_path}"
    )
    for ev in result.evals:
        if "error" in ev and ev.get("passed") is None:
            print(f"  {ev['name']}: error: {ev['error']}")
            continue
        state = {True: "passed", False: "failed", None: "no verdict"}[ev.get("passed")]
        score = f" (score {ev['score']})" if isinstance(ev.get("score"), (int, float)) else ""
        print(f"  {ev['name']}: {state}{score}")
    if result.reason in ("world_error", "aborted"):
        _err(f"error: {result.error} ({result.log_path}) -> see the log for details")
        return EXIT_RUN
    return EXIT_OK


def cmd_view(args: argparse.Namespace) -> int:
    """Write and open a replay page, or follow a running log live (SPEC-012, CLI-013)."""
    from agentplaykit.viewer import ViewerError, is_summary, write_run_page, write_summary_pages

    path = Path(args.path)
    if args.live:
        if is_summary(path):
            raise ViewerError(
                path,
                "live mode follows a run log, not a summary",
                "give the .jsonl log of a running game",
            )
        from agentplaykit.viewer.live import LiveServer

        live = LiveServer([path])
        url = live.start()
        print(f"live: {url} (Ctrl+C to stop)", flush=True)
        if not args.no_open:
            _open_in_browser(url)
        try:
            live.wait_until_done()
        except KeyboardInterrupt:
            pass
        finally:
            live.stop()
        return EXIT_OK
    page = (
        write_summary_pages(path, args.out) if is_summary(path) else write_run_page(path, args.out)
    )
    print(f"page -> {page}")
    if not args.no_open:
        _open_in_browser(page.resolve().as_uri())
    return EXIT_OK


def cmd_test(args: argparse.Namespace) -> int:
    from agentplaykit.testkit import check_agent, check_world, load_classes, resolve_world

    path = Path(args.plugin)
    if not path.is_file():
        _err(f"error: file not found ({path}) -> give the path to a .py file with a world or agent")
        return EXIT_USAGE
    classes = load_classes(path)
    if not classes:
        _err(
            f"error: no Environment or Agent classes ({path}) -> "
            "subclass agentplaykit.core.Environment or Agent"
        )
        return EXIT_USAGE
    total = failures = 0
    for cls, kind in classes:
        print(f"{cls.__name__} ({kind}) from {path.name}")
        if kind == "world":
            checks = check_world(cls, args.seeds)
        else:
            checks = check_agent(cls, resolve_world(args.world), args.seeds)
        for c in checks:
            print(str(c))
        total += len(checks)
        failures += sum(1 for c in checks if not c.ok)
    print(f"all {total} checks passed" if not failures else f"{failures} of {total} checks failed")
    return EXIT_OK if not failures else EXIT_RUN


def cmd_check(args: argparse.Namespace) -> int:
    from agentplaykit.scenario import check_scenario, load_scenario

    problems = check_scenario(args.scenario)
    for p in problems:
        _err(str(p))
    if problems:
        return EXIT_USAGE
    s = load_scenario(args.scenario)
    print(f"ok: {s.name} (world {s.world.use}; agents {', '.join(str(a.id) for a in s.agents)})")
    return EXIT_OK


def cmd_env_list(args: argparse.Namespace) -> int:
    from agentplaykit.registry import REGISTRY

    entries = REGISTRY.list("env", REGISTRY.project_entries(Path.cwd()))
    rows = [("NAME", "SOURCE", "DESCRIPTION")]
    rows += [(e.name, e.level, e.description or e.source) for e in entries]
    w0 = max(len(r[0]) for r in rows) + 2
    w1 = max(len(r[1]) for r in rows) + 2
    for name, source, desc in rows:
        print(f"{name:<{w0}}{source:<{w1}}{desc}".rstrip())
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    failed = False

    def line(status: str, text: str, fix: str = "") -> None:
        print(f"{status:<5}{text}" + (f" -> {fix}" if fix else ""))

    v = sys.version_info
    if v >= (3, 8):
        line("ok", f"python {v.major}.{v.minor}.{v.micro}")
    else:  # pragma: no cover
        failed = True
        line("FAIL", f"python {v.major}.{v.minor}", "install Python 3.8 or newer")
    for module, dist in (("jsonschema", "jsonschema"), ("yaml", "PyYAML")):
        try:
            importlib.import_module(module)
            line("ok", f"{dist} {metadata.version(dist)}")
        except Exception:
            failed = True
            line("FAIL", f"{dist} missing", "pip install --force-reinstall agentplaykit")
    try:
        from agentplaykit.core import load_schema

        load_schema("runlog.schema.json")
        load_schema("scenario.schema.json")
        line("ok", "schemas packaged")
    except Exception:
        failed = True
        line("FAIL", "schemas missing", "reinstall agentplaykit")
    for extra in ("anthropic", "mcp"):
        try:
            metadata.version(extra)
            line("info", f"optional extra {extra}: installed")
        except metadata.PackageNotFoundError:
            line(
                "info",
                f"optional extra {extra}: not installed",
                f'pip install "agentplaykit[{extra}]"',
            )
    keys = sorted(k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN")) and os.environ[k])
    line(
        "info", f"API key variables set: {', '.join(keys) if keys else 'none'} (values never shown)"
    )
    try:
        with tempfile.TemporaryFile(dir=Path.cwd()):
            pass
        line("ok", f"can write logs in {Path.cwd()}")
    except OSError:
        failed = True
        line("FAIL", f"cannot write in {Path.cwd()}", "run from a writable directory, or use --out")
    return EXIT_ENV if failed else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentplaykit",
        description="Put AI agents into worlds, let them act and talk, and log what happens.",
        epilog=EXIT_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", "-V", action="store_true", help="print the version")
    parser.add_argument("--debug", action="store_true", help="show tracebacks on errors")
    sub = parser.add_subparsers(dest="command")

    play = sub.add_parser(
        "play",
        help="run a scenario (no argument: a built-in demo)",
        epilog=EXIT_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    play.add_argument("scenario", nargs="?", help="scenario YAML file")
    play.add_argument("--seed", type=int, help="override the scenario seed")
    play.add_argument("--out", help="log file path (default runs/<name>-<seed>.jsonl)")
    play.add_argument("--max-steps", type=int, help="override limits.max_steps")
    play.add_argument("--max-cost", type=float, help="override limits.max_cost_usd (USD)")
    play.add_argument(
        "--runs",
        type=int,
        help="run N episodes (seeds base..base+N-1) and print a summary; --out is then a directory",
    )
    play.set_defaults(func=cmd_play)

    play.add_argument("--live", action="store_true", help="watch the run live in your browser")
    play.add_argument("--no-open", action="store_true", help="with --live: print the address only")

    view = sub.add_parser("view", help="replay a run log or summary in your browser")
    view.add_argument("path", help="a run log (.jsonl) or a summary (-summary.json)")
    view.add_argument("--out", help="where to write the page (default: next to the input, .html)")
    view.add_argument("--no-open", action="store_true", help="write the page without opening it")
    view.add_argument(
        "--live", action="store_true", help="follow a log that is still being written"
    )
    view.set_defaults(func=cmd_view)

    check = sub.add_parser("check", help="validate a scenario without running or importing code")
    check.add_argument("scenario", help="scenario YAML file")
    check.set_defaults(func=cmd_check)

    env = sub.add_parser("env", help="worlds")
    env_sub = env.add_subparsers(dest="env_command")
    env_list = env_sub.add_parser("list", help="list available worlds")
    env_list.set_defaults(func=cmd_env_list)

    test = sub.add_parser("test", help="check a world or agent file against the specs")
    test.add_argument("plugin", help=".py file defining Environment or Agent subclasses")
    test.add_argument("--world", default="blank", help="world for agent checks (name or .py file)")
    test.add_argument("--seeds", type=int, default=5, help="seeds to try (default 5)")
    test.set_defaults(func=cmd_test)

    doctor = sub.add_parser("doctor", help="check this installation")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def _silence_stdout() -> None:
    """After a closed pipe, point stdout at devnull so Python's final flush stays quiet."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point. A closed output pipe (`| head`) ends quietly with code 1 (CLI-012)."""
    try:
        return _main(argv)
    except BrokenPipeError:
        _silence_stdout()
        return EXIT_RUN


def _main(argv: Optional[List[str]] = None) -> int:
    from agentplaykit.registry import RegistryError
    from agentplaykit.scenario import ScenarioError
    from agentplaykit.viewer import ViewerError

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(f"agentplaykit {__version__}")
        return EXIT_OK
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return EXIT_OK if args.command is None else EXIT_USAGE
    try:
        code: int = func(args)
        return code
    except ScenarioError as exc:
        if args.debug:
            traceback.print_exc()
        for problem in exc.problems:
            _err(str(problem))
        return EXIT_USAGE
    except ViewerError as exc:
        if args.debug:
            traceback.print_exc()
        _err(str(exc))
        return EXIT_USAGE
    except RegistryError as exc:
        if args.debug:
            traceback.print_exc()
        _err(f"error: {exc} -> run `agentplaykit env list` or check agentplaykit.yaml")
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
