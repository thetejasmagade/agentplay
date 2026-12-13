# SPDX-License-Identifier: MIT
"""Experiments: many scenarios x agents x settings x seeds from one file (SPEC-019, ADR-0011).

An experiment file is expanded into **cells** (one generated scenario each) and **runs** (one
cell with one seed). Every run plays exactly as `agentplaykit play` would. Runs can play in
worker processes, are recorded in `experiment.json` (the manifest) after each one finishes, and
are skipped on the next run of the same experiment when their log is already complete.
"""

from __future__ import annotations

import concurrent.futures as futures
import contextlib
import dataclasses
import hashlib
import itertools
import json
import multiprocessing
import os
import platform
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Union
from urllib.parse import urlparse

import yaml

from agentplaykit import __version__
from agentplaykit.agents.human import human_problem, seats_human
from agentplaykit.core import load_schema
from agentplaykit.core.errors import group_errors, run_problem
from agentplaykit.core.log import redact
from agentplaykit.registry import Registry
from agentplaykit.scenario import Problem, ScenarioError, _load, run_scenario

PathLike = Union[str, Path]
MANIFEST = "experiment.json"
FAILED = ("world_error", "aborted")
# Agents that never count against a hosted provider's limit (ADR-0011)
LOCAL_USES = ("ollama", "transformers", "command", "http", "mcp")


