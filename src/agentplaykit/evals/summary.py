# SPDX-License-Identifier: MIT
"""Many runs of one scenario and their summary (EVL-007, EVL-008, EVL-014)."""

from __future__ import annotations

import dataclasses
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from agentplaykit.core import RunResult
from agentplaykit.core.errors import group_errors, run_problem
from agentplaykit.registry import Registry
from agentplaykit.scenario import Scenario, run_scenario


def stats(values: Sequence[float]) -> Optional[Dict[str, float]]:
    """Mean and spread (population standard deviation, min, max), rounded for stable files."""
    if not values:
        return None
    return {
        "mean": round(statistics.fmean(values), 6),
        "stdev": round(statistics.pstdev(values), 6),
        "min": round(min(values), 6),
        "max": round(max(values), 6),
    }


def _outcome_key(winners: Optional[List[str]]) -> str:
    if winners is None:
        return "none"
    return "+".join(winners) if winners else "draw"


def _most_runs_first(item: Tuple[str, int]) -> Tuple[int, str]:
    return -item[1], item[0]


def _count_errors(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    """Each distinct error and how many runs it ended, most common first (EVL-015)."""
    counts: Dict[str, int] = {}
    for row in rows:
        if "error" in row:
            counts[str(row["error"])] = counts.get(str(row["error"]), 0) + 1
    return dict(sorted(counts.items(), key=_most_runs_first))


def summary_row(r: RunResult, seed: int) -> Dict[str, Any]:
    """One row of a multi-run summary (EVL-014, EVL-015)."""
    evals: Dict[str, Dict[str, Any]] = {}
    for res in r.evals:
        key, n = res["name"], 2
        while key in evals:
            key, n = f"{res['name']}#{n}", n + 1
        evals[key] = {k: res[k] for k in ("passed", "score", "error", "code", "fix") if k in res}
    row: Dict[str, Any] = {
        "seed": seed,
        "log": str(r.log_path),
        "reason": r.reason,
        "steps": r.steps,
        "cost_usd": round(r.total_cost_usd, 10),
        "winners": (r.outcome or {}).get("winners") if r.outcome is not None else None,
        "evals": evals,
    }
    if r.reason in ("world_error", "aborted") and r.error:
        row["error"] = r.error  # EVL-015: already redacted by the runner
    if r.explanation is not None:
        row["explanation"] = r.explanation  # SPEC-023 ERR-008
    return row


def problems(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Problems of the runs grouped by code, with the first log of each (ERR-015)."""
    items = []
    for row in rows:
        rec = run_problem({"type": "run_end", **row}) if "explanation" in row else None
        if rec is None and row.get("reason") in ("forfeit", "aborted", "world_error"):
            end = {"type": "run_end", "reason": row["reason"], "error": row.get("error")}
            rec = run_problem(end)
        if rec:
            items.append((rec, str(row["log"])))
        for name, res in (row.get("evals") or {}).items():
            if res.get("code"):
                what = f"{name}: {res.get('error', '')}"
                rec = {"code": res["code"], "what": what, "fix": res.get("fix")}
                items.append((rec, str(row["log"])))
    return group_errors(items)


def summarize(scenario: Scenario, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The summary of finished runs, without timestamps (EVL-007, EVL-014)."""
    eval_names: List[str] = []
    for row in rows:
        eval_names += [n for n in row["evals"] if n not in eval_names]
    evals_summary: Dict[str, Any] = {}
    for name in eval_names:
        results = [row["evals"][name] for row in rows if name in row["evals"]]
        judged = [r for r in results if r.get("passed") is not None]
        passed = sum(1 for r in judged if r["passed"])
        scores = [float(r["score"]) for r in results if isinstance(r.get("score"), (int, float))]
        evals_summary[name] = {
            "judged": len(judged),
            "passed": passed,
            "pass_rate": passed / len(judged) if judged else None,
            "score": stats(scores),
            "errors": sum(1 for r in results if "error" in r),
        }

    costs = [row["cost_usd"] for row in rows]
    cost_stats = stats(costs) or {}
    summary: Dict[str, Any] = {
        "scenario": scenario.name,
        "scenario_sha256": scenario.sha256,
        "runs": len(rows),
        "base_seed": scenario.seed,
        "seeds": [row["seed"] for row in rows],
        "logs": [row["log"] for row in rows],
        "reasons": dict(sorted(Counter(row["reason"] for row in rows).items())),
        "outcomes": dict(sorted(Counter(_outcome_key(row["winners"]) for row in rows).items())),
        "errors": _count_errors(rows),
        "problems": problems(rows),
        "steps": stats([row["steps"] for row in rows]),
        "cost_usd": {**cost_stats, "total": round(sum(costs), 10)},
        "evals": evals_summary,
        "rows": rows,
    }
    return summary


def run_many(
    scenario: Scenario,
    runs: int,
    *,
    out_dir: Union[str, Path, None] = None,
    registry: Optional[Registry] = None,
) -> Dict[str, Any]:
    """Run seeds base..base+runs-1, write each log and `<name>-summary.json`, return the summary."""
    if runs < 1:
        raise ValueError("runs must be at least 1")
    out = Path(out_dir or "runs")
    rows: List[Dict[str, Any]] = []
    for i in range(runs):
        seed = scenario.seed + i
        one = dataclasses.replace(
            scenario,
            seed=seed,
            log_path=str(out / f"{scenario.name}-{seed}.jsonl"),
            limits=dict(scenario.limits),
        )
        rows.append(summary_row(run_scenario(one, registry=registry), seed))
    summary = summarize(scenario, rows)
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{scenario.name}-summary.json").open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(summary, indent=2) + "\n")
    return summary


def format_summary(summary: Dict[str, Any], path: Optional[str] = None) -> str:
    seeds = summary["seeds"]
    steps, cost = summary["steps"], summary["cost_usd"]
    lines = [
        f"{summary['scenario']}: {summary['runs']} runs, seeds {seeds[0]} to {seeds[-1]}",
        "reasons:   " + ", ".join(f"{k} {v}" for k, v in summary["reasons"].items()),
        "outcomes:  " + ", ".join(f"{k} {v}" for k, v in summary["outcomes"].items()),
        *(f"errors:    {n}x {message}" for message, n in summary.get("errors", {}).items()),
        *(
            f"problems:  {g['count']}x [{g['code']}] {g['what']}"
            + (f"\n           try: {g['fix']}" if g["fix"] else "")
            + f"\n           first: {g['first']}"
            for g in summary.get("problems", [])
        ),
        f"steps:     mean {steps['mean']:.2f}, stdev {steps['stdev']:.2f}, "
        f"min {steps['min']:g}, max {steps['max']:g}",
        f"cost:      mean ${cost['mean']:.4f}, max ${cost['max']:.4f}, total ${cost['total']:.4f}",
    ]
    for name, e in summary["evals"].items():
        if e["pass_rate"] is None:
            line = f"{name}: no verdicts"
        else:
            line = f"{name}: pass rate {e['pass_rate']:.0%} ({e['passed']}/{e['judged']})"
        if e["score"]:
            line += f", mean score {e['score']['mean']:g}"
        if e["errors"]:
            line += f", {e['errors']} errors"
        lines.append(line)
    if path:
        lines.append(f"summary -> {path}")
    return "\n".join(lines)
