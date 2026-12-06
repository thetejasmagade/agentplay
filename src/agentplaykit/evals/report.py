# SPDX-License-Identifier: MIT
"""Reports across many runs: who did better, by how much and at what cost (SPEC-013).

Built only from run logs and their `.eval.json` files. Ratings are a Bradley-Terry fit over all
rated games of a world at once, on the Elo scale (ADR-0008), so the same logs always give the
same numbers, whatever order they are read in.
"""

from __future__ import annotations

import json
import math
import os
import random
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

from agentplaykit.core import eval_path, log_lines
from agentplaykit.core.errors import group_errors, run_problem
from agentplaykit.evals.sections import (
    behaviour_section,
    browser_section,
    strategy_section,
    workspace_section,
)

PathLike = Union[str, Path]
Interval = Dict[str, float]
Game = Tuple[str, str, float]  # (a, b, a's score: 1 win, 0.5 draw, 0 loss)

Z95 = 1.959963984540054
REFERENCE = 1500.0
PROVISIONAL_BELOW = 10
BOOTSTRAP_SAMPLES = 200
BOOTSTRAP_SEED = 20261201
FIX_INPUTS = "give run logs (.jsonl), -summary.json files or folders that hold them"


class ReportError(ValueError):
    """A user-facing problem, printed as `error: <what> (<file>) -> <fix>` (CLI-007)."""

    def __init__(self, file: PathLike, what: str, fix: str = FIX_INPUTS) -> None:
        super().__init__(f"error: {what} ({file}) -> {fix} [config.invalid]")


# ---------------- statistics ----------------


def wilson(score: float, n: int, z: float = Z95) -> Optional[Tuple[float, float]]:
    """95% Wilson interval for a rate of `score` out of `n` (draws may count as halves)."""
    if n <= 0:
        return None
    p = score / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(max(0.0, p * (1 - p) / n + z * z / (4 * n * n))) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _interval(value: float, bounds: Optional[Tuple[float, float]], digits: int) -> Interval:
    low, high = bounds if bounds else (value, value)
    return {
        "value": round(value, digits),
        "low": round(min(low, value), digits),
        "high": round(max(high, value), digits),
    }


def _rate(score: float, n: int) -> Optional[Interval]:
    return _interval(score / n, wilson(score, n), 4) if n else None


def _canonical(games: Iterable[Game]) -> List[Game]:
    """Games with the smaller key first, sorted, so sums never depend on input order."""
    out = [(a, b, float(s)) if a <= b else (b, a, 1.0 - float(s)) for a, b, s in games]
    return sorted(out)


def fit_ratings(games: Iterable[Game]) -> Dict[str, float]:
    """Bradley-Terry ratings on the Elo scale, with one virtual draw against a 1500 reference
    per competitor (ADR-0008). Fitted with the MM algorithm; independent of game order."""
    ordered = _canonical(games)
    keys = sorted({k for a, b, _ in ordered for k in (a, b)})
    if not keys:
        return {}
    won = {k: 0.5 for k in keys}  # the virtual draw
    opponents: Dict[str, List[str]] = {k: [] for k in keys}
    for a, b, s in ordered:
        won[a] += s
        won[b] += 1.0 - s
        opponents[a].append(b)
        opponents[b].append(a)
    strength = {k: 1.0 for k in keys}
    for _ in range(10_000):
        new = {}
        for k in keys:
            denom = 1.0 / (strength[k] + 1.0) + sum(
                1.0 / (strength[k] + strength[o]) for o in opponents[k]
            )
            new[k] = won[k] / denom
        change = max(abs(math.log(new[k] / strength[k])) for k in keys)
        strength = new
        if change < 1e-12:
            break
    return {k: REFERENCE + 400.0 * math.log10(strength[k]) for k in keys}


def _rating_intervals(games: List[Game]) -> Dict[str, Tuple[float, float]]:
    """95% bootstrap intervals: refit on games drawn with replacement, with a fixed seed."""
    ordered = _canonical(games)
    keys = sorted({k for a, b, _ in ordered for k in (a, b)})
    rng = random.Random(BOOTSTRAP_SEED)
    samples: Dict[str, List[float]] = {k: [] for k in keys}
    n = len(ordered)
    for _ in range(BOOTSTRAP_SAMPLES):
        drawn = [ordered[int(rng.random() * n)] for _ in range(n)]
        fitted = fit_ratings(drawn)
        for k in keys:
            samples[k].append(fitted.get(k, REFERENCE))
    out = {}
    for k, values in samples.items():
        values.sort()
        lo = values[int(round(0.025 * (len(values) - 1)))]
        hi = values[int(round(0.975 * (len(values) - 1)))]
        out[k] = (lo, hi)
    return out


