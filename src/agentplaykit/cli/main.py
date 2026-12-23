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
from typing import Any, Dict, List, Optional

from agentplaykit import __version__
from agentplaykit.core.plain import as_dict

EXIT_OK, EXIT_RUN, EXIT_USAGE, EXIT_ENV = 0, 1, 2, 3
EXIT_HELP = """exit codes:
  0  success: the run ended and its log was written (also for forfeits and limits)
  1  run problem: the world crashed or a provider failed (world_error, aborted)
  2  usage or scenario error
  3  environment problem (see `agentplaykit doctor`)
"""


def _fail(what: str, fix: str = "", code: str = "config.invalid", where: str = "") -> None:
    """Print one error line: `error: <what> (<where>) -> <fix> [<code>]` (CLI-007, ERR-001)."""
    place = f" ({where})" if where else ""
    _err(f"error: {what}{place}" + (f" -> {fix}" if fix else "") + f" [{code}]")


def _explain(explanation: Optional[Dict[str, Any]], reason: str, winners: List[str]) -> None:
    """The lines under a result that say why the run ended and what to try (ERR-008, ERR-009)."""
    if not explanation:
        return
    if reason == "finished" and (winners or not explanation.get("fix")):
        return  # a normal win or draw needs no explanation
    print(
        f"  why: {explanation['what']}"
        + (f" [{explanation['code']}]" if explanation.get("code") else "")
    )
    if explanation.get("fix"):
        print(f"  try: {explanation['fix']}")


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def cmd_play(args: argparse.Namespace) -> int:
    from agentplaykit.scenario import load_scenario, load_scenario_text

    human = getattr(args, "human", None)
    if human and not args.scenario and human.endswith((".yaml", ".yml")):
        args.scenario, human = human, ""  # `play --human s.yaml` (HUM-012)
    if args.scenario:
        scenario = load_scenario(args.scenario)
    else:
        data = pkgutil.get_data("agentplaykit", "scenarios/demo.yaml") or b""
        scenario = load_scenario_text(data.decode("utf-8"), "<built-in demo>")
        if human is None:
            print(f"demo: {scenario.description}")
    # Flags override the scenario; run_start records the effective values (CLI-008).
    if args.seed is not None:
        scenario.seed = args.seed
    if args.out and scenario.tournament is None:
        scenario.log_path = args.out
    if args.max_steps is not None:
        scenario.limits["max_steps"] = args.max_steps
    if args.max_cost is not None:
        scenario.limits["max_cost_usd"] = args.max_cost
    _seat_humans(scenario, human, args)
    _announce_workspace(scenario)
    _announce_browser(scenario)
    if scenario.tournament is not None:
        return _play_tournament(scenario, args)
    many = args.runs is not None and args.runs > 1
    out_dir = Path(args.out or "runs")
    if many:
        logs = [out_dir / f"{scenario.name}-{scenario.seed + i}.jsonl" for i in range(args.runs)]
        summary_path: Optional[Path] = out_dir / f"{scenario.name}-summary.json"
    else:
        logs = [Path(scenario.log_path or f"runs/{scenario.name}-{scenario.seed}.jsonl")]
        summary_path = None
    from agentplaykit.scenario import humans

    desk = None
    if args.live and humans(scenario):  # a person plays in the page (SPEC-027 HUM-008)
        from agentplaykit.agents.human import DESK

        desk = DESK
        desk.reset()
    live = _start_live(logs, summary_path, args, desk) if args.live else None
    try:
        code = _play(scenario, args, many, out_dir)
        if live is not None:
            _finish_live(live, logs, summary_path)
        return code
    finally:
        if desk is not None:
            desk.close()
        if live is not None:
            live.stop()


def _seat_humans(scenario: Any, human: Optional[str], args: argparse.Namespace) -> None:
    """`--human [ID]`: a person takes that seat (SPEC-027 HUM-012); with --live every human
    seat plays in the browser (HUM-008)."""
    from agentplaykit.agents.human import not_here
    from agentplaykit.scenario import Problem, ScenarioError, humans, seat_human

    entrants = list(scenario.tournament.entrants) if scenario.tournament else []
    if scenario.tournament is not None and (
        human is not None or any(e.use == "human" for e in entrants)
    ):  # HUM-014
        err = not_here("a tournament")
        raise ScenarioError([Problem(scenario.source, "tournament", str(err), err.fix, err.code)])
    interface = "browser" if args.live else "terminal"
    if human is not None:
        seat = human or ("o" if not args.scenario else None)  # the demo: you play o
        seat = seat_human(scenario, seat, interface)
        if not args.scenario:
            print(f"demo: tic-tac-toe, you play {seat} against a perfect player (scripted/minimax)")
    for seat in humans(scenario):
        seat_human(scenario, seat, interface)


def _play_tournament(scenario: Any, args: argparse.Namespace) -> int:
    """Every seating of the entrants, then the summary and the report (RPT-004 to RPT-007)."""
    from agentplaykit.evals.tournament import plan_games, run_tournament
    from agentplaykit.scenario import Problem, ScenarioError

    if args.runs is not None:
        raise ScenarioError(
            [
                Problem(
                    scenario.source,
                    "tournament.games",
                    "--runs does not apply to a tournament",
                    'set "games" under tournament (games per seating) instead',
                )
            ]
        )
    out_dir = Path(args.out or "runs")
    logs = [g.log for g in plan_games(scenario, out_dir)]
    summary_path = out_dir / f"{scenario.name}-summary.json"
    live = _start_live(logs, summary_path, args) if args.live else None
    try:
        summary = run_tournament(scenario, out_dir, echo=lambda s: print(s, flush=True))
        if live is not None:
            live.only(summary["tournament"]["played"])  # skipped games never come
            _finish_live(live, [], None)
        report = out_dir / "report.html"
        if not args.live and not args.no_open and report.is_file():
            _open_in_browser(report.resolve().as_uri())
        failed = {"world_error", "aborted"} & set(summary.get("reasons", {}))
        return EXIT_RUN if failed else EXIT_OK
    finally:
        if live is not None:
            live.stop()


