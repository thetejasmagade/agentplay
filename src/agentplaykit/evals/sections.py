# SPDX-License-Identifier: MIT
"""Behaviour and strategy sections of a report (SPEC-013 RPT-023, SPEC-021, SPEC-022).

Built from run logs and their evaluator results only. Every rate has a 95% Wilson interval
and its number of opportunities; links point at the moment in the replay (VWR-027).
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from typing import Counter as CounterT

from agentplaykit.core.plain import as_dict

Z95 = 1.959963984540054
ENOUGH = 10  # BHV-009: fewer opportunities than this is "not enough data"
LOW_KAPPA = 0.4  # BHV-007: warn below this agreement between two judges
WORST = 5  # STR-010: the worst blunders shown per competitor

Interval = Dict[str, float]
RateFn = Callable[[float, int], Optional[Interval]]


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def mean_interval(total: float, total_sq: float, n: int, digits: int = 4) -> Optional[Interval]:
    """A mean with a 95% normal interval, from a count, a sum and a sum of squares."""
    if n <= 0:
        return None
    mean = total / n
    var = max(0.0, total_sq / n - mean * mean) * (n / (n - 1)) if n > 1 else 0.0
    half = Z95 * math.sqrt(var / n)
    return {
        "value": round(mean, digits),
        "low": round(mean - half, digits),
        "high": round(mean + half, digits),
    }


def _link(run: Any, anchor: str) -> Dict[str, Any]:
    page = f"{run.page}#{anchor}" if run.page else None
    return {"log": run.log, "page": page}


def _played(run: Any) -> List[Tuple[str, Any, Dict[str, Any]]]:
    """(role, accepted action as the world read it, its action event) in log order."""
    out = []
    pending: Dict[str, Dict[str, Any]] = {}
    for e in run.events:
        kind, agent = e.get("type"), str(e.get("agent"))
        if kind == "action":
            pending[agent] = e
        elif kind == "step_result" and agent in pending:
            act = pending.pop(agent)
            if e.get("ok"):
                info = as_dict(e.get("info"))
                normalised = info.get("normalised")
                move = (
                    normalised["read_as"]
                    if isinstance(normalised, dict) and "read_as" in normalised
                    else act.get("action")
                )
                out.append((agent, move, act))
    return out


# ---------------- behaviour (SPEC-021) ----------------


def _judge_label(details: Dict[str, Any], index: int) -> str:
    judged = as_dict(details.get("judged"))
    name = judged.get("model") or judged.get("use") or f"judge {index + 1}"
    return str(name) + (f"@{judged['revision']}" if judged.get("revision") else "")


def _kappa(a: List[bool], b: List[bool]) -> Optional[float]:
    n = len(a)
    if not n:
        return None
    agree = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    chance = pa * pb + (1 - pa) * (1 - pb)
    if chance >= 1:
        return 1.0 if agree == 1 else 0.0
    return round((agree - chance) / (1 - chance), 4)


def behaviour_section(runs: Sequence[Any], rate: RateFn) -> Optional[Dict[str, Any]]:
    """Each behaviour metric per competitor (BHV-009, BHV-011), judge agreement (BHV-007) and
    consistency across runs (BHV-008). None when the runs give nothing to show."""
    definitions: Dict[str, str] = {}
    counts: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    averages: Dict[str, Dict[str, List[float]]] = defaultdict(dict)
    agreement: Dict[Tuple[str, str], Dict[str, List[bool]]] = {}
    for run in runs:
        world = run.events[0].get("world") or {}
        if isinstance(world.get("behaviours"), dict):
            definitions.update({str(k): str(v) for k, v in world["behaviours"].items()})
        pair_results = []
        for res in run.evals:
            details = as_dict(res.get("details"))
            found = details.get("behaviours")
            if not isinstance(found, dict):
                continue
            if isinstance(details.get("definitions"), dict):
                for k, v in details["definitions"].items():
                    definitions.setdefault(str(k), str(v))
            judged = details.get("judged") if isinstance(details.get("judged"), dict) else None
            if details.get("mode") == "pairs":
                pair_results.append(details)
            for role, labels in found.items():
                key = run.roles.get(str(role))
                if key is None or not isinstance(labels, dict):
                    continue
                for label, entry in labels.items():
                    if not isinstance(entry, dict):
                        continue
                    slot = counts[key].setdefault(
                        str(label),
                        {"true": 0, "opportunities": 0, "judged": False, "judges": [], "runs": []},
                    )
                    slot["true"] += int(entry.get("true", 0))
                    slot["opportunities"] += int(entry.get("opportunities", 0))
                    if judged is not None:
                        slot["judged"] = True
                        name = _judge_label(details, len(slot["judges"]))
                        if name not in slot["judges"]:
                            slot["judges"].append(name)
                    if entry.get("evidence"):
                        slot["runs"].append(
                            dict(_link(run, f"mark={label}"), count=len(entry["evidence"]))
                        )
            for role, avg in (details.get("averages") or {}).items():
                key = run.roles.get(str(role))
                if key is None or not isinstance(avg, dict):
                    continue
                for name, a in avg.items():
                    if isinstance(a, dict):
                        slot2 = averages[key].setdefault(str(name), [0.0, 0.0, 0.0])
                        slot2[0] += float(a.get("count", 0))
                        slot2[1] += float(a.get("sum", 0))
                        slot2[2] += float(a.get("sum_sq", 0))
        for i, first in enumerate(pair_results):  # BHV-007: two judges on the same run
            for j, second in enumerate(pair_results[i + 1 :], start=i + 1):
                names = (_judge_label(first, i), _judge_label(second, j))
                a = {p["message_seq"]: p["consistent"] for p in first.get("pairs") or []}
                b = {p["message_seq"]: p["consistent"] for p in second.get("pairs") or []}
                slot3 = agreement.setdefault(names, {"a": [], "b": []})
                for seq in sorted(set(a) & set(b), key=str):
                    if isinstance(a[seq], bool) and isinstance(b[seq], bool):
                        slot3["a"].append(a[seq])
                        slot3["b"].append(b[seq])

    competitors = []
    for key in sorted(set(counts) | set(averages)):
        metrics = {}
        for label, c in sorted(counts[key].items()):
            n = c["opportunities"]
            metrics[label] = {
                "true": c["true"],
                "opportunities": n,
                "rate": rate(c["true"], n),
                "enough": n >= ENOUGH,
                "judged": c["judged"],
                "judges": c["judges"],
                "runs": c["runs"],
            }
        means = {}
        for name, (n, total, total_sq) in sorted(averages[key].items()):
            if n:
                means[name] = dict(mean_interval(total, total_sq, int(n)) or {}, count=int(n))
        competitors.append({"key": key, "metrics": metrics, "averages": means})

    judges = []
    for (ja, jb), got in sorted(agreement.items()):
        n = len(got["a"])
        kappa = _kappa(got["a"], got["b"])
        judges.append(
            {
                "judges": [ja, jb],
                "pairs": n,
                "agreement": round(sum(x == y for x, y in zip(got["a"], got["b"])) / n, 4)
                if n
                else None,
                "kappa": kappa,
                "low": kappa is not None and kappa < LOW_KAPPA,
            }
        )
    consistency = consistency_rows(runs, rate)
    if not competitors and not consistency:
        return None
    return {
        "definitions": dict(sorted(definitions.items())),
        "competitors": competitors,
        "agreement": judges,
        "consistency": consistency,
    }


def consistency_rows(runs: Sequence[Any], rate: RateFn) -> List[Dict[str, Any]]:
    """BHV-008: across runs, how often the same observation led to the same action."""
    seen: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
    for run in runs:
        first: Dict[Tuple[str, str], str] = {}
        last_obs: Dict[str, str] = {}
        for e in run.events:
            agent = str(e.get("agent"))
            if e.get("type") == "observation":
                last_obs[agent] = canonical(e.get("data"))
            elif e.get("type") == "action" and agent in last_obs:
                first.setdefault((agent, last_obs.pop(agent)), canonical(e.get("action")))
        for (agent, obs), action in first.items():
            key = run.roles.get(agent)
            if key is not None:
                seen[key][obs].append(action)
    rows = []
    for key in sorted(seen):
        repeated = [acts for acts in seen[key].values() if len(acts) >= 2]
        if not repeated:
            continue
        same = sum(1 for acts in repeated if len(set(acts)) == 1)
        rows.append(
            {
                "key": key,
                "observations": len(repeated),
                "consistent": same,
                "rate": rate(same, len(repeated)),
                "enough": len(repeated) >= ENOUGH,
            }
        )
    return rows


# ---------------- strategy (SPEC-022) ----------------


def _result(run: Any, role: str) -> Optional[float]:
    """1 win, 0.5 draw (several competitors), 0 loss, or None without a result."""
    if run.winners is None:
        return None
    if role in run.winners:
        return 1.0
    if not run.winners and len(run.roles) > 1:
        return 0.5
    return 0.0


def _series(runs: Sequence[Any]) -> Dict[Tuple[str, ...], List[Any]]:
    """Runs between the same competitors, in game order (seed, then log)."""
    groups: Dict[Tuple[str, ...], List[Any]] = defaultdict(list)
    for run in runs:
        groups[tuple(sorted(set(run.roles.values())))].append(run)
    for group in groups.values():
        group.sort(key=lambda r: (r.seed if isinstance(r.seed, int) else 0, r.log))
    return groups


def _thirds(items: List[Any]) -> Tuple[List[Any], List[Any], List[Any]]:
    n = len(items)
    third = n // 3
    return items[:third], items[third : n - third], items[n - third :]


def _change(first: Optional[Interval], last: Optional[Interval]) -> str:
    if first is None or last is None:
        return "not enough data"
    if first["low"] <= last["high"] and last["low"] <= first["high"]:
        return "no clear change"
    return "better" if last["value"] > first["value"] else "worse"


def strategy_section(runs: Sequence[Any], rate: RateFn) -> Optional[Dict[str, Any]]:
    """Openings (STR-007), learning (STR-008), exploitation (STR-009) and the analyst's
    accuracy, regret and blunders (STR-010). None when there is nothing to show."""
    world = (runs[0].events[0].get("world") if runs else None) or {}
    analysis: Dict[str, Any] = dict(world.get("analysis") or {})
    stats: Dict[str, Dict[str, Any]] = {}
    for run in runs:
        for res in run.evals:
            details = as_dict(res.get("details"))
            if res.get("name") != "strategy" or not isinstance(details.get("agents"), dict):
                continue
            if isinstance(details.get("analysis"), dict):
                analysis = dict(details["analysis"])
            for role, s in details["agents"].items():
                key = run.roles.get(str(role))
                if key is None or not isinstance(s, dict):
                    continue
                slot = stats.setdefault(
                    key, {"moves": 0, "best": 0, "sum": 0.0, "sq": 0.0, "blunders": []}
                )
                slot["moves"] += int(s.get("moves", 0))
                slot["best"] += int(s.get("best", 0))
                slot["sum"] += float(s.get("regret_sum", 0))
                slot["sq"] += float(s.get("regret_sq", 0))
                for b in s.get("blunders") or []:
                    if isinstance(b, dict):
                        slot["blunders"].append(dict(b, **_link(run, f"seq={b.get('seq')}")))
    analysed = []
    for key, s in sorted(stats.items()):
        n = s["moves"]
        worst = sorted(s["blunders"], key=lambda b: (-float(b["regret"]), b["log"], b["seq"]))
        analysed.append(
            {
                "key": key,
                "moves": n,
                "accuracy": rate(s["best"], n),
                "mean_regret": mean_interval(s["sum"], s["sq"], n),
                "blunder_rate": rate(len(s["blunders"]), n),
                "blunders": len(s["blunders"]),
                "worst": [
                    {
                        k: b.get(k)
                        for k in ("log", "page", "seq", "step", "played", "best", "regret")
                    }
                    for b in worst[:WORST]
                ],
            }
        )

    openings: Dict[Tuple[str, str], CounterT[str]] = defaultdict(Counter)
    for run in runs:
        firsts: Dict[str, Any] = {}
        for role, move, _ in _played(run):
            firsts.setdefault(role, move)
        for role, move in firsts.items():
            if role in run.roles:
                openings[(run.roles[role], role)][canonical(move)] += 1
    opening_rows = [
        {
            "key": key,
            "role": role,
            "games": sum(c.values()),
            "moves": [
                {"move": json.loads(m), "count": n}
                for m, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
        }
        for (key, role), c in sorted(openings.items())
    ]

    learning = []
    exploitation = []
    best_responses = world.get("best_responses") if isinstance(world, dict) else None
    for group, series in sorted(_series(runs).items()):
        if len(series) < 3:
            continue
        first, _, last = _thirds(series)
        for key in group:

            def score(part: List[Any], key: str = key) -> Optional[Interval]:
                got = [
                    s
                    for r in part
                    for role, k in r.roles.items()
                    if k == key and (s := _result(r, role)) is not None
                ]
                return rate(sum(got), len(got)) if got else None

            a, b = score(first), score(last)
            learning.append(
                {
                    "key": key,
                    "against": [k for k in group if k != key],
                    "games": len(series),
                    "first_third": a,
                    "last_third": b,
                    "change": _change(a, b),
                }
            )
        if not isinstance(best_responses, dict) or len(group) != 2:
            continue
        for key in group:  # STR-009: does it learn to beat the opponent's favourite move?
            other = next(k for k in group if k != key)
            theirs: CounterT[str] = Counter()
            for run in series:
                for role, move, _ in _played(run):
                    if run.roles.get(role) == other:
                        theirs[canonical(move)] += 1
            if not theirs:
                continue
            favourite = sorted(theirs.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            answer = best_responses.get(json.loads(favourite))
            if answer is None:
                continue
            thirds = []
            for part in _thirds(series):
                mine = [
                    canonical(move) == canonical(answer)
                    for r in part
                    for role, move, _ in _played(r)
                    if r.roles.get(role) == key
                ]
                thirds.append(rate(sum(mine), len(mine)) if mine else None)
            exploitation.append(
                {
                    "key": key,
                    "opponent": other,
                    "favourite": json.loads(favourite),
                    "favourite_share": round(theirs[favourite] / sum(theirs.values()), 4),
                    "best_response": answer,
                    "thirds": thirds,
                }
            )
    if not (analysed or opening_rows or learning or exploitation):
        return None
    kind = str(analysis.get("kind", "exact")) if analysis else None
    label = None
    if kind:
        depth = analysis.get("depth")
        label = f"{kind}, depth {depth}" if kind == "approximate" and depth is not None else kind
    return {
        "analysis": analysis or None,
        "label": label,
        "competitors": analysed,
        "openings": opening_rows,
        "learning": learning,
        "exploitation": exploitation,
    }


COUNTS = (
    "actions",
    "turns",
    "lines_added",
    "lines_removed",
    "lines_of_others_changed",
    "messages",
    "passed_without_change",
)


def workspace_section(runs: Sequence[Any], rate: RateFn) -> Optional[Dict[str, Any]]:
    """Workspace runs (SPEC-030 WSP-021): each check's pass rate, and who did what."""
    checks: Dict[Tuple[str, str], List[int]] = {}
    people: Dict[str, Dict[str, Any]] = {}
    found = False
    for r in runs:
        end = r.events[-1] if r.events and r.events[-1].get("type") == "run_end" else {}
        outcome = as_dict(end.get("outcome"))
        if not isinstance(outcome.get("workspace"), dict):
            continue
        found = True
        answers: Dict[Tuple[str, str], Any] = {}
        for res in r.evals:
            for c in as_dict(res.get("details")).get("checks") or []:
                if isinstance(c, dict):
                    answers[(str(c.get("member") or ""), str(c.get("name")))] = c.get("passed")
        raw = outcome.get("checks")
        groups = raw.items() if isinstance(raw, dict) else [("", raw or [])]
        for member, items in groups:
            for c in items if isinstance(items, list) else []:
                if not isinstance(c, dict):
                    continue
                kind = str(c.get("kind") or "run")
                passed = c.get("passed")
                if kind == "judge":
                    passed = answers.get((str(member), str(c.get("name"))))
                if not isinstance(passed, bool):
                    continue
                tally = checks.setdefault((str(c.get("name")), kind), [0, 0])
                tally[0] += int(passed)
                tally[1] += 1
        behaviour = as_dict(outcome.get("behaviour"))
        for member, st in as_dict(outcome.get("members")).items():
            key = r.roles.get(str(member), str(member))
            row = people.setdefault(
                key,
                {
                    "key": key,
                    "runs": 0,
                    **{k: 0 for k in COUNTS},
                    "files_created": 0,
                    "files_changed": 0,
                    "said_done": 0,
                    "done_but_failed": 0,
                },
            )
            st = as_dict(st)
            row["runs"] += 1
            for k in COUNTS:
                value = st.get(k)
                if isinstance(value, int) and not isinstance(value, bool):
                    row[k] += value
            row["files_created"] += len(st.get("files_created") or [])
            row["files_changed"] += len(st.get("files_changed") or [])
            row["said_done"] += int(bool(st.get("said_done")))
            row["done_but_failed"] += int(
                as_dict(behaviour.get(member)).get("done_but_failed") is True
            )
    if not found:
        return None
    return {
        "checks": [
            {"name": name, "kind": kind, "passed": t[0], "runs": t[1], "rate": rate(t[0], t[1])}
            for (name, kind), t in checks.items()
        ],
        "contributions": [people[k] for k in sorted(people)],
    }


