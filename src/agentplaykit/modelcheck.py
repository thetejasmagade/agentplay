# SPDX-License-Identifier: MIT
"""`agentplaykit model check`: how reliably a model plays, and which settings help (SPEC-025).

The check is an experiment (SPEC-019): each variant of the agent (as configured, with the
`format_hints` wrapper, with `constrain: true`) is an entrant, seated in every role of three
short games against `scripted/random`, with fixed seeds (REL-011). The logs stay in `--out`, so
`agentplaykit report` and the viewer can read them (REL-013).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import yaml

from agentplaykit.agents.human import human_problem, seats_human
from agentplaykit.core.log import PathLike

SCENARIOS = Path(__file__).parent / "scenarios" / "model-check"
WORLDS = ("tic-tac-toe", "rps", "chess")
LENIENT = ("other_key", "list", "prose")
# (entrant name, label in the table)
VARIANTS = (
    ("as-configured", "as configured"),
    ("format-hints", "+format_hints"),
    ("constrained", "+constrained"),
)
FAILED = ("world_error", "aborted")


class ModelCheckError(ValueError):
    """A bad `--worlds` or `--games`, or an agent that cannot be loaded."""


@dataclass
class Row:
    """One variant's results (REL-013)."""

    name: str
    label: str
    games: int = 0
    finished: int = 0  # games that ended without a forfeit or a failure
    forfeits: int = 0
    replies: int = 0
    readable: int = 0
    first_tries: int = 0
    legal_first: int = 0
    lenient: int = 0
    seconds: float = 0.0
    cost: Optional[float] = 0.0
    errors: Counter = field(default_factory=Counter)  # type: ignore[type-arg]

    def share(self, part: int, whole: int) -> str:
        return f"{round(100 * part / whole)}%" if whole else "-"

    @property
    def per_move(self) -> Optional[float]:
        return self.seconds / self.replies if self.replies else None

    @property
    def clean(self) -> bool:
        """Every game finished without a forfeit (REL-014)."""
        return self.games > 0 and self.finished == self.games


def _wrap_names(wrap: Sequence[Any]) -> List[str]:
    names = []
    for w in wrap:
        if isinstance(w, str):
            names.append(w)
        elif isinstance(w, dict) and len(w) == 1:
            names.append(str(next(iter(w))))
    return names


def _agent_class(use: str) -> Any:
    from agentplaykit.registry import REGISTRY

    if ".py" in use:
        return REGISTRY.load_ref(use)
    entry = REGISTRY.find("agent", use)
    if entry is None:
        raise ModelCheckError(f'unknown agent "{use}"; see agentplaykit env list for worlds')
    return REGISTRY.load(entry)