def _start_live(
    logs: List[Path], summary: Optional[Path], args: argparse.Namespace, desk: Any = None
) -> Any:
    """Start the live page before the first turn (VWR-019)."""
    from agentplaykit.viewer.live import LiveServer

    # These files are about to be rewritten; remove old copies so the page never shows a
    # previous run. Only .jsonl logs and the summary are ever removed.
    for path in [*logs, *([summary] if summary else [])]:
        if path.suffix in (".jsonl", ".json") and path.is_file():
            path.unlink()
    live = LiveServer(logs, summary=summary, desk=desk)
    url = live.start()
    print(f"live: {url}", flush=True)
    if desk is not None:
        print("live: play your moves in the page", flush=True)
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


def _announce_workspace(scenario: Any) -> None:
    """Say before a workspace run what the person chose to open up (WSP-004, WSP-008, SEC-014)."""
    from agentplaykit.scenario import WORKSPACE_TARGET

    entry = scenario.world.entry
    if entry is None or entry.target != WORKSPACE_TARGET:
        return
    from agentplaykit.envs.workspace import network_word

    c = scenario.world.config
    network = network_word(c.get("network", "off"))
    if network == "on":
        print("workspace: the network is ON - the members can reach the internet", flush=True)
    elif network == "setup":
        print("workspace: the network is on for the setup commands only", flush=True)
    if c.get("root"):
        print("workspace: the members are root inside the workspace", flush=True)
    for port in c.get("ports") or []:
        print(f"workspace: port {port} -> http://127.0.0.1:{port}/", flush=True)
    if c.get("keep"):
        print("workspace: kept after the run (agentplaykit workspace list)", flush=True)


def _announce_browser(scenario: Any) -> None:
    """Say before a browser run which sites it can reach (BRW-005, BRW-007, SEC-014)."""
    from agentplaykit.scenario import BROWSER_TARGET

    entry = scenario.world.entry
    if entry is None or entry.target != BROWSER_TARGET:
        return
    from agentplaykit.envs.workspace import network_word

    c = scenario.world.config
    network = network_word(c.get("network", "off"))
    site = c.get("site") if isinstance(c.get("site"), dict) else {}
    if site.get("files") is not None or site.get("start"):
        port = site.get("port", 8000)
        print(f"browser: local site on http://localhost:{port}/ (network {network})", flush=True)
    if network == "on":
        print("browser: the browser can reach ANY site; real sites change between runs", flush=True)
    elif network == "allow":
        hosts = ", ".join(str(h) for h in c.get("allow") or [])
        print(f"browser: the browser can reach only: {hosts}", flush=True)
    if network in ("allow", "on"):
        if c.get("read_only", True):
            print("browser: read-only - forms cannot be sent to real sites", flush=True)
        else:
            print(
                "browser: read_only is OFF - members can post, buy or sign up on real sites",
                flush=True,
            )


def _print_checks(outcome: Dict[str, Any], log_path: Any) -> None:
    """Each workspace or browser check, findings, and where the kept files are (WSP-016,
    WSP-018, BRW-016, BRW-017)."""
    checks = outcome.get("checks")
    is_browser = isinstance(outcome.get("browser"), dict)
    if not (isinstance(outcome.get("workspace"), dict) or is_browser) or not checks:
        return
    groups = checks.items() if isinstance(checks, dict) else [("", checks)]
    for member, found in groups:
        for c in found if isinstance(found, list) else []:
            state = {True: "passed", False: "FAILED", None: "for the judge"}.get(c.get("passed"))
            whose = f"{member}: " if member else ""
            extra = f" ({c['output']})" if c.get("kind") == "findings" and c.get("output") else ""
            print(f"  check {whose}{c.get('name')}: {state}{extra}")
    findings = [f for f in outcome.get("findings") or [] if isinstance(f, dict)]
    for f in findings[:20]:
        who = f"{f.get('id')} by {f.get('member')} [{f.get('severity')}]"
        print(f"  finding {who}: {f.get('title')}")
    kept = [o for o in outcome.get("outputs") or [] if isinstance(o, dict) and "sha256" in o]
    if kept:
        folder = Path(log_path).with_name(Path(log_path).stem + "-files")
        what = "evidence file(s)" if is_browser else "file(s)"
        print(f"  {len(kept)} {what} kept -> {folder}")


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
    if outcome is not None:
        _print_checks(outcome, result.log_path)
    _explain(result.explanation, result.reason, list((outcome or {}).get("winners") or []))
    for ev in result.evals:
        if "error" in ev and ev.get("passed") is None:
            fix = f" -> {ev['fix']}" if ev.get("fix") else ""
            code = f" [{ev['code']}]" if ev.get("code") else ""
            print(f"  {ev['name']}: error: {ev['error']}{fix}{code}")  # ERR-012
            continue
        details = as_dict(ev.get("details"))
        if ev.get("passed") is None and isinstance(details.get("summary"), str):
            print(f"  {ev['name']}: {details['summary']}")  # behaviour, strategy (RPT-023)
            continue
        state = {True: "passed", False: "failed", None: "no verdict"}[ev.get("passed")]
        score = f" (score {ev['score']})" if isinstance(ev.get("score"), (int, float)) else ""
        print(f"  {ev['name']}: {state}{score}")
    if result.reason in ("world_error", "aborted"):
        rec = result.explanation or {}
        _fail(
            str(rec.get("what") or result.error),
            str(rec.get("fix") or "see the log for details"),
            str(rec.get("code") or "internal.bug"),
            str(result.log_path),
        )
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


def cmd_report(args: argparse.Namespace) -> int:
    """Compare competitors across logs (SPEC-013 RPT-008, CLI-014)."""
    import json

    from agentplaykit.evals.report import format_leaderboard, write_report

    folder = write_report(args.paths, args.out, pages=not args.no_pages)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    print(format_leaderboard(report))
    page = folder / "report.html"
    print(f"report -> {page}")
    if not args.no_open:
        _open_in_browser(page.resolve().as_uri())
    return EXIT_OK


def _test_http(target: str, seeds: int) -> int:
    """`agentplaykit test <url | scenario>` for a world server (SPEC-034 HTW-020)."""
    import yaml

    from agentplaykit.envs import http_world
    from agentplaykit.envs.http_check import check_server

    config: Dict[str, Any] = {}
    if target.startswith(("http://", "https://")):
        url = target
    else:
        path = Path(target)
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        world = (doc or {}).get("world") or {}
        if world.get("use") != "http":
            _fail("this scenario's world is not an http world", "give a world server's url")
            return EXIT_USAGE
        wconf = dict(world.get("config") or {})
        problems = http_world.config_problems(wconf, path.parent)
        for fld, what, fix in problems:
            _fail(what, fix, "config.invalid", f"{path.name}: world.config.{fld}")
        if problems:
            return EXIT_USAGE
        url, _ = http_world.ensure_server(wconf, path.parent.resolve(), say=print)
        config = dict(wconf.get("config") or {})
    print(f"world server at {url}")
    checks = check_server(url, config, seeds)
    for c in checks:
        print(str(c))
    failures = sum(1 for c in checks if not c.ok)
    http_world.stop_all()
    n = len(checks)
    print(f"all {n} checks passed" if not failures else f"{failures} of {n} checks failed")
    return EXIT_OK if not failures else EXIT_RUN