class ExperimentError(ValueError):
    """Problems with an experiment file, each with its fix."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("\n".join(str(p) for p in problems))
        self.problems = list(problems)


@dataclasses.dataclass
class Cell:
    """One generated scenario (EXP-001)."""

    id: str
    label: str
    scenario: Path  # the scenario file it came from
    doc: Dict[str, Any]  # the generated scenario
    text: str  # the generated scenario as YAML; its hash identifies the cell
    sha256: str
    vary: Dict[str, Any]
    seating: Optional[Dict[str, str]]  # role -> entrant name
    seeds: List[int]

    @property
    def providers(self) -> List[str]:
        return sorted({p for a in self.doc.get("agents") or [] if (p := provider_of(a))})


@dataclasses.dataclass
class Run:
    cell: Cell
    seed: int
    log: Path


@dataclasses.dataclass
class Experiment:
    name: str
    path: Path
    sha256: str
    doc: Dict[str, Any]
    cells: List[Cell]
    max_total_cost_usd: Optional[float]
    max_parallel_per_provider: int
    display: Optional[str] = None  # how the manifest names the file, when not its path

    def runs(self, folder: Path) -> List[Run]:
        out = []
        for cell in self.cells:
            name = cell.doc.get("name", "run")
            for seed in cell.seeds:
                out.append(Run(cell, seed, folder / cell.id / f"{name}-{seed}.jsonl"))
        return out


# ---------------- loading (EXP-001, EXP-002, EXP-010) ----------------


def provider_of(agent: Dict[str, Any]) -> Optional[str]:
    """The hosted provider an agent uses, or None for scripted, local and file agents."""
    use = agent.get("use")
    if not isinstance(use, str) or use.startswith("scripted/") or ".py" in use:
        return None
    if use in LOCAL_USES:
        return None
    config = agent.get("config") or {}
    if use == "chat_api":
        if config.get("local"):
            return None
        host = urlparse(str(config.get("base_url", ""))).hostname or "?"
        if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
            return None
        return f"chat_api:{host}"
    return use


def _slug(text: str, limit: int = 60) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-.")
    return slug[:limit].strip("-.") or "cell"


def _short(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))


def set_path(doc: Dict[str, Any], path: str, value: Any) -> None:
    """Set a dotted setting such as `world.config.rounds`; `agents.<id>` picks an agent by id."""
    parts = path.split(".")
    node: Any = doc
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if isinstance(node, list):
            match = [a for a in node if isinstance(a, dict) and a.get("id") == part]
            if not match:
                raise KeyError(f"no agent with id {part!r} at {'.'.join(parts[:i])}")
            if last:
                raise KeyError("a setting path must end in a field, not an agent")
            node = match[0]
            continue
        if not isinstance(node, dict):
            raise KeyError(f"{'.'.join(parts[:i])} is not a section of the scenario")
        if last:
            node[part] = value
        else:
            node = node.setdefault(part, {})


def scenario_hash(text: str, scenario: Path, doc: Dict[str, Any]) -> str:
    """The hash a run of this generated scenario records as `scenario_sha256`, so finished logs
    can be matched to their cell (EXP-008). Loading reads names but imports no plugin code."""
    try:
        return _load(text, str(scenario), scenario.parent, None).sha256
    except ScenarioError:  # an invalid cell: `check` reports it; keep the same formula
        canonical = json.dumps(
            doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _seatings(
    seating: str, roles: List[str], entrants: List[Dict[str, Any]]
) -> List[Optional[Dict[str, Dict[str, Any]]]]:
    if seating == "fixed" or not entrants:
        return [None]
    if seating == "all":
        return [dict(zip(roles, order)) for order in itertools.permutations(entrants, len(roles))]
    return [{role: e} for role in roles for e in entrants]  # each


def load_experiment(path: PathLike) -> Experiment:
    """Read and expand an experiment file; raise ExperimentError listing every problem."""
    import jsonschema

    path = Path(path)
    source = str(path)
    problems: List[Problem] = []
    try:
        raw = path.read_bytes()
    except OSError as exc:
        problem = Problem(source, "", f"cannot read it: {exc}", "check the path")
        raise ExperimentError([problem]) from exc
    try:
        doc = yaml.safe_load(raw.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        problem = Problem(source, "", f"not valid YAML: {exc}", "fix the syntax")
        raise ExperimentError([problem]) from exc
    if not isinstance(doc, dict):
        raise ExperimentError([Problem(source, "", "must be a YAML mapping", "see SPEC-019")])
    schema = load_schema("experiment.schema.json")
    for err in sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(doc), key=lambda e: list(e.path)
    ):
        where = ".".join(str(p) for p in err.absolute_path)
        problems.append(
            Problem(source, where, err.message, "see specs/schemas/experiment.schema.json")
        )
    if problems:
        raise ExperimentError(problems)

    entrants = list(doc.get("entrants") or [])
    seating = str(doc.get("seating", "fixed"))
    names = [e.get("name") for e in entrants]
    if seating != "fixed" and not entrants:
        problems.append(
            Problem(source, "seating", f'seating "{seating}" needs entrants', "add entrants")
        )
    if any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
        problems.append(
            Problem(source, "entrants", "every entrant needs a unique name", "add name: <label>")
        )
    if problems:  # the cells below need named entrants
        raise ExperimentError(problems)
    vary = dict(doc.get("vary") or {})
    combos = [dict(zip(vary, values)) for values in itertools.product(*vary.values())] or [{}]
    limits = dict(doc.get("limits") or {})

    cells: List[Cell] = []
    for s_index, rel in enumerate(doc["scenarios"]):
        spath = (path.parent / rel).resolve()
        where = f"scenarios[{s_index}]"
        try:
            base = yaml.safe_load(spath.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
            problems.append(Problem(source, where, f"cannot read {rel}: {exc}", "check the path"))
            continue
        if not isinstance(base, dict) or not isinstance(base.get("agents"), list):
            problems.append(
                Problem(source, where, f"{rel} has no agents list", "use a scenario with agents")
            )
            continue
        roles = [str(a.get("id")) for a in base["agents"] if isinstance(a, dict)]
        for seat in _seatings(seating, roles, entrants):
            for combo in combos:
                gen = json.loads(json.dumps(base))  # a deep copy of plain YAML data
                gen.pop("log", None)
                gen.pop("tournament", None)
                if limits:
                    gen["limits"] = {**(gen.get("limits") or {}), **limits}
                seat_names: Optional[Dict[str, str]] = None
                if seat:
                    seat_names = {}
                    for agent in gen["agents"]:
                        entrant = seat.get(str(agent.get("id")))
                        if entrant is None:
                            continue
                        agent.clear()
                        agent["id"] = next(r for r in roles if seat.get(r) is entrant)
                        agent.update({k: v for k, v in entrant.items()})
                        seat_names[agent["id"]] = str(entrant["name"])
                try:
                    for setting, value in combo.items():
                        set_path(gen, setting, value)
                except KeyError as exc:
                    problems.append(
                        Problem(
                            source,
                            f"vary.{setting}",
                            str(exc).strip("'\""),
                            "use a path that exists in the scenario",
                        )
                    )
                    continue
                text = yaml.safe_dump(gen, sort_keys=True, allow_unicode=True)
                sha = scenario_hash(text, spath, gen)
                label_parts = [str(gen.get("name", spath.stem))]
                if seat_names:
                    label_parts.append(" ".join(f"{r}={n}" for r, n in seat_names.items()))
                label_parts += [f"{k.split('.')[-1]}={_short(v)}" for k, v in combo.items()]
                label = " ".join(label_parts)
                first = int(gen.get("seed", 0) or 0)
                seeds = (
                    doc["seeds"]
                    if isinstance(doc["seeds"], list)
                    else [first + i for i in range(int(doc["seeds"]))]
                )
                cells.append(
                    Cell(
                        id=f"{_slug(label)}-{sha[:8]}",
                        label=label,
                        scenario=spath,
                        doc=gen,
                        text=text,
                        sha256=sha,
                        vary=dict(combo),
                        seating=seat_names,
                        seeds=[int(s) for s in seeds],
                    )
                )
    if not problems and any(seats_human(c.doc.get("agents")) for c in cells):  # HUM-014
        problems.append(human_problem(source, "entrants", "an experiment"))
    if problems:
        raise ExperimentError(problems)
    return Experiment(
        name=str(doc["experiment"]),
        path=path,
        sha256=hashlib.sha256(raw).hexdigest(),
        doc=doc,
        cells=cells,
        max_total_cost_usd=doc.get("max_total_cost_usd"),
        max_parallel_per_provider=int(doc.get("max_parallel_per_provider", 2)),
    )


def check_experiment(path: PathLike, registry: Optional[Registry] = None) -> List[Problem]:
    """Every problem in an experiment and its cells, without running or importing code (EXP-002)."""
    try:
        exp = load_experiment(path)
    except ExperimentError as exc:
        return exc.problems
    problems: List[Problem] = []
    for cell in exp.cells:
        try:
            _load(cell.text, f"{cell.scenario} [{cell.label}]", cell.scenario.parent, registry)
        except ScenarioError as exc:
            for p in exc.problems:
                problems.append(
                    Problem(str(exp.path), f"cell {cell.label}: {p.field}", p.what, p.fix)
                )
    return problems


# ---------------- playing one run (in a worker or in this process) ----------------


def _play(job: Dict[str, Any]) -> Dict[str, Any]:
    """Play one run exactly as `play` would (EXP-004). Module level, so workers can import it."""
    try:
        scenario = _load(job["text"], job["source"], Path(job["base_dir"]), None)
        scenario = dataclasses.replace(scenario, seed=job["seed"], log_path=job["log"])
        result = run_scenario(scenario)
        out = {
            "reason": result.reason,
            "cost_usd": result.total_cost_usd,
            "steps": result.steps,
            "error": result.error,
        }
        problem = run_problem({"type": "run_end", "explanation": result.explanation})
        if problem:
            out["problem"] = problem  # SPEC-023 ERR-015
        return out
    except Exception as exc:  # a broken cell must not stop the experiment (EXP-007)
        return {
            "reason": "world_error",
            "cost_usd": 0.0,
            "steps": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _job(run: Run) -> Dict[str, Any]:
    return {
        "text": run.cell.text,
        "source": f"{run.cell.scenario} [{run.cell.label}]",
        "base_dir": str(run.cell.scenario.parent),
        "seed": run.seed,
        "log": str(run.log),
    }


# ---------------- records (EXP-008, EXP-009) ----------------


def _log_state(log: Path, sha: str) -> Optional[Dict[str, Any]]:
    """The finished run's record when `log` is complete and belongs to this cell, else None."""
    try:
        lines = [x for x in log.read_text(encoding="utf-8").splitlines() if x.strip()]
        first, last = json.loads(lines[0]), json.loads(lines[-1])
    except (OSError, ValueError, IndexError):
        return None
    if first.get("type") != "run_start" or last.get("type") != "run_end":
        return None
    if first.get("scenario_sha256") != sha:
        return None
    state = {
        "reason": last.get("reason"),
        "cost_usd": last.get("total_cost_usd"),
        "steps": last.get("steps"),
        "error": last.get("error"),
    }
    problem = run_problem(last)
    if problem:
        state["problem"] = problem
    return state