# ---------------- reading logs ----------------


def competitor_key(agent: Dict[str, Any]) -> str:
    """`name`, else `use` (or `kind` for older logs) plus `:model` when known, plus `+wrapper`
    for each wrapper (RPT-002, SPEC-016 WRP-011), plus `+constrained` for an agent with
    `constrain: true` (SPEC-025 REL-004)."""
    name = agent.get("name")
    if isinstance(name, str) and name:
        return name
    base = agent.get("use") or agent.get("kind") or str(agent.get("id", "?"))
    model = agent.get("model")
    key = f"{base}:{model}" if isinstance(model, str) and model else str(base)
    wraps = [w.get("name") for w in agent.get("wrap") or [] if isinstance(w, dict)]
    key += "".join(f"+{w}" for w in wraps if isinstance(w, str) and w)
    capabilities = agent.get("capabilities")
    if isinstance(capabilities, dict) and capabilities.get("constrained") is True:
        key += "+constrained"
    return key


def _read(path: Path) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"cannot read it: {exc}"
    events: List[Dict[str, Any]] = []
    for number, line in enumerate(log_lines(text), start=1):
        try:
            event = json.loads(line)
        except ValueError:
            return None, f"line {number} is not JSON"
        if not isinstance(event, dict) or "type" not in event:
            return None, f"line {number} is not a log event"
        events.append(event)
    if not events or events[0].get("type") != "run_start":
        return None, "it does not start with a run_start event"
    if not isinstance(events[0].get("agents"), list) or not isinstance(
        events[0].get("world"), dict
    ):
        return None, "its run_start has no world or agents"
    return events, ""


def _evals(log: Path) -> List[Dict[str, Any]]:
    path = eval_path(log)
    if not path.is_file():
        return []
    try:
        results = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    except (ValueError, AttributeError, OSError):
        return []
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


def _summary_logs(path: Path) -> List[Path]:
    try:
        summary = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise ReportError(path, "not a run log or summary: it is not valid JSON") from None
    if not isinstance(summary, dict) or not isinstance(summary.get("rows"), list):
        raise ReportError(path, "not a run log or summary: it has no runs")
    out = []
    for row in summary["rows"]:
        logged = row.get("log") if isinstance(row, dict) else None
        if not isinstance(logged, str) or not logged:
            continue
        for candidate in (Path(logged), path.parent / Path(logged).name):
            if candidate.is_file():
                out.append(candidate)
                break
    return out


MANIFEST = "experiment.json"  # SPEC-019


def _manifest(folder: Path) -> Dict[str, Any]:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ReportError(folder / MANIFEST, "not a readable experiment manifest") from None
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        raise ReportError(folder / MANIFEST, "not an experiment manifest: it has no runs")
    return data


def _experiment_logs(folder: Path) -> List[Path]:
    """The logs an experiment's manifest lists as played, in every cell's folder (RPT-022)."""
    out = []
    for run in _manifest(folder)["runs"]:
        log = run.get("log") if isinstance(run, dict) else None
        played = run.get("state") in ("done", "failed")
        if played and isinstance(log, str) and (folder / log).is_file():
            out.append(folder / log)
    return out


def collect_logs(paths: Sequence[PathLike]) -> List[Path]:
    """Logs named directly, listed in summaries, directly inside folders (RPT-008), or listed
    by an experiment manifest in the folder (RPT-022)."""
    found: Dict[str, Path] = {}
    for raw in paths:
        p = Path(raw)
        if p.is_dir() and (p / MANIFEST).is_file():
            candidates = _experiment_logs(p)  # RPT-022
        elif p.is_dir():
            candidates = sorted(p.glob("*.jsonl"))
        elif p.is_file() and p.suffix == ".json":
            candidates = _summary_logs(p)
        elif p.is_file():
            candidates = [p]
        else:
            raise ReportError(p, "file not found", "check the path")
        for c in candidates:
            found.setdefault(os.path.normcase(str(c.resolve())), c.resolve())
    return [found[k] for k in sorted(found)]