def _is_http_scenario(path: Path) -> bool:
    if path.suffix.lower() not in (".yaml", ".yml") or not path.is_file():
        return False
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return (
        isinstance(doc, dict)
        and "agentplay" in doc
        and (doc.get("world") or {}).get("use") == "http"
    )


def cmd_world_serve(args: argparse.Namespace) -> int:
    """`agentplaykit world serve MODULE:Class` (SPEC-034 HTW-019)."""
    import importlib
    import json as _json
    import time

    from agentplaykit.envs.http_server import serve_class, start_in_thread
    from agentplaykit.registry import BUILTINS

    ref = args.world
    target = BUILTINS["env"].get(ref, (ref, ""))[0]
    try:
        if ".py:" in target or target.endswith(".py"):
            from agentplaykit.registry import REGISTRY

            cls = REGISTRY.load_ref(target, Path.cwd())
        else:
            module, _, name = target.partition(":")
            cls = getattr(importlib.import_module(module), name or "World")
    except Exception as exc:
        _fail(f"cannot load the world {ref}: {exc}", "give MODULE:Class, FILE.py:Class or a name")
        return EXIT_USAGE
    try:
        config = _json.loads(args.config) if args.config else {}
    except ValueError as exc:
        _fail(f"--config is not JSON: {exc}", "e.g. --config '{\"size\": 5}'")
        return EXIT_USAGE
    server = serve_class(cls, config=config, port=args.port, quiet=not args.verbose)
    url = start_in_thread(server)
    print(f"serving {ref} on {url} (protocol 1) until Ctrl+C")
    sys.stdout.flush()
    try:
        while True:
            time.sleep(3600 if args.seconds is None else args.seconds)
            if args.seconds is not None:
                break
    except KeyboardInterrupt:
        pass
    server.shutdown()
    return EXIT_OK


def cmd_test(args: argparse.Namespace) -> int:
    from agentplaykit.scenario import Problem
    from agentplaykit.testkit import check_agent, check_world, load_classes, resolve_world
    from agentplaykit.worlds import files as world_files

    if str(args.plugin).startswith(("http://", "https://")) or _is_http_scenario(Path(args.plugin)):
        return _test_http(str(args.plugin), args.seeds)  # SPEC-034 HTW-020
    path = Path(args.plugin)
    if not path.is_file():
        _fail(
            "file not found",
            "give the path to a .py file with a world or agent, or a world file (.yaml)",
            where=str(path),
        )
        return EXIT_USAGE
    if world_files.is_world_file(path):  # NCW-015
        problems = world_files.check_file(path)
        for field, what, fix in problems:
            _err(str(Problem(path.name, field, what, fix)))
        if problems:
            return EXIT_USAGE
        classes: List[Any] = [(world_files.world_class(path), "world")]
    else:
        classes = load_classes(path)
    if not classes:
        _err(
            f"error: no Environment or Agent classes ({path}) -> "
            "subclass agentplaykit.core.Environment or Agent"
        )
        return EXIT_USAGE
    if args.sloppy:
        return _test_sloppy(path, classes, args.seeds)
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


def _test_sloppy(path: Path, classes: List[Any], seeds: int) -> int:
    """Play each world against sloppy models and report what happened (SCF-010)."""
    from agentplaykit.testkit import run_with_sloppy_models

    worlds = [cls for cls, kind in classes if kind == "world"]
    if not worlds:
        _fail(f"no world classes in {path.name}", "--sloppy checks worlds")
        return EXIT_USAGE
    failed = 0
    for cls in worlds:
        print(f"sloppy models vs {cls.__name__} from {path.name} ({seeds} seeds per mistake)")
        for result in run_with_sloppy_models(cls, seeds=seeds):
            print(str(result))
            failed += result.failed
    if failed:
        print(f"{failed} games ended with a world error or an abort")
    return EXIT_RUN if failed else EXIT_OK


def cmd_new(args: argparse.Namespace) -> int:
    from agentplaykit.scaffold import ScaffoldError, new

    try:
        files = new(
            args.kind,
            args.name,
            Path(args.dir) if args.dir else None,
            world_kind=getattr(args, "world_kind", None),
            http=bool(getattr(args, "http", False)),
        )
    except ScaffoldError as exc:
        _fail(exc.what, exc.fix)
        return EXIT_USAGE
    for f in files:
        print(f"wrote {f}")
    folder = files[0].parent
    print("next:")
    print(f"  cd {folder}")
    if getattr(args, "world_kind", None):  # a world file (NCW-014)
        print(f"  agentplaykit check {files[0].name}")
        print("  agentplaykit play scenario.yaml")
        print(f"  agentplaykit test {files[0].name}")
        return EXIT_OK
    if getattr(args, "http", False):  # HTW-021: a world server
        print("  agentplaykit test scenario.yaml")
        print("  agentplaykit play scenario.yaml")
        return EXIT_OK
    if args.kind in ("workspace", "browser"):  # WSP-022, BRW-023: need Docker or Podman
        print("  agentplaykit check scenario.yaml")
        print("  agentplaykit play scenario.yaml")
        print(f"  agentplaykit view runs/{args.name}-1.jsonl")
        return EXIT_OK
    print("  agentplaykit play scenario.yaml")
    print("  pytest")
    return EXIT_OK