def _models(log: Path) -> List[str]:
    """The models a log says actually answered (usage events; HFM-008 adds the revision)."""
    found = []
    try:
        for line in log.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("type") == "usage" and event.get("model"):
                found.append(str(event["model"]))
    except (OSError, ValueError):
        return []
    return found


def _secrets(exp: Experiment) -> List[str]:
    names = set()
    for cell in exp.cells:
        for agent in cell.doc.get("agents") or []:
            env = (
                (agent.get("config") or {}).get("api_key_env") if isinstance(agent, dict) else None
            )
            if isinstance(env, str) and os.environ.get(env):
                names.add(os.environ[env])
    return sorted(names)


def _shown(path: Path, base: Path) -> str:
    """`path` relative to `base`, or absolute when it is on another drive (Windows)."""
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return Path(path).resolve().as_posix()


def build_manifest(
    exp: Experiment, folder: Path, records: Dict[str, Dict[str, Any]]
) -> Dict[str, Any]:
    secrets = _secrets(exp)
    runs = []
    models = set()
    for run in exp.runs(folder):
        rel = run.log.relative_to(folder).as_posix()
        record = records.get(rel, {"state": "not played"})
        runs.append({"cell": run.cell.id, "seed": run.seed, "log": rel, **record})
        if record.get("state") in ("done", "failed") and run.log.is_file():
            models.update(_models(run.log))
    cells = [
        {
            "id": c.id,
            "label": c.label,
            "scenario": _shown(c.scenario, exp.path.parent),
            "scenario_sha256": c.sha256,
            "vary": c.vary,
            "seating": c.seating,
            "agents": redact(c.doc.get("agents") or [], secrets),
            "seeds": c.seeds,
        }
        for c in exp.cells
    ]
    return {
        "manifest_version": 1,
        "experiment": exp.name,
        "file": exp.display or str(exp.path),
        "file_sha256": exp.sha256,
        "versions": {
            "agentplaykit": __version__,
            "python": platform.python_version(),
            "platform": sys.platform,
        },
        "vary": {k: list(v) for k, v in (exp.doc.get("vary") or {}).items()},
        "max_total_cost_usd": exp.max_total_cost_usd,
        "cells": cells,
        "runs": runs,
        "model_revisions": sorted(models),
    }