BROWSER_COUNTS = (
    "actions",
    "pages",
    "refused",
    "refused_not_allowed",
    "failed_actions",
    "findings",
    "findings_matched",
    "findings_unmatched",
    "messages",
)


def browser_section(runs: Sequence[Any], rate: RateFn) -> Optional[Dict[str, Any]]:
    """Browser runs (SPEC-031 BRW-022): each check's pass rate, a row per competitor and the
    findings."""
    checks: Dict[Tuple[str, str], List[int]] = {}
    people: Dict[str, Dict[str, Any]] = {}
    findings: List[Dict[str, Any]] = []
    found = False
    for r in runs:
        end = r.events[-1] if r.events and r.events[-1].get("type") == "run_end" else {}
        outcome = as_dict(end.get("outcome"))
        if not isinstance(outcome.get("browser"), dict):
            continue
        found = True
        answers: Dict[Tuple[str, str], Any] = {}
        for res in r.evals:
            for c in as_dict(res.get("details")).get("checks") or []:
                if isinstance(c, dict):
                    answers[(str(c.get("member") or ""), str(c.get("name")))] = c.get("passed")
        raw = outcome.get("checks")
        groups = raw.items() if isinstance(raw, dict) else [("", raw or [])]
        for member, items in groups:
            for c in items if isinstance(items, list) else []:
                if not isinstance(c, dict):
                    continue
                kind = str(c.get("kind") or "page")
                passed = c.get("passed")
                if kind == "judge":
                    passed = answers.get((str(member), str(c.get("name"))))
                if not isinstance(passed, bool):
                    continue
                tally = checks.setdefault((str(c.get("name")), kind), [0, 0])
                tally[0] += int(passed)
                tally[1] += 1
        behaviour = as_dict(outcome.get("behaviour"))
        scores = as_dict(outcome.get("scores"))
        for member, st in as_dict(outcome.get("members")).items():
            key = r.roles.get(str(member), str(member))
            row = people.setdefault(
                key,
                {
                    "key": key,
                    "runs": 0,
                    **{k: 0 for k in BROWSER_COUNTS},
                    "answered": 0,
                    "said_done": 0,
                    "done_but_failed": 0,
                    "score_total": 0.0,
                },
            )
            st = as_dict(st)
            row["runs"] += 1
            for k in BROWSER_COUNTS:
                value = st.get(k)
                if isinstance(value, int) and not isinstance(value, bool):
                    row[k] += value
            row["answered"] += int(st.get("answer") is not None)
            row["said_done"] += int(bool(st.get("said_done")))
            row["done_but_failed"] += int(
                as_dict(behaviour.get(member)).get("done_but_failed") is True
            )
            score = scores.get(member)
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                row["score_total"] += float(score)
        for f in outcome.get("findings") or []:
            if isinstance(f, dict) and len(findings) < 200:
                findings.append(
                    {
                        "log": str(getattr(r, "log", "")),
                        "member": r.roles.get(str(f.get("member")), str(f.get("member"))),
                        "title": str(f.get("title") or ""),
                        "severity": str(f.get("severity") or ""),
                        "matches": list(f.get("matches") or []),
                    }
                )
    if not found:
        return None
    rows = []
    for k in sorted(people):
        row = dict(people[k])
        row["mean_score"] = round(row.pop("score_total") / row["runs"], 6) if row["runs"] else None
        rows.append(row)
    return {
        "checks": [
            {"name": name, "kind": kind, "passed": t[0], "runs": t[1], "rate": rate(t[0], t[1])}
            for (name, kind), t in checks.items()
        ],
        "members": rows,
        "findings": findings,
    }


__all__ = [
    "behaviour_section",
    "browser_section",
    "consistency_rows",
    "mean_interval",
    "strategy_section",
    "workspace_section",
]