def cmd_experiment(args: argparse.Namespace) -> int:
    """`agentplaykit experiment plan|run|status` (SPEC-019, CLI-018)."""
    from agentplaykit import experiments as ex

    if args.action == "status":
        try:
            print(ex.format_status(ex.status(args.target)))
        except (OSError, ValueError, KeyError):
            _err(
                f"error: no experiment manifest in {args.target} -> "
                "give the experiment's folder, such as runs/<experiment>"
            )
            return EXIT_USAGE
        return EXIT_OK
    try:
        exp = ex.load_experiment(args.target)
    except ex.ExperimentError as exc:
        for problem in exc.problems:
            _err(str(problem))
        return EXIT_USAGE
    if args.action == "plan":
        print(ex.format_plan(ex.plan(exp, args.out)))
        return EXIT_OK
    problems = ex.check_experiment(args.target)
    for problem in problems:
        _err(str(problem))
    if problems:
        return EXIT_USAGE
    try:
        manifest = ex.run_experiment(
            args.target,
            out=args.out,
            workers=max(1, args.workers),
            stop_on_error=args.stop_on_error,
            fresh=args.fresh,
        )
    except KeyboardInterrupt:
        return 130
    failed = any(r["state"] == "failed" for r in manifest["runs"])
    return EXIT_RUN if failed else EXIT_OK


def cmd_bench(args: argparse.Namespace) -> int:
    """`agentplaykit bench lock|run|verify|board` (SPEC-020, CLI-019)."""
    from agentplaykit import bench

    try:
        if args.bench_command == "lock":
            bench.lock_suite(args.suite, workers=max(1, args.workers))
            return EXIT_OK
        if args.bench_command == "run":
            agent = bench.parse_agent(args.agent)
            try:
                sub, path = bench.run_bench(
                    args.suite,
                    agent,
                    name=args.name,
                    out=args.out,
                    workers=max(1, args.workers),
                    budget=args.budget,
                )
            except KeyboardInterrupt:
                return 130
            print(bench.format_submission(sub, path))
            return EXIT_OK
        if args.bench_command == "verify":
            differences = bench.verify(args.submission, args.suite)
            for difference in differences:
                _err(f"error: {difference}")
            if differences:
                n = len(differences)
                _err(
                    f"{args.submission}: does not match its logs "
                    f"({n} difference{'s' if n != 1 else ''})"
                )
                return EXIT_RUN
            print(f"ok: {args.submission} matches its logs")
            return EXIT_OK
        if args.bench_command == "board":
            folder = bench.write_board(args.submissions, args.out)
            board, _ = bench.board_data(args.submissions)
            print(bench.format_board(board))
            print(f"board -> {folder / 'board.html'}")
            return EXIT_OK
    except bench.BenchError as exc:
        for problem in exc.problems:
            _err(str(problem))
        return EXIT_USAGE
    _err("usage: agentplaykit bench lock|run|verify|board ...; see agentplaykit bench --help")
    return EXIT_USAGE


def _model_runtime(choice: str = "auto") -> Any:
    """A running container runtime for `model ps|stop|prune|serve`, or None after an error."""
    from agentplaykit.envs.container import ContainerError, find_runtime

    try:
        runtime = find_runtime(choice)
    except ContainerError as exc:
        _fail(exc.what, exc.fix, "environment.runtime_missing")
        return None
    ok, info = runtime.running()
    if not ok:
        _fail(
            f"{runtime.name} is not running ({info})",
            f"start {runtime.name}, then try again",
            "environment.runtime_missing",
        )
        return None
    return runtime


def cmd_model_serve(args: argparse.Namespace) -> int:
    """`agentplaykit model serve AGENT`: start, print base_url, wait for Ctrl+C (SRV-019)."""
    import time

    from agentplaykit import bench
    from agentplaykit.agents import serving

    try:
        agent = bench.parse_agent(args.agent)
    except bench.BenchError as exc:
        for problem in exc.problems:
            _err(str(problem))
        return EXIT_USAGE
    config = agent.get("config") or {}
    problems = serving.config_problems(str(agent.get("use")), config)
    if "serve" not in config:
        problems = [("serve", "the agent has no serve block", "add serve: {engine: ollama}")]
    if problems:
        for fld, what, fix in problems:
            _fail(what, fix, "config.invalid", f"--agent: config.{fld}")
        return EXIT_USAGE
    spec = serving.parse_serve(config["serve"], config.get("model"))
    server = serving.ensure(spec, who=f"model {config.get('model')}")
    print(f"base_url: {server.base_url}")
    print(f"model: {spec.name}")
    print("serving until Ctrl+C" + (" (keep: true leaves it running)" if spec.keep else ""))
    sys.stdout.flush()
    try:
        while True:
            time.sleep(3600 if args.seconds is None else min(args.seconds, 3600))
            if args.seconds is not None:
                break
    except KeyboardInterrupt:
        pass
    serving.cleanup(say=print)
    return EXIT_OK