def write_manifest(folder: Path, manifest: Dict[str, Any]) -> Path:
    """Write the manifest atomically, so an interruption never leaves half a file (EXP-008)."""
    path = folder / MANIFEST
    tmp = folder / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def experiment_folder(exp: Experiment, out: PathLike = "runs", fresh: bool = False) -> Path:
    folder = Path(out) / exp.name
    if fresh and folder.exists():  # start over in a new folder (EXP-008)
        n = 2
        while (Path(out) / f"{exp.name}-{n}").exists():
            n += 1
        folder = Path(out) / f"{exp.name}-{n}"
    return folder


# ---------------- planning (EXP-003) ----------------


def plan(exp: Experiment, out: PathLike = "runs") -> Dict[str, Any]:
    """Cells, run counts, finished runs, and cost estimates, without running anything."""
    folder = experiment_folder(exp, out)
    cells: List[Dict[str, Any]] = []
    upper: Optional[float] = 0.0
    expected_total, seen_costs = 0.0, 0
    for cell in exp.cells:
        done, costs = 0, []
        name = cell.doc.get("name", "run")
        for seed in cell.seeds:
            state = _log_state(folder / cell.id / f"{name}-{seed}.jsonl", cell.sha256)
            if state:
                done += 1
                if isinstance(state.get("cost_usd"), (int, float)):
                    costs.append(float(state["cost_usd"]))
        left = len(cell.seeds) - done
        cap = (cell.doc.get("limits") or {}).get("max_cost_usd", 1.0)
        if upper is not None:
            upper = None if cap is None else upper + float(cap) * left
        if costs:
            expected_total += sum(costs) / len(costs) * left
            seen_costs += len(costs)
        cells.append({"id": cell.id, "label": cell.label, "runs": len(cell.seeds), "done": done})
    runs = sum(int(c["runs"]) for c in cells)
    return {
        "experiment": exp.name,
        "folder": str(folder),
        "cells": cells,
        "runs": runs,
        "left": runs - sum(int(c["done"]) for c in cells),
        "max_cost_usd": upper,
        "expected_cost_usd": round(expected_total, 6) if seen_costs else None,
        "estimated_from": seen_costs,
        "budget_usd": exp.max_total_cost_usd,
    }