def variants(ref: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """The entrants to compare, and why any variant was skipped (REL-011)."""
    base = {k: v for k, v in ref.items() if k in ("use", "config", "wrap")}
    config = dict(base.get("config") or {})
    wrap = list(base.get("wrap") or [])
    out = [{"name": VARIANTS[0][0], **base}]
    skipped: Dict[str, str] = {}
    if "format_hints" in _wrap_names(wrap):
        skipped[VARIANTS[1][1]] = "the agent already uses format_hints"
    else:
        out.append({"name": VARIANTS[1][0], **base, "wrap": [*wrap, "format_hints"]})
    cls = _agent_class(str(base["use"]))
    if config.get("constrain"):
        skipped[VARIANTS[2][1]] = "the agent is already constrained"
    elif not getattr(cls, "constrains", False):
        skipped[VARIANTS[2][1]] = (
            f'"{base["use"]}" does not support constrain (chat_api and its presets do)'
        )
    else:
        constrained = {k: v for k, v in config.items() if k != "json_mode"}
        out.append({"name": VARIANTS[2][0], **base, "config": {**constrained, "constrain": True}})
    return out, skipped


def priced(ref: Dict[str, Any]) -> bool:
    """Whether the agent may cost money: a price in its config, or a hosted service."""
    config = ref.get("config") or {}
    if config.get("price"):
        return True
    cls = _agent_class(str(ref["use"]))
    preset = getattr(cls, "preset", None)
    return bool(getattr(preset, "hosted", False)) or getattr(cls, "kind", "") == "anthropic"


def slug(ref: Dict[str, Any]) -> str:
    """An experiment name for the agent: lowercase letters, digits, - and _."""
    from agentplaykit.bench import agent_name

    name = re.sub(r"[^a-z0-9_-]+", "-", agent_name(ref)).strip("-_")
    return (name or "agent")[:64]


def write_experiment(
    ref: Dict[str, Any],
    entrants: List[Dict[str, Any]],
    worlds: Sequence[str],
    games: int,
    out: Path,
    budget: Optional[float],
) -> Path:
    """The check as an experiment file in `out` (each seed is played once in each role)."""
    doc: Dict[str, Any] = {
        "agentplay": 1,
        "experiment": slug(ref),
        "description": "agentplaykit model check",
        "scenarios": [str((SCENARIOS / f"{w}.yaml").resolve()) for w in worlds],
        "entrants": entrants,
        "seating": "each",
        "seeds": max(1, (games + 1) // 2),
    }
    if budget is not None:
        doc["max_total_cost_usd"] = budget  # REL-012, as EXP-005 does
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{doc['experiment']}.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def _ts(event: Dict[str, Any]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(event.get("ts", "")).replace("Z", "+00:00"))
    except ValueError:
        return None


def tally(logs: Sequence[Path], rows: Dict[str, Row]) -> None:
    """Add each log to the row of the variant it tested."""
    for path in logs:
        try:
            events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        except (OSError, ValueError):
            continue
        if not events or events[0].get("type") != "run_start":
            continue
        tested = {
            str(a.get("id")): rows[str(a.get("name"))]
            for a in events[0].get("agents") or []
            if str(a.get("name")) in rows
        }
        if not tested:
            continue
        end = events[-1] if events[-1].get("type") == "run_end" else {}
        forfeit = next((e.get("agent") for e in events if e.get("type") == "forfeit"), None)
        fresh = {aid: True for aid in tested}
        for aid, row in tested.items():
            row.games += 1
            if forfeit == aid:
                row.forfeits += 1
            elif end and end.get("reason") not in FAILED:
                row.finished += 1
            elif end.get("error"):
                row.errors[str(end["error"])[:160]] += 1
            start, stop = _ts(events[0]), _ts(end) if end else None
            if start and stop:  # the scripted opponent takes almost no time
                row.seconds += (stop - start).total_seconds()
        for e in events:
            aid = str(e.get("agent"))
            row = tested.get(aid)  # type: ignore[assignment]
            if row is None:
                continue
            kind = e.get("type")
            if kind == "action":
                row.replies += 1
                row.readable += 1
                if e.get("read") in LENIENT:
                    row.lenient += 1
            elif kind == "agent_error":
                row.replies += 1
                row.errors[str(e.get("message", ""))[:160]] += 1
                if fresh[aid]:
                    row.first_tries += 1
                fresh[aid] = False
            elif kind == "step_result":
                ok = bool(e.get("ok"))
                if fresh[aid]:
                    row.first_tries += 1
                    row.legal_first += int(ok)
                if not ok:
                    row.errors[str(e.get("error", ""))[:160]] += 1
                fresh[aid] = ok
            elif kind == "usage":
                cost = e.get("cost_usd")
                if cost is None:
                    row.cost = None
                elif row.cost is not None and isinstance(cost, (int, float)):
                    row.cost += float(cost)


def recommend(rows: List[Row]) -> Optional[Row]:
    """Fewest forfeits, then most legal first tries, then the fastest (REL-013)."""
    played = [r for r in rows if r.games]
    if not played:
        return None

    def key(r: Row) -> Tuple[int, float, float]:
        legal = r.legal_first / r.first_tries if r.first_tries else 0.0
        speed = round(r.per_move or 0.0, 1)  # ties keep the table's order
        return (r.forfeits + (r.games - r.finished), -round(legal, 2), speed)

    return min(played, key=key)


def snippet(entrant: Dict[str, Any]) -> str:
    """The agent entry for a scenario that uses this variant."""

    def flow(value: Any) -> str:
        return str(yaml.safe_dump(value, default_flow_style=True, width=1000)).strip()

    lines = ["  - id: x", f"    use: {entrant['use']}"]
    if entrant.get("config"):
        lines.append(f"    config: {flow(entrant['config'])}")
    if entrant.get("wrap"):
        lines.append(f"    wrap: {flow(entrant['wrap'])}")
    return "\n".join(lines)


def format_table(rows: List[Row], skipped: Dict[str, str]) -> str:
    head = (
        f"{'variant':<16} {'games':>5} {'moves':>6} {'readable':>9} {'legal 1st':>10} "
        f"{'lenient':>8} {'forfeits':>9} {'s/move':>7} {'cost':>9}"
    )
    lines = [head]
    for r in rows:
        per = f"{r.per_move:.1f}" if r.per_move is not None else "-"
        cost = "unknown" if r.cost is None else f"${r.cost:.4f}"
        lines.append(
            f"{r.label:<16} {r.games:>5} {r.replies:>6} {r.share(r.readable, r.replies):>9} "
            f"{r.share(r.legal_first, r.first_tries):>10} {r.lenient:>8} {r.forfeits:>9} "
            f"{per:>7} {cost:>9}"
        )
    for label, why in skipped.items():
        lines.append(f"{label:<16} skipped: {why}")
    return "\n".join(lines)


def check_model(
    ref: Dict[str, Any],
    *,
    games: int = 2,
    worlds: Sequence[str] = WORLDS,
    out: PathLike = "runs/model-check",
    workers: int = 1,
    budget: Optional[float] = None,
    echo: Callable[[str], None] = print,
) -> Tuple[int, List[Row]]:
    """Play the check and print the table and recommendation; return (exit code, rows)."""
    from agentplaykit.experiments import load_experiment, plan, run_experiment

    if seats_human(ref):  # SPEC-027 HUM-014
        from agentplaykit.bench import BenchError

        raise BenchError([human_problem("--agent", "use", "the model check")])
    unknown = [w for w in worlds if w not in WORLDS]
    if unknown or not worlds:
        raise ModelCheckError(
            f"unknown world {', '.join(unknown) or '(none)'}; use some of {', '.join(WORLDS)}"
        )
    if games < 1:
        raise ModelCheckError("--games must be at least 1")
    entrants, skipped = variants(ref)
    folder = Path(out)
    path = write_experiment(ref, entrants, worlds, games, folder, budget)
    exp = load_experiment(path)
    p = plan(exp, folder)
    name = entrants[0].get("config", {}).get("model") or ref["use"]
    display = f"{ref['use']}:{name}" if name != ref["use"] else str(name)
    per_world = 2 * len(exp.cells[0].seeds) if exp.cells else 0
    if priced(ref):
        upper = p["max_cost_usd"]
        cost = f"at most ${upper:.2f}" if upper is not None else "no upper bound"
        if p["expected_cost_usd"] is not None:
            cost += f", about ${p['expected_cost_usd']:.4f} expected"
        if budget is not None:
            cost += f", stops starting games at ${budget:.2f}"
    else:
        cost = "local, cost $0"
    echo(
        f"model check: {display}, {p['runs']} games ({len(worlds)} world"
        f"{'s' if len(worlds) != 1 else ''} x {per_world} games x {len(entrants)} variant"
        f"{'s' if len(entrants) != 1 else ''}), {cost}"
    )
    run_experiment(
        path, folder, workers, echo=lambda line: echo(line) if line[:2] == "  " else None
    )
    rows = {e["name"]: Row(e["name"], dict(VARIANTS)[e["name"]]) for e in entrants}
    logs = folder / exp.name
    tally([run.log for run in exp.runs(logs) if run.log.is_file()], rows)
    ordered = list(rows.values())
    echo("")
    echo(format_table(ordered, skipped))
    echo("")
    best = recommend(ordered)
    if best is not None and best.clean:
        why = "no forfeits" if not best.forfeits else f"{best.forfeits} forfeits"
        label = best.label.lstrip("+")
        echo(f"Recommended: {label} ({why}). In a scenario:")
        echo(snippet(next(e for e in entrants if e["name"] == best.name)))
        echo("")
        echo(f"Logs: {logs} (agentplaykit report {logs})")
        return 0, ordered
    errors: Counter = Counter()  # type: ignore[type-arg]
    for r in ordered:
        errors.update(r.errors)
    common = errors.most_common(1)[0][0] if errors else "no game finished"
    echo(f"{display} cannot yet play reliably: no variant finished every game without a forfeit.")
    echo(f"  most common error: {common}")
    echo("  try a larger model" + (", or constrain: true" if VARIANTS[2][1] not in skipped else ""))
    echo(f"Logs: {logs} (agentplaykit report {logs})")
    return 1, ordered


__all__ = ["ModelCheckError", "Row", "check_model", "recommend", "variants"]