def cmd_model_containers(args: argparse.Namespace) -> int:
    """`agentplaykit model ps|stop|prune` (SRV-009..011)."""
    from agentplaykit.agents import serving

    runtime = _model_runtime(args.runtime)
    if runtime is None:
        return EXIT_ENV
    if args.model_command == "ps":
        rows = serving.listing(runtime)
        if not rows:
            print("no model containers")
            return EXIT_OK
        print(f"{'KEY':<13} {'ENGINE':<9} {'MODEL':<32} {'URL':<28} {'KEPT':<5} STATUS")
        for row in rows:
            url = f"http://127.0.0.1:{row['port']}/v1" if row["port"] else "-"
            kept = "yes" if row["kept"] else "no"
            print(
                f"{row['key']:<13} {row['engine']:<9} {row['model']:<32} {url:<28} {kept:<5} "
                f"{row['status']}"
            )
        return EXIT_OK
    if args.model_command == "stop":
        if not args.all and not args.key:
            _err("usage: agentplaykit model stop KEY | --all; `agentplaykit model ps` lists keys")
            return EXIT_USAGE
        stopped = serving.stop(runtime, None if args.all else args.key)
        for key in stopped:
            print(f"stopped {key}")
        if not stopped:
            print("no model container matched" if args.key else "no model containers")
        return EXIT_OK
    removed = serving.prune(runtime)  # prune
    print(f"{len(removed)} model container(s) removed")
    if args.cache:
        size = serving.cache_size(runtime, args.volume)
        if size is None:
            print(f"no model cache volume {args.volume}")
            return EXIT_OK
        shown = serving.human_size(size)
        if not args.yes:
            try:
                answer = input(f"remove the model cache {args.volume} ({shown})? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().lower() not in ("y", "yes"):
                print("kept the model cache")
                return EXIT_OK
        if serving.remove_cache(runtime, args.volume):
            print(f"removed the model cache {args.volume}, freeing {shown}")
        else:
            _fail(
                f"cannot remove the model cache {args.volume}",
                "stop the containers using it (agentplaykit model stop --all), then try again",
                "serving.failed",
            )
            return EXIT_ENV
    return EXIT_OK


def cmd_model(args: argparse.Namespace) -> int:
    """`agentplaykit model check|serve|ps|stop|prune` (SPEC-025 REL-011..014, CLI-020, SPEC-033)."""
    from agentplaykit import bench, modelcheck

    if args.model_command == "serve":
        return cmd_model_serve(args)
    if args.model_command in ("ps", "stop", "prune"):
        return cmd_model_containers(args)
    if args.model_command != "check":
        _err("usage: agentplaykit model check|serve|ps|stop|prune; see agentplaykit model --help")
        return EXIT_USAGE
    try:
        agent = bench.parse_agent(args.agent)
        worlds = [w.strip() for w in str(args.worlds).split(",") if w.strip()]
        code, _ = modelcheck.check_model(
            agent,
            games=args.games,
            worlds=worlds,
            out=args.out,
            workers=max(1, args.workers),
            budget=args.budget,
        )
    except bench.BenchError as exc:
        for problem in exc.problems:
            _err(str(problem))
        return EXIT_USAGE
    except modelcheck.ModelCheckError as exc:
        _err(f"error: {exc}")
        return EXIT_USAGE
    except KeyboardInterrupt:
        return 130
    return EXIT_RUN if code else EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    from agentplaykit.experiments import check_experiment, is_experiment_file, load_experiment
    from agentplaykit.scenario import check_scenario, load_scenario
    from agentplaykit.worlds import files as world_files

    if world_files.is_world_file(args.scenario):  # NCW-004
        return _check_world_file(Path(args.scenario))
    if is_experiment_file(args.scenario):  # EXP-002
        problems = check_experiment(args.scenario)
        for p in problems:
            _err(str(p))
        if problems:
            return EXIT_USAGE
        exp = load_experiment(args.scenario)
        runs = sum(len(c.seeds) for c in exp.cells)
        print(f"ok: experiment {exp.name} ({len(exp.cells)} cells, {runs} runs)")
        return EXIT_OK
    problems = check_scenario(args.scenario)
    for p in problems:
        _err(str(p))
    if problems:
        return EXIT_USAGE
    s = load_scenario(args.scenario)
    if s.tournament is not None:
        entrants = ", ".join(str(e.name) for e in s.tournament.entrants)
        print(f"ok: {s.name} (world {s.world.use}; tournament: {entrants})")
        return EXIT_OK
    print(f"ok: {s.name} (world {s.world.use}; agents {', '.join(str(a.id) for a in s.agents)})")
    return EXIT_OK


def _check_world_file(path: Path) -> int:
    """`agentplaykit check my-world.yaml`: every problem with its field path (NCW-004)."""
    from agentplaykit.scenario import Problem
    from agentplaykit.worlds import files as world_files

    problems = world_files.check_file(path)
    for field, what, fix in problems:
        _err(str(Problem(path.name, field, what, fix)))
    if problems:
        return EXIT_USAGE
    cls = world_files.world_class(path)
    world = cls()
    players = ", ".join(world.agents())
    print(f"ok: {world.name} ({world.kind} world from {path.name}; players {players})")
    return EXIT_OK


def cmd_env_list(args: argparse.Namespace) -> int:
    from agentplaykit.registry import REGISTRY

    if getattr(args, "family", None) == "openspiel":
        return _list_openspiel()

    entries = REGISTRY.list("env", REGISTRY.project_entries(Path.cwd()))
    rows = [("NAME", "SOURCE", "DESCRIPTION")]
    rows += [(e.name, e.level, e.description or e.source) for e in entries]
    w0 = max(len(r[0]) for r in rows) + 2
    w1 = max(len(r[1]) for r in rows) + 2
    for name, source, desc in rows:
        print(f"{name:<{w0}}{source:<{w1}}{desc}".rstrip())
    return EXIT_OK


def _list_openspiel() -> int:
    """Every OpenSpiel game, marking featured ones and ones AgentPlay cannot play (OSP-016)."""
    from agentplaykit.envs import openspiel

    if not openspiel.installed():
        _err(f"error: OpenSpiel is not installed -> {openspiel.EXTRA_FIX} [config.missing_extra]")
        return EXIT_USAGE
    rows = openspiel.catalogue()
    width = max(len(r["name"]) for r in rows) + 2
    print(f"{'GAME':<{width}}NOTES")
    for r in rows:
        note = r["long_name"]
        if r["featured"]:
            note += " (featured: written rules)"
        if not r["playable"]:
            note += f" (cannot be played: {r['why']})"
        elif r["needs_params"]:
            note += f" (needs params: {r['needs_params']})"
        print(f"{r['name']:<{width}}{note}")
    playable = sum(r["playable"] for r in rows)
    print(
        f"\n{playable} of {len(rows)} games can be played, with OpenSpiel "
        f"{openspiel.openspiel_version()}: world: {{use: openspiel/<game>}}"
    )
    return EXIT_OK


def cmd_example(args: argparse.Namespace) -> int:
    """`agentplaykit example [NAME... | --all] [--dir DIR]` (CLI-023)."""
    from agentplaykit import shipped_examples as ex

    items = ex.listing()
    if not items:
        _fail(
            "no examples were found in this installation",
            "pip install --force-reinstall agentplaykit",
        )
        return EXIT_ENV
    names = [n for n, _ in items] if args.all else list(args.names)
    if not names:
        width = max(len(n) for n, _ in items)
        for name, text in items:
            print(f"{name:<{width}}  {text}")
        print("\ncopy one here: agentplaykit example NAME   (or all: agentplaykit example --all)")
        return EXIT_OK
    dest = Path(args.dir)
    written, skipped, unknown = ex.copy(names, dest)
    for name in unknown:
        _fail(f'no example named "{name}"', "run `agentplaykit example` to list them")
    folders = sorted({p.relative_to(dest).parts[0] for p in written + skipped})
    for folder in folders:
        new = [p for p in written if p.relative_to(dest).parts[0] == folder]
        kept = [p for p in skipped if p.relative_to(dest).parts[0] == folder]
        if new:
            print(f"copied {dest / folder}")
        else:
            print(f"{dest / folder} is already here (nothing overwritten)")
        if new and kept:
            for path in kept:
                print(f"  kept {path}: a file with that name is already there")
    if written or skipped:
        first = dest / folders[0]
        scenario = first / "scenario.yaml"
        if len(folders) == 1 and scenario.is_file():
            print(f"next: agentplaykit play {scenario.as_posix()}")
    return EXIT_USAGE if unknown else EXIT_OK


def cmd_path(args: argparse.Namespace) -> int:
    """`agentplaykit path [--add]`: put the `agentplaykit` command on PATH (CLI-022)."""
    from agentplaykit.cli import command_path as cp

    st = cp.status()
    if st.folder is None:
        _fail("the agentplaykit command was not found next to this Python", cp.fix(st))
        return EXIT_ENV
    state = "on PATH" if st.on_path else "not on PATH"
    print(f"the agentplaykit command is in {st.folder} ({state})")
    if st.ok and st.on_path:
        print("ok: you can type `agentplaykit` in any terminal")
        return EXIT_OK
    if st.venv:
        print(f"it belongs to a virtual environment; activate it: {cp.activate_command()}")
        return EXIT_OK if not args.add else EXIT_USAGE
    if not args.add:
        print("to fix it: agentplaykit path --add (or python -m agentplaykit path --add)")
        return EXIT_OK
    try:
        changes = cp.add(st.folder)
    except OSError as exc:
        _fail(f"cannot change PATH: {exc}", f"add {st.folder} to PATH yourself")
        return EXIT_ENV
    for where, changed in changes:
        print(f"{'added to' if changed else 'already in'} {where}")
    print("open a new terminal, then type: agentplaykit --version")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    failed = False

    def line(status: str, text: str, fix: str = "", code: str = "") -> None:
        tail = f" [{code}]" if code else ""  # SPEC-023 ERR-016
        print(f"{status:<5}{text}" + (f" -> {fix}" if fix else "") + tail)

    from agentplaykit.cli import command_path as cp

    st = cp.status()  # CLI-022: is `agentplaykit` a command by itself?
    if st.ok:
        line("ok", f"agentplaykit command: {st.found}")
    elif st.folder is not None:
        line(
            "info", f"the agentplaykit command is in {st.folder}, which is not on PATH", cp.fix(st)
        )
    else:
        line("info", "the agentplaykit command is not installed next to this Python", cp.fix(st))

    v = sys.version_info
    if v >= (3, 8):
        line("ok", f"python {v.major}.{v.minor}.{v.micro}")
    else:  # pragma: no cover
        failed = True
        line(
            "FAIL",
            f"python {v.major}.{v.minor}",
            "install Python 3.8 or newer",
            "environment.python",
        )
    for module, dist in (("jsonschema", "jsonschema"), ("yaml", "PyYAML")):
        try:
            importlib.import_module(module)
            line("ok", f"{dist} {metadata.version(dist)}")
        except Exception:
            failed = True
            line(
                "FAIL",
                f"{dist} missing",
                "pip install --force-reinstall agentplaykit",
                "config.missing_extra",
            )
    try:
        from agentplaykit.core import load_schema

        load_schema("runlog.schema.json")
        load_schema("scenario.schema.json")
        line("ok", "schemas packaged")
    except Exception:
        failed = True
        line("FAIL", "schemas missing", "reinstall agentplaykit", "internal.bug")
    try:  # installed with agentplaykit (ADR-0014); missing only after --no-deps
        line("info", f"Anthropic SDK: installed ({metadata.version('anthropic')})")
    except metadata.PackageNotFoundError:
        line(
            "info",
            "Anthropic SDK: not installed (only the anthropic agent needs it)",
            "pip install anthropic",
            "config.missing_extra",
        )
    for extra in ("mcp",):
        try:
            metadata.version(extra)
            line("info", f"optional extra {extra}: installed")
        except metadata.PackageNotFoundError:
            line(
                "info",
                f"optional extra {extra}: not installed",
                f'pip install "agentplaykit[{extra}]"',
                "config.missing_extra",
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
        line(
            "FAIL",
            f"cannot write in {Path.cwd()}",
            "run from a writable directory, or use --out",
            "environment.not_writable",
        )
    _doctor_sandbox(line)
    _doctor_hf(line)
    return EXIT_ENV if failed else EXIT_OK


def _doctor_hf(line: Any) -> None:
    """Hugging Face extra, PyTorch and devices; never a failure (HFM-014). Loads no model."""
    from agentplaykit.agents.hf_local import EXTRA_FIX, TORCH_FIX

    def version(dist: str) -> Optional[str]:
        try:
            return metadata.version(dist)
        except metadata.PackageNotFoundError:
            return None

    libs = {d: version(d) for d in ("transformers", "huggingface_hub")}
    if all(libs.values()):
        found = ", ".join(f"{d} {v}" for d, v in libs.items())
        line("info", f"optional extra hf: installed ({found})")
    else:
        line(
            "info",
            "optional extra hf: not installed (only the transformers agent needs it)",
            EXTRA_FIX,
            "config.missing_extra",
        )
    torch_version = version("torch")
    if not torch_version:
        line(
            "info",
            "PyTorch: not installed (only the transformers agent needs it)",
            TORCH_FIX,
            "config.missing_extra",
        )
        return
    try:
        torch = importlib.import_module("torch")
        devices = []
        if torch.cuda.is_available():
            devices.append(f"cuda ({torch.cuda.get_device_name(0)})")
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is not None and mps.is_available():
            devices.append("mps (Apple GPU)")
        devices.append("cpu")
        line("info", f"PyTorch {torch_version}: devices {', '.join(devices)}")
    except Exception as exc:  # a broken install must not break doctor
        line(
            "info",
            f"PyTorch {torch_version}: cannot start ({exc})",
            TORCH_FIX,
            "config.missing_extra",
        )


def _doctor_sandbox(line: Any) -> None:
    """Container runtime status; never a failure, since sandbox worlds are optional (SBX-017)."""
    from agentplaykit.envs.container import ContainerError, find_runtime

    try:
        runtime = find_runtime("auto")
    except ContainerError:
        line(
            "info",
            "no Docker or Podman: only sandbox worlds need one",
            "install Docker to use them",
            "environment.runtime_missing",
        )
        return
    ok, info = runtime.running()
    if not ok:
        line(
            "info",
            f"{runtime.name} is installed but not running ({info})",
            f"start {runtime.name}",
            "environment.runtime_missing",
        )
        return
    line("ok", f"{runtime.name} {info} (for sandbox worlds)")
    left = runtime.leftovers()
    if left:
        line("info", f"{len(left)} leftover sandbox container(s)", "agentplaykit sandbox prune")
    from agentplaykit.agents import serving

    rows = serving.listing(runtime)  # SRV-009: model containers left from earlier runs
    kept = [r for r in rows if r["kept"]]
    stray = [r for r in rows if not r["kept"]]
    if kept:
        line("info", f"{len(kept)} kept model container(s) running", "agentplaykit model ps")
    if stray:
        line(
            "info",
            f"{len(stray)} leftover model container(s)",
            "agentplaykit model prune",
        )


def cmd_sandbox_prune(args: argparse.Namespace) -> int:
    """Remove every container AgentPlay labelled, and nothing else (SBX-018, CLI-015)."""
    from agentplaykit.envs.container import ContainerError, find_runtime

    try:
        runtime = find_runtime(args.runtime)
        ok, info = runtime.running()
        if not ok:
            _err(f"error: {runtime.name} is not running ({info}) -> start it, then try again")
            return EXIT_ENV
        removed = runtime.prune()
    except ContainerError as exc:
        _err(f"error: {exc.what} -> {exc.fix}")
        return EXIT_ENV
    for cid in removed:
        print(f"removed {cid[:12]}")
    print(f"{len(removed)} sandbox container(s) removed")
    return EXIT_OK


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
    play.add_argument(
        "--human",
        nargs="?",
        const="",
        metavar="ID",
        help="play agent ID yourself (default: the first agent), in the terminal or with --live "
        "in the browser",
    )
    play.add_argument(
        "--no-open",
        action="store_true",
        help="with --live: print the address only; for a tournament: do not open the report",
    )

    view = sub.add_parser("view", help="replay a run log or summary in your browser")
    view.add_argument("path", help="a run log (.jsonl) or a summary (-summary.json)")
    view.add_argument("--out", help="where to write the page (default: next to the input, .html)")
    view.add_argument("--no-open", action="store_true", help="write the page without opening it")
    view.add_argument(
        "--live", action="store_true", help="follow a log that is still being written"
    )
    view.set_defaults(func=cmd_view)

    report = sub.add_parser("report", help="compare agents across run logs (ratings, costs)")
    report.add_argument(
        "paths", nargs="+", help="run logs (.jsonl), -summary.json files, or folders of logs"
    )
    report.add_argument("--out", help="folder for report.json and report.html (default: the logs')")
    report.add_argument(
        "--no-open", action="store_true", help="write the report without opening it"
    )
    report.add_argument(
        "--no-pages", action="store_true", help="do not write a replay page for each run"
    )
    report.set_defaults(func=cmd_report)

    check = sub.add_parser("check", help="validate a scenario without running or importing code")
    check.add_argument("scenario", help="scenario YAML file")
    check.set_defaults(func=cmd_check)

    env = sub.add_parser("env", help="worlds")
    env_sub = env.add_subparsers(dest="env_command")
    env_list = env_sub.add_parser("list", help="list available worlds")
    env_list.add_argument(
        "family", nargs="?", choices=["openspiel"], help="openspiel: list every OpenSpiel game"
    )
    env_list.set_defaults(func=cmd_env_list)

    test = sub.add_parser("test", help="check a world or agent file against the specs")
    test.add_argument(
        "plugin",
        help=".py file defining Environment or Agent subclasses, a world file (.yaml), a world "
        "server's URL, or a scenario with an http world",
    )
    test.add_argument("--world", default="blank", help="world for agent checks (name or .py file)")
    test.add_argument("--seeds", type=int, default=5, help="seeds to try (default 5)")
    test.add_argument(
        "--sloppy", action="store_true", help="play worlds against models that make mistakes"
    )
    test.set_defaults(func=cmd_test)

    world = sub.add_parser("world", help="world servers (SPEC-034)")
    world_sub = world.add_subparsers(dest="world_command")
    w_serve = world_sub.add_parser("serve", help="serve a Python world over the HTTP protocol")
    w_serve.add_argument("world", help="a world name (tic-tac-toe), MODULE:Class or FILE.py:Class")
    w_serve.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (default 8765)")
    w_serve.add_argument("--config", help="the world's config as JSON")
    w_serve.add_argument("--verbose", action="store_true", help="print each request")
    w_serve.add_argument("--seconds", type=float, help=argparse.SUPPRESS)  # tests
    w_serve.set_defaults(func=cmd_world_serve)

    experiment = sub.add_parser(
        "experiment", help="run many scenarios, agents, settings and seeds from one file"
    )
    experiment.add_argument("action", choices=["plan", "run", "status"])
    experiment.add_argument(
        "target", help="the experiment file (plan, run) or its folder under --out (status)"
    )
    experiment.add_argument("--out", default="runs", help="where experiments go (default runs)")
    experiment.add_argument(
        "--workers", type=int, default=1, help="games played at once, in separate processes"
    )
    experiment.add_argument(
        "--stop-on-error", action="store_true", help="stop starting runs after a failed run"
    )
    experiment.add_argument(
        "--fresh", action="store_true", help="start over in a new folder instead of resuming"
    )
    experiment.set_defaults(func=cmd_experiment)

    bench = sub.add_parser("bench", help="score agents on benchmark suites, and build leaderboards")
    bench_sub = bench.add_subparsers(dest="bench_command")
    b_lock = bench_sub.add_parser("lock", help="hash a suite and measure its anchors")
    b_lock.add_argument("suite", help="a built-in suite's name, a suite folder or its suite.yaml")
    b_lock.add_argument("--workers", type=int, default=1, help="games played at once")
    b_run = bench_sub.add_parser("run", help="score one agent on a suite")
    b_run.add_argument("suite", help="a built-in suite's name, a suite folder or its suite.yaml")
    b_run.add_argument(
        "--agent",
        required=True,
        help="the agent: a reference (bot.py:Bot), a mapping ({use: ollama, config: "
        "{model: qwen2.5:3b}}) or a YAML file holding one",
    )
    b_run.add_argument("--name", help="the agent's name on the board (default: its model)")
    b_run.add_argument("--out", default="runs", help="where results go (default runs)")
    b_run.add_argument("--workers", type=int, default=1, help="games played at once")
    b_run.add_argument("--budget", type=float, help="stop starting runs after this many USD")
    b_verify = bench_sub.add_parser("verify", help="recompute a submission's scores from its logs")
    b_verify.add_argument("submission", help="submission.json or its folder")
    b_verify.add_argument(
        "--suite",
        default=None,
        help="the suite's folder, to check site hashes when it is not built in (WEB-011)",
    )
    b_board = bench_sub.add_parser("board", help="build a leaderboard page from submissions")
    b_board.add_argument("submissions", nargs="+", help="submission.json files or their folders")
    b_board.add_argument("--out", default="board", help="folder to write (default board)")
    bench.set_defaults(func=cmd_bench)

    model = sub.add_parser(
        "model", help="check how reliably a model plays, and serve models in containers"
    )
    model_sub = model.add_subparsers(dest="model_command")
    m_check = model_sub.add_parser(
        "check", help="play short games in three settings and recommend one (SPEC-025)"
    )
    m_check.add_argument(
        "--agent",
        required=True,
        help="the agent: a reference (bot.py:Bot), a mapping ({use: ollama, config: "
        "{model: qwen2.5:3b}}) or a YAML file holding one",
    )
    m_check.add_argument(
        "--games", type=int, default=2, help="games per world per setting (default 2)"
    )
    m_check.add_argument(
        "--worlds",
        default="tic-tac-toe,rps,chess",
        help="worlds to play, separated by commas (default tic-tac-toe,rps,chess)",
    )
    m_check.add_argument(
        "--out", default="runs/model-check", help="where logs go (default runs/model-check)"
    )
    m_check.add_argument("--workers", type=int, default=1, help="games played at once")
    m_check.add_argument("--budget", type=float, help="stop starting games after this many USD")
    m_serve = model_sub.add_parser(
        "serve", help="start an agent's model container and print its base_url (SPEC-033)"
    )
    m_serve.add_argument(
        "agent",
        help="an agent with serve: a mapping ({use: ollama, config: {model: llama3.2, "
        "serve: {engine: ollama}}}) or a YAML file holding one",
    )
    m_serve.add_argument("--seconds", type=float, help=argparse.SUPPRESS)  # tests
    for name, text in (
        ("ps", "list running model containers"),
        ("stop", "stop model containers by key, or all"),
        ("prune", "remove leftover model containers (and, with --cache, the model cache)"),
    ):
        m = model_sub.add_parser(name, help=text)
        m.add_argument(
            "--runtime", default="auto", choices=["auto", "docker", "podman"], help="which runtime"
        )
        if name == "stop":
            m.add_argument("key", nargs="?", help="the serving key (or its start) from model ps")
            m.add_argument("--all", action="store_true", help="stop every model container")
        if name == "prune":
            m.add_argument("--cache", action="store_true", help="also remove the model cache")
            m.add_argument("--volume", default="agentplaykit-models", help=argparse.SUPPRESS)
            m.add_argument("--yes", action="store_true", help="do not ask before removing")
    model.set_defaults(func=cmd_model)

    new = sub.add_parser(
        "new", help="create a working world, agent, wrapper, workspace or browser task"
    )
    new.add_argument(
        "kind",
        choices=["world", "agent", "wrapper", "workspace", "browser"],
        help="what to create",
    )
    new.add_argument("name", help="a lowercase name, such as auction")
    new.add_argument("--dir", help="folder to create (default: the name)")
    new.add_argument(
        "--http",
        action="store_true",
        help="a world server in Python (standard library only) and its scenario (SPEC-034)",
    )
    new.add_argument(
        "--kind",
        dest="world_kind",
        choices=["matrix", "quiz", "conversation"],
        help="a world file with no code: a game of choices, a quiz or a conversation",
    )
    new.set_defaults(func=cmd_new)

    sandbox = sub.add_parser("sandbox", help="sandbox containers")
    sandbox_sub = sandbox.add_subparsers(dest="sandbox_command")
    prune = sandbox_sub.add_parser("prune", help="remove leftover sandbox containers")
    prune.add_argument(
        "--runtime", default="auto", choices=["auto", "docker", "podman"], help="which runtime"
    )
    prune.set_defaults(func=cmd_sandbox_prune)

    from agentplaykit.cli import workspace as workspace_cli  # WSP-009

    workspace_cli.add_parser(sub)

    example = sub.add_parser(
        "example", help="list the examples, or copy one into this folder to run it"
    )
    example.add_argument("names", nargs="*", metavar="NAME", help="examples to copy")
    example.add_argument("--all", action="store_true", help="copy every example")
    example.add_argument(
        "--dir", default="examples", help="folder to copy into (default: examples)"
    )
    example.set_defaults(func=cmd_example)

    path = sub.add_parser(
        "path", help="make `agentplaykit` work as a command by itself (put it on PATH)"
    )
    path.add_argument(
        "--add", action="store_true", help="add the command's folder to your PATH for new terminals"
    )
    path.set_defaults(func=cmd_path)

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
    from agentplaykit.agents.serving import ServingError
    from agentplaykit.envs.http_world import WorldServerError
    from agentplaykit.evals.report import ReportError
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
    except (ViewerError, ReportError) as exc:
        if args.debug:
            traceback.print_exc()
        _err(str(exc))
        return EXIT_USAGE
    except RegistryError as exc:
        if args.debug:
            traceback.print_exc()
        _fail(str(exc), "run `agentplaykit env list` or check agentplaykit.yaml")
        return EXIT_USAGE
    except KeyboardInterrupt:
        _err("stopped with Ctrl+C [run.interrupted]")
        return 130
    except WorldServerError as exc:  # SPEC-034: a world server could not start
        if args.debug:
            traceback.print_exc()
        _fail(exc.what, exc.fix, exc.code)
        return EXIT_ENV
    except ServingError as exc:  # SPEC-033: a model container could not start
        if args.debug:
            traceback.print_exc()
        _fail(str(exc), exc.fix, exc.code)
        return EXIT_ENV
    except BrokenPipeError:  # CLI-012: `| head` closed the output; main() ends quietly
        raise
    except Exception as exc:  # ERR-013: an unexpected problem is a bug in AgentPlay
        if args.debug:
            traceback.print_exc()
        from agentplaykit.core.errors import CATALOG
        from agentplaykit.core.runner import last_log

        log = last_log()
        where = f"agentplaykit {__version__}" + (f", log {log}" if log else "")
        _fail(
            f"an unexpected problem in AgentPlay: {exc}",
            CATALOG["internal.bug"].fix,
            "internal.bug",
            where,
        )
        return EXIT_RUN


if __name__ == "__main__":
    raise SystemExit(main())
