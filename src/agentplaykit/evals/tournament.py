# SPDX-License-Identifier: MIT
"""Tournaments: every entrant against every other, on every side, with the same seeds
(SPEC-013 RPT-003 to RPT-006)."""

from __future__ import annotations

import dataclasses
import itertools
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Union

from agentplaykit.evals.report import format_leaderboard, write_report
from agentplaykit.evals.summary import summarize, summary_row
from agentplaykit.registry import Registry
from agentplaykit.scenario import Component, Scenario, Tournament, run_scenario

PathLike = Union[str, Path]


class Game(NamedTuple):
    entrants: Dict[str, str]  # role -> entrant name
    seed: int
    log: Path
    scenario: Scenario


def safe_name(name: str) -> str:
    """An entrant name made safe for file names (RPT-006)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "entrant"


def _tournament(scenario: Scenario) -> Tournament:
    if scenario.tournament is None:
        raise ValueError(f"{scenario.source} is not a tournament (it has no 'tournament:')")
    if any(e.use == "human" for e in scenario.tournament.entrants):  # SPEC-027 HUM-014
        from agentplaykit.agents.human import human_problem
        from agentplaykit.scenario import ScenarioError

        raise ScenarioError([human_problem(scenario.source, "tournament", "a tournament")])
    return scenario.tournament


def plan_games(scenario: Scenario, out_dir: PathLike = "runs") -> List[Game]:
    """Every seating of distinct entrants in the roles, in entrant order, then game number;
    game i of every seating uses seed base + i (RPT-004)."""
    t = _tournament(scenario)
    out = Path(out_dir)
    games = []
    for seating in itertools.permutations(t.entrants, len(t.roles)):
        names = [str(e.name) for e in seating]
        for i in range(t.games):
            seed = scenario.seed + i
            log = out / f"{scenario.name}-{'-vs-'.join(safe_name(n) for n in names)}-{seed}.jsonl"
            agents = [
                Component(
                    e.location,
                    e.use,
                    dict(e.config),
                    id=role,
                    entry=e.entry,
                    name=e.name,
                    wrap=list(e.wrap),
                )
                for role, e in zip(t.roles, seating)
            ]
            one = dataclasses.replace(
                scenario,
                seed=seed,
                agents=agents,
                tournament=None,
                log_path=str(log),
                limits=dict(scenario.limits),
            )
            games.append(Game(dict(zip(t.roles, names)), seed, log, one))
    return games


def run_tournament(
    scenario: Scenario,
    out_dir: PathLike = "runs",
    *,
    registry: Optional[Registry] = None,
    echo: Callable[[str], Any] = print,
    pages: bool = True,
) -> Dict[str, Any]:
    """Play every game, write the summary and the report, and return the summary."""
    t = _tournament(scenario)
    out = Path(out_dir)
    games = plan_games(scenario, out)
    seatings = len(games) // t.games
    cap = scenario.limits.get("max_cost_usd", "default")
    cap_text = f"${cap:.2f}" if isinstance(cap, (int, float)) else str(cap)
    budget = t.max_total_cost_usd
    echo(
        f"{scenario.name}: {len(t.entrants)} entrants, {seatings} seatings x {t.games} games "
        f"= {len(games)} games; cost cap per game {cap_text}"
        + (f", ${budget:.2f} in total" if budget is not None else "")
    )
    rows: List[Dict[str, Any]] = []
    spent = 0.0
    for n, game in enumerate(games, start=1):
        if budget is not None and spent >= budget:  # RPT-005
            skipped = len(games) - len(rows)
            echo(f"budget ${budget:.2f} reached (spent ${spent:.4f}): skipped {skipped} games")
            break
        result = run_scenario(game.scenario, registry=registry)
        spent += result.total_cost_usd
        row = summary_row(result, game.seed)
        row["entrants"] = dict(game.entrants)
        rows.append(row)
        vs = " vs ".join(f"{name} ({role})" for role, name in game.entrants.items())
        echo(f"[{n}/{len(games)}] {vs}, seed {game.seed}: {result.reason} -> {result.log_path}")
    summary: Dict[str, Any] = (
        summarize(scenario, rows) if rows else {"scenario": scenario.name, "rows": []}
    )
    summary["tournament"] = {
        "roles": list(t.roles),
        "entrants": [str(e.name) for e in t.entrants],
        "games": t.games,
        "seatings": seatings,
        "played": len(rows),
        "skipped": len(games) - len(rows),
    }
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{scenario.name}-summary.json").open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(summary, indent=2) + "\n")
    if rows:
        folder = write_report([Path(r["log"]) for r in rows], out, pages=pages)
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        echo(format_leaderboard(report))
        echo(f"report -> {folder / 'report.html'}")
    return summary


__all__ = ["Game", "plan_games", "run_tournament", "safe_name"]