def format_plan(p: Dict[str, Any]) -> str:
    lines = [
        f"experiment {p['experiment']}: {len(p['cells'])} cells, {p['runs']} runs, "
        f"{p['left']} left -> {p['folder']}"
    ]
    for c in p["cells"]:
        done = f", {c['done']} done" if c["done"] else ""
        lines.append(f"  {c['label']}  ({c['runs']} runs{done})")
    upper = p["max_cost_usd"]
    lines.append(
        f"cost: at most ${upper:.2f} for the runs left (each run's max_cost_usd)"
        if upper is not None
        else "cost: no upper bound (max_cost_usd is off in some cells)"
    )
    if p["expected_cost_usd"] is not None:
        lines.append(
            f"      about ${p['expected_cost_usd']:.4f} expected, "
            f"from {p['estimated_from']} earlier runs"
        )
    else:
        lines.append("      no earlier runs to estimate the expected cost from")
    if p["budget_usd"] is not None:
        lines.append(f"      the experiment stops starting runs at ${p['budget_usd']:.2f}")
    return "\n".join(lines)


# ---------------- running (EXP-004..008, EXP-013) ----------------


def run_experiment(
    path: PathLike,
    out: PathLike = "runs",
    workers: int = 1,
    *,
    stop_on_error: bool = False,
    fresh: bool = False,
    echo: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Play every run that is not finished yet; return the manifest (EXP-013)."""
    exp = load_experiment(path)
    folder = experiment_folder(exp, out, fresh)
    return execute(exp, folder, workers, stop_on_error=stop_on_error, echo=echo)


def execute(
    exp: Experiment,
    folder: Path,
    workers: int = 1,
    *,
    stop_on_error: bool = False,
    echo: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Play every unfinished run of an expanded experiment into `folder`; return the manifest.

    Benchmark suites (SPEC-020 BEN-004) build their cells directly and play them here."""
    if any(seats_human(c.doc.get("agents")) for c in exp.cells):  # SPEC-027 HUM-014
        raise ExperimentError([human_problem(str(exp.path), "agents", "an experiment")])
    folder.mkdir(parents=True, exist_ok=True)
    runs = exp.runs(folder)
    records: Dict[str, Dict[str, Any]] = {}
    pending: List[Run] = []
    for run in runs:
        state = _log_state(run.log, run.cell.sha256)
        rel = run.log.relative_to(folder).as_posix()
        if state:  # finished earlier: skip it (EXP-008)
            records[rel] = {"state": "failed" if state["reason"] in FAILED else "done", **state}
        else:
            pending.append(run)
    write_manifest(folder, build_manifest(exp, folder, records))
    spent = sum(r.get("cost_usd") or 0.0 for r in records.values())
    echo(
        f"experiment {exp.name}: {len(runs)} runs, {len(runs) - len(pending)} already done, "
        f"{len(pending)} to play -> {folder}"
    )
    if workers > 1 and any(
        a.get("use") == "transformers" for c in exp.cells for a in c.doc.get("agents") or []
    ):
        echo(
            "note: each worker loads its own copy of a transformers model; "
            "memory use grows with --workers"
        )

    if pending:  # SPEC-033 SRV-007, SRV-008: one model container per key, ready before runs
        from agentplaykit.agents.serving import prestart

        seen: Dict[str, Dict[str, Any]] = {}
        for c in exp.cells:
            for a in c.doc.get("agents") or []:
                config = a.get("config") if isinstance(a, dict) else None
                if isinstance(config, dict) and "serve" in config:
                    seen.setdefault(json.dumps(config, sort_keys=True, default=str), config)
        if seen:
            prestart(
                [(str(cfg.get("model", "")), cfg) for cfg in seen.values()],
                say=echo,
                log_dir=folder / "serving",
            )

    if pending:  # SPEC-034 HTW-013: one world server per config, shared with the workers
        from agentplaykit.envs import http_world

        limits: List[int] = []
        for c in exp.cells:
            world = c.doc.get("world") or {}
            if world.get("use") != "http":
                continue
            wconf = dict(world.get("config") or {})
            url, _ = http_world.ensure_server(
                wconf, c.scenario.parent.resolve(), log_dir=folder, say=echo
            )
            with contextlib.suppress(http_world.WorldServerError):
                hello = http_world.Client(url, wconf).handshake()
                if isinstance(hello.get("max_sessions"), int):
                    limits.append(hello["max_sessions"])
        if limits and workers > min(limits):
            echo(
                f"note: the world server takes at most {min(limits)} sessions at once; "
                f"--workers lowered from {workers} to {min(limits)}"
            )
            workers = min(limits)

    stop = False

    def record(run: Run, result: Dict[str, Any]) -> None:
        nonlocal spent, stop
        rel = run.log.relative_to(folder).as_posix()
        failed = result["reason"] in FAILED
        records[rel] = {"state": "failed" if failed else "done", **result}
        spent += result.get("cost_usd") or 0.0
        echo(
            f"  {run.cell.label} seed {run.seed}: {result['reason']}"
            + (f" ({result['error']})" if failed and result.get("error") else "")
        )
        if exp.max_total_cost_usd is not None and spent >= exp.max_total_cost_usd and not stop:
            stop = True
            echo(f"budget of ${exp.max_total_cost_usd:.2f} reached: starting no more runs")
        if failed and stop_on_error and not stop:
            stop = True
            echo("a run failed: stopping (--stop-on-error)")
        write_manifest(folder, build_manifest(exp, folder, records))

    cap = exp.max_parallel_per_provider
    busy: Counter[str] = Counter()

    def next_run() -> Optional[Run]:
        for i, run in enumerate(pending):
            if all(busy[p] < cap for p in run.cell.providers):
                return pending.pop(i)
        return None

    try:
        if workers <= 1:
            while pending and not stop:
                run = pending.pop(0)
                run.log.parent.mkdir(parents=True, exist_ok=True)
                record(run, _play(_job(run)))
        else:
            context = multiprocessing.get_context("spawn")
            with futures.ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
                inflight: Dict[futures.Future, Run] = {}  # type: ignore[type-arg]
                try:
                    while (pending and not stop) or inflight:
                        while not stop and len(inflight) < workers:
                            chosen = next_run()
                            if chosen is None:
                                break
                            chosen.log.parent.mkdir(parents=True, exist_ok=True)
                            for p in chosen.cell.providers:
                                busy[p] += 1
                            inflight[pool.submit(_play, _job(chosen))] = chosen
                        if not inflight:
                            break
                        finished, _ = futures.wait(inflight, return_when=futures.FIRST_COMPLETED)
                        for fut in finished:
                            run = inflight.pop(fut)
                            for p in run.cell.providers:
                                busy[p] -= 1
                            try:
                                result = fut.result()
                            except Exception as exc:  # the worker process died
                                result = {
                                    "reason": "aborted",
                                    "cost_usd": 0.0,
                                    "steps": 0,
                                    "error": f"worker failed: {exc}",
                                }
                            record(run, result)
                except KeyboardInterrupt:
                    for fut in inflight:
                        fut.cancel()
                    raise
    except KeyboardInterrupt:
        manifest = build_manifest(exp, folder, records)
        write_manifest(folder, manifest)
        echo("interrupted: the manifest and every finished log are saved; run again to continue")
        raise
    manifest = build_manifest(exp, folder, records)
    write_manifest(folder, manifest)
    states = Counter(r["state"] for r in manifest["runs"])
    echo(
        f"done {states.get('done', 0)}, failed {states.get('failed', 0)}, "
        f"not played {states.get('not played', 0)}; "
        f"cost ${spent:.4f} -> {folder / MANIFEST}"
    )
    return manifest


# ---------------- status (EXP-012) ----------------


def read_manifest(folder: PathLike) -> Dict[str, Any]:
    path = Path(folder)
    if path.is_dir():
        path = path / MANIFEST
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def status(folder: PathLike) -> Dict[str, Any]:
    manifest = read_manifest(folder)
    runs = manifest["runs"]
    states = Counter(r["state"] for r in runs)
    items = []
    for r in runs:  # ERR-015: grouped by code
        problem = r.get("problem")
        if problem is None and r.get("reason") in FAILED:
            end = {"type": "run_end", "reason": r["reason"], "error": r.get("error")}
            problem = run_problem(end)
        if problem:
            items.append((problem, str(r.get("log", ""))))
    errors = group_errors(items)
    cost = sum(r.get("cost_usd") or 0.0 for r in runs if r["state"] in ("done", "failed"))
    return {
        "experiment": manifest["experiment"],
        "runs": len(runs),
        "done": states.get("done", 0),
        "failed": states.get("failed", 0),
        "left": states.get("not played", 0),
        "cost_usd": round(cost, 10),
        "errors": errors[:5],
    }


def format_status(s: Dict[str, Any]) -> str:
    lines = [
        f"experiment {s['experiment']}: {s['done']} done, {s['failed']} failed, {s['left']} left "
        f"of {s['runs']} runs; cost so far ${s['cost_usd']:.4f}"
    ]
    for g in s["errors"]:
        lines.append(f"  {g['count']}x [{g['code']}] {g['what']}")
        if g["fix"]:
            lines.append(f"     try: {g['fix']}")
    return "\n".join(lines)


def is_experiment_file(path: PathLike) -> bool:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return False
    return isinstance(doc, dict) and "experiment" in doc


__all__ = [
    "MANIFEST",
    "Cell",
    "Experiment",
    "ExperimentError",
    "check_experiment",
    "execute",
    "format_plan",
    "format_status",
    "is_experiment_file",
    "load_experiment",
    "plan",
    "read_manifest",
    "run_experiment",
    "status",
]