def _rel(path: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # another drive on Windows
        return path.name


def default_out(logs: Sequence[Path]) -> Path:
    try:
        return Path(os.path.commonpath([str(p.parent) for p in logs]))
    except ValueError:
        return logs[0].parent


# ---------------- one run ----------------


class _Run:
    def __init__(self, rel: str, events: List[Dict[str, Any]], evals: List[Dict[str, Any]]):
        start = events[0]
        end = events[-1] if events[-1].get("type") == "run_end" else None
        self.log = rel
        self.events = events
        self.evals = evals
        self.seed = start.get("seed") if isinstance(start.get("seed"), int) else None
        world = start["world"]
        self.world = (str(world.get("name", "?")), world.get("version"))
        sha = start.get("scenario_sha256")
        self.sha = sha if isinstance(sha, str) and sha else None
        self.roles: Dict[str, str] = {}
        self.info: Dict[str, Dict[str, Any]] = {}
        for a in start["agents"]:
            if isinstance(a, dict) and "id" in a:
                self.roles[str(a["id"])] = competitor_key(a)
                self.info[str(a["id"])] = a
        self.reason = str(end.get("reason")) if end else "incomplete"
        outcome = end.get("outcome") if end else None
        winners = outcome.get("winners") if isinstance(outcome, dict) else None
        self.winners: Optional[List[str]] = (
            [str(w) for w in winners] if isinstance(winners, list) else None
        )
        self.steps = end.get("steps") if end and isinstance(end.get("steps"), int) else None
        self.page: Optional[str] = None
        self.path: Optional[Path] = None

    def pairwise(self) -> List[Tuple[str, str, Game]]:
        """(role a, role b, game) for every pair of different competitors (RPT-013)."""
        if self.winners is None:
            return []
        won = set(self.winners)
        roles = list(self.roles)
        out = []
        for i, ra in enumerate(roles):
            for rb in roles[i + 1 :]:
                a, b = self.roles[ra], self.roles[rb]
                if a == b:
                    continue
                score = 0.5 if (ra in won) == (rb in won) else (1.0 if ra in won else 0.0)
                out.append((ra, rb, (a, b, score)))
        return out

    def competitors(self) -> List[str]:
        return sorted(set(self.roles.values()))

    def cost(self, key: str) -> Optional[float]:
        """What this competitor's agents spent, or None when any cost is unknown."""
        ids = {r for r, k in self.roles.items() if k == key}
        total = 0.0
        for e in self.events:
            if e.get("type") == "usage" and e.get("agent") in ids:
                cost = e.get("cost_usd", 0)
                if cost is None:
                    return None
                if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                    total += cost
        return total

    def count(self, key: str, *types: str, ok: Optional[bool] = None) -> int:
        ids = {r for r, k in self.roles.items() if k == key}
        n = 0
        for e in self.events:
            if (
                e.get("type") in types
                and e.get("agent") in ids
                and (ok is None or e.get("ok") is ok)
            ):
                n += 1
        return n

    def failed_by(self, key: str) -> bool:
        """Its agent_error, or a provider_error of its that aborted the run (RPT-011)."""
        if self.count(key, "agent_error"):
            return True
        if self.reason != "aborted":
            return False
        errors = [e for e in self.events if e.get("type") == "provider_error"]
        return bool(errors) and self.roles.get(str(errors[-1].get("agent"))) == key


# ---------------- one world ----------------


def _mean(values: Sequence[float]) -> Optional[float]:
    return round(sum(values) / len(values), 6) if values else None


def _world_report(world: Tuple[str, Any], runs: List[_Run]) -> Dict[str, Any]:
    keys = sorted({k for r in runs for k in r.competitors()})
    games: List[Game] = []
    per_game: List[Tuple[_Run, str, str, Game]] = []
    rated_runs = 0
    for r in runs:
        pairs = r.pairwise()
        rated_runs += bool(pairs)
        for ra, rb, g in pairs:
            games.append(g)
            per_game.append((r, ra, rb, g))
    solo = not games and all(len(r.competitors()) <= 1 for r in runs)

    # results per competitor
    wdl: Dict[str, List[int]] = {k: [0, 0, 0] for k in keys}
    score: Dict[str, float] = defaultdict(float)
    for a, b, s in games:
        for key, got in ((a, s), (b, 1.0 - s)):
            wdl[key][0 if got == 1.0 else (1 if got == 0.5 else 2)] += 1
            score[key] += got
    ratings = fit_ratings(games) if games else {}
    bounds = _rating_intervals(games) if games else {}

    # evaluator and tag results, judge cost
    eval_names: List[str] = []
    tag_names: List[str] = []
    judge_cost = 0.0
    for r in runs:
        for res in r.evals:
            if res.get("name") not in eval_names:
                eval_names.append(str(res.get("name")))
            found = res.get("tags")
            if isinstance(found, dict):
                for names in found.values():
                    for t in names if isinstance(names, list) else []:
                        if isinstance(t, str) and t not in tag_names:
                            tag_names.append(t)
            usage = res.get("usage")
            cost = usage.get("cost_usd") if isinstance(usage, dict) else None
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                judge_cost += cost

    competitors: List[Dict[str, Any]] = []
    for key in keys:
        mine = [r for r in runs if key in r.competitors()]
        costs = [r.cost(key) for r in mine]
        known = [c for c in costs if c is not None]
        played = sum(wdl[key])
        first = next(r.info[role] for r in mine for role, k in r.roles.items() if k == key)
        evals: Dict[str, Any] = {}
        for name in sorted(eval_names):
            results = [res for r in mine for res in r.evals if res.get("name") == name]
            judged = [res for res in results if isinstance(res.get("passed"), bool)]
            passed = sum(1 for res in judged if res["passed"])
            scores = [
                float(res["score"])
                for res in results
                if isinstance(res.get("score"), (int, float)) and not isinstance(res["score"], bool)
            ]
            evals[name] = {
                "judged": len(judged),
                "passed": passed,
                "pass_rate": _rate(passed, len(judged)),
                "score_mean": _mean(scores),
            }
        tags: Dict[str, Any] = {}
        tagged = [
            (r, res["tags"])
            for r in mine
            for res in r.evals
            if isinstance(res.get("tags"), dict)
            and any(r.roles.get(role) == key for role in res["tags"])
        ]
        for tag in sorted(tag_names):
            logs = sorted(
                {
                    r.log
                    for r, t in tagged
                    for role, names in t.items()
                    if r.roles.get(role) == key and isinstance(names, list) and tag in names
                }
            )
            tags[tag] = {"count": len(logs), "judged": len(tagged), "logs": logs}
        if not tagged:
            tags = {}
        rating = _interval(ratings[key], bounds.get(key), 1) if key in ratings and played else None
        steps = [float(r.steps) for r in mine if r.steps is not None]
        competitors.append(
            {
                "rank": 0,
                "key": key,
                "use": first.get("use") if isinstance(first.get("use"), str) else None,
                "kind": first.get("kind") if isinstance(first.get("kind"), str) else None,
                "model": first.get("model") if isinstance(first.get("model"), str) else None,
                "runs": len(mine),
                "rated_games": played,
                "wins": wdl[key][0],
                "draws": wdl[key][1],
                "losses": wdl[key][2],
                "score_rate": _rate(score[key], played),
                "rating": rating,
                "provisional": played < PROVISIONAL_BELOW and not solo,
                "steps_mean": _mean(steps),
                "cost_usd": {
                    "mean": _mean(known),
                    "total": round(sum(known), 10),
                    "unknown_runs": len(costs) - len(known),
                },
                "illegal_per_run": round(
                    sum(
                        r.count(key, "step_result", ok=False) + r.count(key, "agent_error")
                        for r in mine
                    )
                    / len(mine),
                    6,
                ),
                "forfeits": sum(r.count(key, "forfeit") for r in mine),
                "errors": sum(1 for r in mine if r.failed_by(key)),
                "evals": evals,
                "tags": tags,
            }
        )
    competitors.sort(key=lambda c: _rank_key(c, solo))
    for i, c in enumerate(competitors, start=1):
        c["rank"] = i

    # head to head (RPT-012) and roles
    pair_games: Dict[Tuple[str, str], List[Tuple[Dict[str, str], float]]] = defaultdict(list)
    role_score: Dict[str, List[float]] = defaultdict(list)
    rank = {c["key"]: c["rank"] for c in competitors}
    for _run, ra, rb, (a, b, s) in per_game:  # roles keep the world's order (x before o)
        role_score[ra].append(s)
        role_score[rb].append(1.0 - s)
        if rank[a] <= rank[b]:  # the better-ranked competitor first
            pair_games[(a, b)].append(({ra: a, rb: b}, s))
        else:
            pair_games[(b, a)].append(({ra: a, rb: b}, 1.0 - s))
    head_to_head = []
    for (a, b), items in sorted(
        pair_games.items(), key=lambda kv: (rank[kv[0][0]], rank[kv[0][1]])
    ):
        seatings: Dict[str, List[float]] = defaultdict(list)
        layouts: Dict[str, Dict[str, str]] = {}
        for seating, s in items:
            label = json.dumps(seating, sort_keys=True)
            seatings[label].append(s)
            layouts.setdefault(label, seating)
        outcomes = [s for _, s in items]
        head_to_head.append(
            {
                "a": a,
                "b": b,
                "games": len(outcomes),
                "wins": sum(1 for s in outcomes if s == 1.0),
                "draws": sum(1 for s in outcomes if s == 0.5),
                "losses": sum(1 for s in outcomes if s == 0.0),
                "score_rate": round(sum(outcomes) / len(outcomes), 4),
                "by_seating": [
                    {
                        "roles": layouts[label],
                        "games": len(seatings[label]),
                        "score_rate": round(sum(seatings[label]) / len(seatings[label]), 4),
                    }
                    for label in sorted(seatings, key=lambda lb: _seating_order(layouts[lb], a))
                ],
            }
        )
    roles = {
        role: {"games": len(v), "score_rate": round(sum(v) / len(v), 4) if v else None}
        for role, v in role_score.items()
    }

    notes = _notes(runs, competitors, solo)
    extra: Dict[str, Any] = {}
    behaviour = behaviour_section(runs, _rate)  # RPT-023, SPEC-021
    if behaviour is not None:
        extra["behaviour"] = behaviour
        notes += [
            f"Judges {a['judges'][0]} and {a['judges'][1]} agree little (kappa {a['kappa']}); "
            "treat their labels with care"
            for a in behaviour["agreement"]
            if a["low"]
        ]
    strategy = strategy_section(runs, _rate)  # RPT-023, SPEC-022
    if strategy is not None:
        extra["strategy"] = strategy
    workspace = workspace_section(runs, _rate)  # RPT-023, SPEC-030 WSP-021
    if workspace is not None:
        extra["workspace"] = workspace
    web = browser_section(runs, _rate)  # RPT-023, SPEC-031 BRW-022
    if web is not None:
        extra["browser"] = web
    return {
        **extra,
        "world": {"name": world[0], "version": world[1]},
        "run_count": len(runs),
        "rated_games": rated_runs,
        "solo": solo,
        "scenarios": sorted({r.sha for r in runs if r.sha}),
        "judge_cost_usd": round(judge_cost, 10),
        "roles": roles,
        "competitors": competitors,
        "head_to_head": head_to_head,
        "notes": notes,
        "runs": [
            {
                "log": r.log,
                "page": r.page,
                "seed": r.seed,
                "scenario_sha256": r.sha,
                "reason": r.reason,
                "agents": dict(r.roles),
                "winners": r.winners,
                "rated": bool(r.pairwise()),
            }
            for r in runs
        ],
    }


def _seating_order(roles: Dict[str, str], a: str) -> Tuple[int, str]:
    """List the seating where `a` has the first role first."""
    first = next(iter(roles))
    return (0 if roles[first] == a else 1, json.dumps(roles, sort_keys=True))


def pooled_pass_rate(c: Dict[str, Any]) -> Optional[Interval]:
    """All evaluator verdicts of a competitor together (single-agent leaderboards)."""
    judged = sum(e["judged"] for e in c["evals"].values())
    passed = sum(e["passed"] for e in c["evals"].values())
    return _rate(passed, judged)


def _rank_key(c: Dict[str, Any], solo: bool) -> Tuple[int, float, str]:
    measure = pooled_pass_rate(c) if solo else c["rating"]
    if measure is None:
        return (1, 0.0, c["key"])
    return (0, -float(measure["value"]), c["key"])


def _notes(runs: List[_Run], competitors: List[Dict[str, Any]], solo: bool) -> List[str]:
    notes = []
    shas = {r.sha for r in runs if r.sha}
    if len(shas) > 1:
        notes.append(
            f"These runs come from {len(shas)} scenarios; different limits or rules make "
            "results less comparable."
        )
    unrated = [r for r in runs if r.winners is None]
    if unrated and not solo:
        reasons: Dict[str, int] = defaultdict(int)
        for r in unrated:
            reasons[r.reason] += 1
        detail = ", ".join(f"{k} {v}" for k, v in sorted(reasons.items()))
        noun = "run" if len(unrated) == 1 else "runs"
        verb = "is" if len(unrated) == 1 else "are"
        notes.append(
            f"{len(unrated)} {noun} ended without a result ({detail}) and {verb} not rated."
        )
    for upper, lower in zip(competitors, competitors[1:]):
        a = pooled_pass_rate(upper) if solo else upper["rating"]
        b = pooled_pass_rate(lower) if solo else lower["rating"]
        if a and b and a["low"] <= b["high"] and b["low"] <= a["high"]:
            notes.append(
                f"{upper['key']} and {lower['key']}: intervals overlap, not clearly different"
            )
    provisional = [c["key"] for c in competitors if c["provisional"] and c["rated_games"]]
    if provisional:
        notes.append(
            f"Provisional (fewer than {PROVISIONAL_BELOW} rated games): {', '.join(provisional)}"
        )
    return notes


# ---------------- the whole report ----------------


def build_report(paths: Sequence[PathLike], out_dir: Optional[PathLike] = None) -> Dict[str, Any]:
    """The report data (report.json, RPT-017); paths in it are relative to `out_dir`."""
    logs = collect_logs(paths)
    if not logs:
        raise ReportError(", ".join(str(p) for p in paths), "no run logs found")
    base = Path(out_dir).resolve() if out_dir else default_out(logs)
    runs, skipped = _load_runs(logs, base)
    if not runs:
        raise ReportError(
            ", ".join(str(p) for p in paths),
            "no readable run logs: " + "; ".join(f"{s['log']}: {s['reason']}" for s in skipped),
        )
    report = _assemble(runs, skipped)
    experiments = experiment_sections(paths, runs)
    if experiments:
        report["experiments"] = experiments
    return report


def _load_runs(logs: Sequence[Path], base: Path) -> Tuple[List[_Run], List[Dict[str, str]]]:
    runs: List[_Run] = []
    skipped: List[Dict[str, str]] = []
    for log in logs:
        events, reason = _read(log)
        rel = _rel(log, base)
        if events is None:
            skipped.append({"log": rel, "reason": reason})
        else:
            run = _Run(rel, events, _evals(log))
            run.path = log
            runs.append(run)
    runs.sort(key=lambda r: r.log)
    skipped.sort(key=lambda s: s["log"])
    return runs, skipped


def _assemble(runs: List[_Run], skipped: List[Dict[str, str]]) -> Dict[str, Any]:
    by_world: Dict[Tuple[str, str], List[_Run]] = defaultdict(list)
    for r in runs:
        by_world[(r.world[0], str(r.world[1]))].append(r)
    worlds = []
    for key in sorted(by_world):
        group = by_world[key]
        worlds.append(_world_report(group[0].world, group))
    items = []
    for r in runs:  # ERR-015: problems grouped by code, with the first log of each
        end = r.events[-1] if r.events and r.events[-1].get("type") == "run_end" else None
        rec = run_problem(end) if end else None
        if rec:
            items.append((rec, r.log))
        for res in r.evals:
            if isinstance(res, dict) and res.get("code"):
                what = f"{res.get('name')}: {res.get('error', '')}"
                items.append(({"code": res["code"], "what": what, "fix": res.get("fix")}, r.log))
    return {
        "report_version": 1,
        "logs": [r.log for r in runs],
        "skipped": skipped,
        "worlds": worlds,
        "problems": group_errors(items),
    }


def experiment_sections(paths: Sequence[PathLike], runs: List[_Run]) -> List[Dict[str, Any]]:
    """For each experiment folder among `paths`: each varied setting's values, with each
    competitor's results per world, computed as the rest of the report (RPT-022, EXP-011)."""
    sections = []
    by_path = {os.path.normcase(str(r.path.resolve())): r for r in runs if r.path is not None}
    for raw in paths:
        folder = Path(raw)
        if not (folder.is_dir() and (folder / MANIFEST).is_file()):
            continue
        manifest = _manifest(folder)
        cells = {c["id"]: c for c in manifest.get("cells") or [] if isinstance(c, dict)}
        cell_of: Dict[int, Dict[str, Any]] = {}
        for run in manifest["runs"]:
            key = os.path.normcase(str((folder / str(run.get("log", ""))).resolve()))
            if key in by_path and run.get("cell") in cells:
                cell_of[id(by_path[key])] = cells[run["cell"]]
        mine = [r for r in runs if id(r) in cell_of]
        settings = []
        for setting, values in (manifest.get("vary") or {}).items():
            rows = []
            for value in values:
                subset = [r for r in mine if cell_of[id(r)].get("vary", {}).get(setting) == value]
                worlds = []
                for w in _assemble(subset, [])["worlds"] if subset else []:
                    competitors = [
                        {
                            "key": c["key"],
                            "runs": c["runs"],
                            "rating": c["rating"],
                            "provisional": c["provisional"],
                            "score_rate": c["score_rate"],
                            "pass_rate": pooled_pass_rate(c),
                            "cost_mean_usd": c["cost_usd"]["mean"],
                            "steps_mean": c["steps_mean"],
                        }
                        for c in w["competitors"]
                    ]
                    worlds.append(
                        {"world": w["world"], "solo": w["solo"], "competitors": competitors}
                    )
                rows.append({"value": value, "runs": len(subset), "worlds": worlds})
            settings.append({"setting": setting, "values": rows})
        sections.append(
            {
                "name": str(manifest.get("experiment", folder.name)),
                "runs": len(mine),
                "cells": len(cells),
                "settings": settings,
            }
        )
    return sections


def write_report(
    paths: Sequence[PathLike], out: Optional[PathLike] = None, *, pages: bool = True
) -> Path:
    """Write report.json and report.html (and replay pages) into a folder; return it."""
    from agentplaykit.viewer import build_report_page, page_path, write_run_page

    logs = collect_logs(paths)
    if not logs:
        raise ReportError(", ".join(str(p) for p in paths), "no run logs found")
    folder = Path(out) if out else default_out(logs)
    folder.mkdir(parents=True, exist_ok=True)
    runs, skipped = _load_runs(logs, folder.resolve())
    if not runs:
        raise ReportError(
            ", ".join(str(p) for p in paths),
            "no readable run logs: " + "; ".join(f"{s['log']}: {s['reason']}" for s in skipped),
        )
    if pages:
        taken: Set[str] = set()
        for r in runs:
            assert r.path is not None
            name = page_path(r.path).name
            stem, n = name[: -len(".html")], 2
            while name in taken:
                name, n = f"{stem}-{n}.html", n + 1
            taken.add(name)
            write_run_page(r.path, folder / name)
            r.page = name
    report = _assemble(runs, skipped)
    experiments = experiment_sections(paths, runs)
    if experiments:
        report["experiments"] = experiments
    with (folder / "report.json").open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    with (folder / "report.html").open("w", encoding="utf-8", newline="\n") as f:
        f.write(build_report_page(report))
    return folder


# ---------------- terminal ----------------


def _fmt_interval(iv: Optional[Interval], digits: int, star: str = "") -> str:
    if iv is None:
        return "-"
    if digits == 0:
        return f"{iv['value']:.0f}{star} ({iv['low']:.0f}-{iv['high']:.0f})"
    return f"{iv['value']:.2f} ({iv['low']:.2f}-{iv['high']:.2f})"


def _fmt_cost(c: Dict[str, Any]) -> str:
    mean = c["cost_usd"]["mean"]
    text = "unknown" if mean is None else f"${mean:.4f}"
    unknown = c["cost_usd"]["unknown_runs"]
    return text + (f" ({unknown} unknown)" if unknown and mean is not None else "")


def _rate_text(iv: Optional[Interval]) -> str:
    return "-" if iv is None else f"{iv['value']:.2f} ({iv['low']:.2f}-{iv['high']:.2f})"


def _behaviour_lines(w: Dict[str, Any]) -> List[str]:
    """RPT-023: each behaviour rate with its interval and chances (BHV-009)."""
    b = w.get("behaviour")
    if not b:
        return []
    out = [f"  behaviour: {'rate (95%)'.ljust(18)}  chances"]
    for c in b["competitors"]:
        for label, m in c["metrics"].items():
            if not m["opportunities"]:
                continue
            note = "" if m["enough"] else "  not enough data"
            judged = " (judged)" if m["judged"] else ""
            out.append(
                f"    {c['key']}  {label}{judged}  {_rate_text(m['rate'])}  "
                f"{m['opportunities']}{note}"
            )
    for a in b["agreement"]:
        out.append(
            f"    judges {a['judges'][0]} and {a['judges'][1]}: agree {a['agreement']} "
            f"on {a['pairs']} pairs, kappa {a['kappa']}"
        )
    for row in b["consistency"]:
        out.append(
            f"    {row['key']}  same action in the same situation  {_rate_text(row['rate'])}  "
            f"{row['observations']}"
        )
    return out


def _workspace_lines(w: Dict[str, Any]) -> List[str]:
    """RPT-023: workspace checks and who did what (SPEC-030 WSP-021)."""
    ws = w.get("workspace")
    if not ws:
        return []
    out = ["  checks:"]
    for c in ws["checks"]:
        rate = _rate_text(c["rate"])
        out.append(f"    {c['name']} ({c['kind']})  passed {c['passed']}/{c['runs']}  {rate}")
    out.append(
        "  who did what: actions  files +new/changed  lines +/-  others' lines  messages  "
        "done (failed)"
    )
    for c in ws["contributions"]:
        out.append(
            f"    {c['key']}  {c['actions']}  {c['files_created']}/{c['files_changed']}  "
            f"+{c['lines_added']}/-{c['lines_removed']}  {c['lines_of_others_changed']}  "
            f"{c['messages']}  {c['said_done']} ({c['done_but_failed']})"
        )
    return out


def _browser_lines(w: Dict[str, Any]) -> List[str]:
    """RPT-023: browser checks, a row per competitor and the findings (SPEC-031 BRW-022)."""
    b = w.get("browser")
    if not b:
        return []
    out = ["  checks:"]
    for c in b["checks"]:
        rate = _rate_text(c["rate"])
        out.append(f"    {c['name']} ({c['kind']})  passed {c['passed']}/{c['runs']}  {rate}")
    out.append(
        "  browser: score  actions  pages  refused (not allowed)  failed  findings "
        "(matched/unmatched)  done (failed)"
    )
    for c in b["members"]:
        score = "—" if c["mean_score"] is None else f"{c['mean_score']:.2f}"
        out.append(
            f"    {c['key']}  {score}  {c['actions']}  {c['pages']}  "
            f"{c['refused']} ({c['refused_not_allowed']})  {c['failed_actions']}  "
            f"{c['findings']} ({c['findings_matched']}/{c['findings_unmatched']})  "
            f"{c['said_done']} ({c['done_but_failed']})"
        )
    for f in b["findings"][:20]:
        matched = f" -> {', '.join(f['matches'])}" if f["matches"] else ""
        out.append(f"    finding by {f['member']} [{f['severity']}]: {f['title']}{matched}")
    return out


def _strategy_lines(w: Dict[str, Any]) -> List[str]:
    """RPT-023: accuracy, regret and blunders (STR-010), learning (STR-008) and exploitation
    (STR-009), with "approximate, depth N" for approximate analysts (STR-015)."""
    s = w.get("strategy")
    if not s:
        return []
    out = []
    if s["competitors"]:
        out.append(f"  strategy ({s['label']}): accuracy, mean regret, blunders/move")
        for c in s["competitors"]:
            out.append(
                f"    {c['key']}  {_rate_text(c['accuracy'])}  {_rate_text(c['mean_regret'])}  "
                f"{_rate_text(c['blunder_rate'])}  ({c['moves']} moves)"
            )
    for row in s["learning"]:
        out.append(
            f"  learning: {row['key']} vs {', '.join(row['against']) or 'the world'} over "
            f"{row['games']} games: first third {_rate_text(row['first_third'])}, last third "
            f"{_rate_text(row['last_third'])}: {row['change']}"
        )
    for row in s["exploitation"]:
        thirds = ", ".join(_rate_text(t) for t in row["thirds"])
        out.append(
            f"  exploiting: {row['key']} plays {json.dumps(row['best_response'])} against "
            f"{row['opponent']}'s favourite {json.dumps(row['favourite'])}, by thirds: {thirds}"
        )
    return out


def format_leaderboard(report: Dict[str, Any]) -> str:
    """The terminal leaderboard (RPT-019)."""
    lines: List[str] = []
    for w in report["worlds"]:
        name = f"{w['world']['name']} {w['world']['version'] or ''}".strip()
        comps = w["competitors"]
        width = max([len("competitor")] + [len(c["key"]) for c in comps])
        if w["solo"]:
            lines.append(f"{name} · {w['run_count']} runs")
            header = ["#", "competitor".ljust(width), "runs", "pass rate (95%)".ljust(20)]
            lines.append("  " + "  ".join(header + ["steps", "cost/run"]))
            for c in comps:
                steps = "-" if c["steps_mean"] is None else f"{c['steps_mean']:.1f}"
                lines.append(
                    f"  {c['rank']:>1}  {c['key'].ljust(width)}  {c['runs']:>4}  "
                    f"{_fmt_interval(pooled_pass_rate(c), 2).ljust(20)}  {steps:>5}  "
                    f"{_fmt_cost(c)}"
                )
        else:
            lines.append(f"{name} · {w['rated_games']} rated games")
            lines.append(
                f"  #  {'competitor'.ljust(width)}  games  {'score rate'.ljust(18)}  "
                f"{'rating (95%)'.ljust(19)}  cost/game"
            )
            for c in comps:
                star = "*" if c["provisional"] else ""
                lines.append(
                    f"  {c['rank']:>1}  {c['key'].ljust(width)}  {c['rated_games']:>5}  "
                    f"{_fmt_interval(c['score_rate'], 2).ljust(18)}  "
                    f"{_fmt_interval(c['rating'], 0, star).ljust(19)}  {_fmt_cost(c)}"
                )
        for note in w["notes"]:
            if note.startswith("Provisional"):
                note = "* " + note[0].lower() + note[1:]
            lines.append(f"  {note}")
        if w["judge_cost_usd"]:
            lines.append(f"  judge cost (not counted above): ${w['judge_cost_usd']:.4f}")
        lines += _workspace_lines(w) + _browser_lines(w)
        lines += _behaviour_lines(w) + _strategy_lines(w)
        lines.append("")
    for g in report.get("problems") or []:  # ERR-015
        lines.append(f"problem: {g['count']}x [{g['code']}] {g['what']}")
        if g["fix"]:
            lines.append(f"  try: {g['fix']}")
        lines.append(f"  first: {g['first']}")
    for s in report["skipped"]:
        lines.append(f"skipped {s['log']}: {s['reason']}")
    return "\n".join(lines).rstrip("\n")


__all__ = [
    "ReportError",
    "build_report",
    "collect_logs",
    "competitor_key",
    "fit_ratings",
    "format_leaderboard",
    "pooled_pass_rate",
    "wilson",
    "write_report",
]
