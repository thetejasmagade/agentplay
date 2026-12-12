# SPDX-License-Identifier: MIT
"""Benchmark suites: one score that means the same for everyone (SPEC-020, ADR-0012).

A suite is a folder with `suite.yaml`, the scenarios and code it uses, and `suite.lock`. Each
task plays one scenario on fixed seeds with the tested agent in one slot. Tasks are scored
against a baseline (0) and a reference (1); the combined score is their weighted mean, with
seeded bootstrap intervals. Runs go through the experiment machinery (SPEC-019), so they are
resumable, budgeted and parallel, and every number traces back to a run log.
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
import math
import os
import platform
import random
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import yaml

from agentplaykit import __version__
from agentplaykit.agents.human import human_problem, seats_human
from agentplaykit.core import load_schema
from agentplaykit.core.evaluator import eval_path
from agentplaykit.core.log import redact
from agentplaykit.experiments import FAILED, Cell, Experiment, execute, scenario_hash
from agentplaykit.registry import REGISTRY
from agentplaykit.scenario import Problem, ScenarioError, _load

PathLike = Union[str, Path]
SUITES = Path(__file__).parent / "suites"
SUITE_FILE = "suite.yaml"
LOCK = "suite.lock"
SUBMISSION = "submission.json"
SAMPLES = 1000  # BEN-006
BOOTSTRAP_SEED = 20261202
CONFIDENCE = 0.95
DIGITS = 6
SKIP_PARTS = ("__pycache__",)
LOCK_FIX = (
    "put the original files back, or raise `version` in suite.yaml and run "
    "agentplaykit bench lock <suite>"
)


class BenchError(ValueError):
    """Problems with a suite, a lock, an agent or a submission, each with its fix."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("\n".join(str(p) for p in problems))
        self.problems = list(problems)


def _fail(source: str, field: str, what: str, fix: str) -> BenchError:
    return BenchError([Problem(source, field, what, fix)])


@dataclasses.dataclass
class Task:
    id: str
    scenario: Path
    role: str
    opponents: Dict[str, Dict[str, Any]]
    seeds: List[int]
    metric: str
    baseline: Union[float, Dict[str, Any]]
    reference: Union[float, Dict[str, Any]]
    weight: float
    requires: List[str]
    tags: List[str] = dataclasses.field(default_factory=list)  # SPEC-032 WEB-012


@dataclasses.dataclass
class Suite:
    name: str
    version: str
    description: str
    path: Path  # suite.yaml
    tasks: List[Task]
    solver: Optional[Dict[str, Any]] = None  # played by the lock on every task (BEN-002)

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def key(self) -> str:
        return f"{self.name}-{self.version}"


# ---------------- agent references ----------------


def _resolve_use(use: str, base: Path, target: Optional[Path] = None) -> str:
    """A file reference (`x.py` or `x.py:Class`) relative to `base`, rewritten for a scenario in
    `target` (relative when possible, so the cell's hash is the same on every computer)."""
    if ".py" not in use:
        return use
    file, _, rest = use.partition(".py")
    path = Path(file + ".py")
    if not path.is_absolute():
        path = (base / path).resolve()
    if target is not None:
        try:
            rel = os.path.relpath(path, target)
            if not rel.startswith(".."):
                return rel.replace(os.sep, "/") + rest
        except ValueError:  # another drive on Windows
            pass
    return str(path) + rest


def agent_ref(value: Any, base: Path, target: Optional[Path] = None) -> Dict[str, Any]:
    """An agent reference as a scenario agent mapping without `id`."""
    ref = {"use": value} if isinstance(value, str) else dict(value)
    ref["use"] = _resolve_use(str(ref["use"]), base, target)
    return ref


def ref_label(value: Any) -> str:
    """How an anchor is shown: `fixed`, `scripted/random`, or the use with its config."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "fixed"
    ref = {"use": value} if isinstance(value, str) else dict(value)
    use = str(ref["use"])
    if ".py" in use:
        file, _, rest = use.partition(".py")
        use = Path(file).name + ".py" + rest
    extra = {k: v for k, v in ref.items() if k != "use" and v}
    if not extra:
        return use
    return use + " " + json.dumps(extra, sort_keys=True, separators=(",", ":"))


def parse_agent(text: str) -> Dict[str, Any]:
    """`--agent`: a reference (`scripted/random`, `bot.py:Bot`), an inline mapping
    (`{use: ollama, config: {model: qwen2.5:3b}}`), or a YAML or JSON file holding one."""
    source = "--agent"
    path = Path(text)
    value: Any
    base = Path.cwd()
    if path.suffix in (".yaml", ".yml", ".json") and path.is_file():
        try:
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
            raise _fail(str(path), "", f"cannot read it: {exc}", "fix the file") from exc
        source, base = str(path), path.parent.resolve()
    elif text.lstrip().startswith("{"):
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise _fail(source, "", f"not a valid mapping: {exc}", "check the braces") from exc
    else:
        value = text.strip()
    if isinstance(value, str) and value:
        return agent_ref(value, base)
    if not isinstance(value, dict) or not isinstance(value.get("use"), str):
        raise _fail(
            source,
            "use",
            "an agent needs `use`",
            'give a reference such as scripted/random, or {use: ollama, config: {model: "..."}}',
        )
    if "id" in value:
        raise _fail(source, "id", "the tested agent has no id", "remove id: the task sets it")
    return agent_ref(value, base)


def agent_name(ref: Dict[str, Any]) -> str:
    """A folder-safe name: the model when there is one, else the agent's use."""
    model = (ref.get("config") or {}).get("model")
    use = str(ref["use"])
    if ".py" in use:
        file, _, cls = use.partition(".py")
        use = Path(file).name + cls.replace(":", "-")
    raw = str(model) if model else use
    slug = re.sub(r"[^a-z0-9._-]+", "-", raw.lower()).strip("-.")
    return slug[:64].strip("-.") or "agent"


# ---------------- loading a suite (BEN-001) ----------------


def find_suite(target: PathLike) -> Path:
    """The suite.yaml for a built-in suite's name, a suite folder or a suite file (CLI-019)."""
    path = Path(target)
    if path.is_file():
        return path
    if path.is_dir() and (path / SUITE_FILE).is_file():
        return path / SUITE_FILE
    builtin = SUITES / str(target) / SUITE_FILE
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", str(target)) and builtin.is_file():
        return builtin
    names = ", ".join(builtin_suites()) or "none"
    raise _fail(
        str(target),
        "",
        "no suite with this name, folder or file",
        f"give a suite.yaml or its folder; built-in suites: {names}",
    )


def builtin_suites() -> List[str]:
    return sorted(p.parent.name for p in SUITES.glob(f"*/{SUITE_FILE}"))


def load_suite(target: PathLike) -> Suite:
    """Read and check a suite; raise BenchError listing every problem."""
    import jsonschema

    path = find_suite(target)
    source = str(path)
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise _fail(source, "", f"cannot read it: {exc}", "fix the YAML") from exc
    if not isinstance(doc, dict):
        raise _fail(source, "", "must be a YAML mapping", "see SPEC-020")
    schema = load_schema("suite.schema.json")
    problems = [
        Problem(
            source,
            ".".join(str(p) for p in err.absolute_path),
            err.message,
            "see specs/schemas/suite.schema.json",
        )
        for err in sorted(
            jsonschema.Draft202012Validator(schema).iter_errors(doc), key=lambda e: list(e.path)
        )
    ]
    if problems:
        raise BenchError(problems)
    folder = path.parent.resolve()
    tasks: List[Task] = []
    seen = set()
    for i, raw in enumerate(doc["tasks"]):
        where = f"tasks[{i}]"
        if raw["id"] in seen:
            problems.append(Problem(source, f"{where}.id", "task ids must be unique", "rename it"))
        seen.add(raw["id"])
        scenario = (folder / raw["scenario"]).resolve()
        try:
            base = yaml.safe_load(scenario.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
            problems.append(
                Problem(source, f"{where}.scenario", f"cannot read it: {exc}", "check the path")
            )
            continue
        slots = [
            str(a.get("id"))
            for a in (base.get("agents") if isinstance(base, dict) else None) or []
            if isinstance(a, dict)
        ]
        if raw["role"] not in slots:
            problems.append(
                Problem(
                    source,
                    f"{where}.role",
                    f"{raw['scenario']} has no agent {raw['role']!r}",
                    f"use one of: {', '.join(slots) or 'none'}",
                )
            )
        for slot in raw.get("opponents") or {}:
            if slot not in slots or slot == raw["role"]:
                problems.append(
                    Problem(
                        source,
                        f"{where}.opponents.{slot}",
                        f"{slot!r} is not another agent slot of {raw['scenario']}",
                        f"use one of: {', '.join(s for s in slots if s != raw['role'])}",
                    )
                )
        world = base.get("world") if isinstance(base, dict) else None
        if isinstance(world, dict) and world.get("use") == "http":  # SPEC-034 HTW-018
            wconf = world.get("config") or {}
            if "url" in wconf:
                problems.append(
                    Problem(
                        source,
                        f"{where}.scenario",
                        f"{raw['scenario']} uses a world server by url, whose version a suite "
                        "cannot check",
                        "use image (pinned) or start with files inside the suite folder",
                    )
                )
            elif "start" in wconf:
                files = [(scenario.parent / f).resolve() for f in wconf.get("files") or []]
                inside = [f for f in files if folder.resolve() in f.parents]
                if not files or len(inside) != len(files):
                    problems.append(
                        Problem(
                            source,
                            f"{where}.scenario",
                            f"{raw['scenario']} starts a world server whose files are not all "
                            "listed inside the suite folder",
                            "list the server's files in world.config.files, inside the suite",
                        )
                    )

        tasks.append(
            Task(
                id=raw["id"],
                scenario=scenario,
                role=raw["role"],
                opponents={
                    k: agent_ref(v, folder, scenario.parent)
                    for k, v in (raw.get("opponents") or {}).items()
                },
                seeds=[int(s) for s in raw["seeds"]],
                metric=raw["metric"],
                baseline=_anchor(raw["baseline"], folder, scenario.parent),
                reference=_anchor(raw["reference"], folder, scenario.parent),
                weight=float(raw.get("weight", 1)),
                requires=list(raw.get("requires") or []),
                tags=[str(t) for t in raw.get("tags") or []],
            )
        )
    if problems:
        raise BenchError(problems)
    solver = agent_ref(doc["solver"], folder) if "solver" in doc else None
    return Suite(doc["suite"], doc["version"], doc["description"], path.resolve(), tasks, solver)


def _anchor(value: Any, folder: Path, target: Path) -> Union[float, Dict[str, Any]]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return agent_ref(value, folder, target)


def task_cell(task: Task, tested: Dict[str, Any]) -> Cell:
    """The generated scenario of one task with `tested` in the task's role (BEN-004)."""
    base = yaml.safe_load(task.scenario.read_text(encoding="utf-8"))
    tested = dict(tested)  # a file inside the suite is written relative to the scenario
    tested["use"] = _resolve_use(str(tested["use"]), task.scenario.parent, task.scenario.parent)
    gen = json.loads(json.dumps(base))
    gen.pop("log", None)
    gen.pop("tournament", None)
    for i, agent in enumerate(gen["agents"]):
        aid = str(agent.get("id"))
        if aid == task.role:
            gen["agents"][i] = {"id": aid, **tested}
        elif aid in task.opponents:
            gen["agents"][i] = {"id": aid, **task.opponents[aid]}
    text = yaml.safe_dump(gen, sort_keys=True, allow_unicode=True)
    sha = scenario_hash(text, task.scenario, gen)
    return Cell(
        id=f"{task.id}-{sha[:8]}",
        label=task.id,
        scenario=task.scenario,
        doc=gen,
        text=text,
        sha256=sha,
        vary={},
        seating=None,
        seeds=list(task.seeds),
    )


def check_cells(suite: Suite, tested: Dict[str, Any]) -> List[Problem]:
    """Every problem in the generated scenarios, without running anything."""
    if seats_human(tested):  # SPEC-027 HUM-014
        return [human_problem("--agent", "use", "a benchmark run")]
    problems = []
    for task in suite.tasks:
        cell = task_cell(task, tested)
        try:
            _load(cell.text, f"{task.scenario} [{task.id}]", task.scenario.parent, None)
        except ScenarioError as exc:
            for p in exc.problems:
                problems.append(
                    Problem(str(suite.path), f"task {task.id}: {p.field}", p.what, p.fix)
                )
    return problems


def requirement_missing(name: str) -> Optional[str]:
    """Why a task's requirement is not met here, or None when it is."""
    if name == "docker":
        from agentplaykit.envs.container import ContainerError, find_runtime

        try:
            runtime = find_runtime("auto")
        except ContainerError:
            return "needs Docker or Podman, and neither is installed"
        ok, info = runtime.running()
        return None if ok else f"needs {runtime.name} running ({info})"
    if name == "gpu":
        try:
            import torch  # type: ignore[import-not-found,unused-ignore]
        except ImportError:
            return "needs a GPU, and PyTorch is not installed"
        return None if torch.cuda.is_available() else "needs a GPU, and none is available"
    return f"needs {name}, which AgentPlay cannot check"


# ---------------- the lock (BEN-002, BEN-003) ----------------


def suite_files(folder: Path) -> Dict[str, str]:
    """The sha256 of every file in a suite folder, except the lock and caches."""
    files = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if not path.is_file() or rel.as_posix() == LOCK:
            continue
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.suffix == ".pyc":
            continue
        # Line endings are normalised, so a Windows checkout hashes the same
        data = path.read_bytes().replace(b"\r\n", b"\n")
        files[rel.as_posix()] = hashlib.sha256(data).hexdigest()
    return files


def files_sha(files: Dict[str, str]) -> str:
    text = "".join(f"{name}\0{sha}\n" for name, sha in sorted(files.items()))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def task_worlds(suite: Suite) -> Dict[str, str]:
    """Each task's world as `name version`. Loads the world's code, as playing would."""
    out = {}
    for task in suite.tasks:
        scenario = _load(
            task.scenario.read_text(encoding="utf-8"),
            str(task.scenario),
            task.scenario.parent,
            None,
        )
        assert scenario.world.entry is not None
        cls = REGISTRY.load(scenario.world.entry)
        out[task.id] = f"{getattr(cls, 'name', '?')} {getattr(cls, 'version', '?')}"
    return out


def task_recipes(suite: Suite) -> Dict[str, str]:
    """Each task's container image recipe hash, for worlds that build their image (WEB-010)."""
    out = {}
    for task in suite.tasks:
        scenario = _load(
            task.scenario.read_text(encoding="utf-8"),
            str(task.scenario),
            task.scenario.parent,
            None,
        )
        assert scenario.world.entry is not None
        cls = REGISTRY.load(scenario.world.entry)
        recipe = getattr(cls, "image_recipe", None)
        if callable(recipe):
            text = recipe(dict(scenario.world.config or {}))
            if text:
                out[task.id] = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
    return out


def site_hash(end: Dict[str, Any]) -> Optional[str]:
    """The site hash a world reported in its run_end (SPEC-031 BRW-025), or None.

    One hash when every container built the same site, as they must from one seed."""
    sites = ((end.get("outcome") or {}).get("browser") or {}).get("sites")
    if not isinstance(sites, dict) or not sites:
        return None
    values = sorted({str(v) for v in sites.values()})
    return values[0] if len(values) == 1 else "|".join(values)


def _quiet(_: str) -> None:
    return None


def measure(
    suite: Suite,
    task: Task,
    agent: Dict[str, Any],
    folder: Path,
    workers: int = 1,
    echo: Callable[[str], None] = _quiet,
) -> Tuple[float, List[Dict[str, Any]]]:
    """Play `agent` on a task's seeds into `folder`; return its raw score and the run records."""
    cell = task_cell(task, agent)
    exp = Experiment(f"{suite.key}-{task.id}", suite.path, "", {}, [cell], None, 2)
    execute(exp, folder, workers, echo=echo)
    runs, problems = task_runs(task, cell, folder)
    if problems:
        raise _fail(
            str(suite.path),
            f"task {task.id}",
            f"{ref_label(agent)} could not finish the task: {problems[0]}",
            "fix the agent or the task, then lock again",
        )
    return _mean([r["value"] for r in runs]), runs


def lock_suite(
    target: PathLike, workers: int = 1, echo: Callable[[str], None] = print
) -> Dict[str, Any]:
    """Hash a suite and measure its agent anchors; write and return `suite.lock` (BEN-002)."""
    suite = load_suite(target)
    problems = check_cells(suite, {"use": "scripted/random"})
    if problems:
        raise BenchError(problems)
    files = suite_files(suite.folder)
    anchors: Dict[str, Dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="agentplay-lock-") as tmp:
        for task in suite.tasks:
            values: Dict[str, Dict[str, Any]] = {}
            for side in ("baseline", "reference"):
                value = getattr(task, side)
                if isinstance(value, float):
                    values[side] = {"value": value, "from": "fixed"}
                    continue
                missing = [m for r in task.requires if (m := requirement_missing(r))]
                if missing:
                    raise _fail(
                        str(suite.path),
                        f"task {task.id}.{side}",
                        f"cannot measure {ref_label(value)}: the task {missing[0]}",
                        f"lock on a computer that has it, or use a fixed {side} number",
                    )
                echo(f"measuring {task.id} {side}: {ref_label(value)}")
                raw, _ = measure(suite, task, value, Path(tmp) / task.id / side, workers)
                values[side] = {"value": round(raw, DIGITS), "from": ref_label(value)}
            if values["baseline"]["value"] == values["reference"]["value"]:
                raise _fail(
                    str(suite.path),
                    f"task {task.id}",
                    f"the baseline and the reference both score {values['baseline']['value']}, "
                    "so the task cannot tell agents apart (BEN-005)",
                    "use a stronger reference, a weaker baseline, or more seeds",
                )
            anchors[task.id] = values
        sites: Dict[str, Dict[str, str]] = {}
        if suite.solver is not None:  # BEN-002, WEB-007
            for task in suite.tasks:
                missing = [m for r in task.requires if (m := requirement_missing(r))]
                if missing:
                    raise _fail(
                        str(suite.path),
                        f"task {task.id}",
                        f"cannot play the solver {ref_label(suite.solver)}: the task {missing[0]}",
                        "lock on a computer that has it",
                    )
                echo(f"playing the solver on {task.id}: {ref_label(suite.solver)}")
                folder = Path(tmp) / task.id / "solver"
                raw, runs = measure(suite, task, suite.solver, folder, workers)
                target = anchors[task.id]["reference"]["value"]
                short = [r["seed"] for r in runs if r["value"] < target]
                if short:
                    raise _fail(
                        str(suite.path),
                        f"task {task.id}",
                        f"the solver {ref_label(suite.solver)} scores {round(raw, DIGITS)}, below "
                        f"the reference {target}, on seeds {short}",
                        "fix the task or the solver, then lock again (WEB-007)",
                    )
                hashes = {}
                for r in runs:
                    end = _read_events(folder / r["log"])[-1]
                    h = site_hash(end)
                    if h:
                        hashes[str(r["seed"])] = h
                if hashes:
                    sites[task.id] = hashes
    recipes = task_recipes(suite)
    lock: Dict[str, Any] = {
        "lock_version": 1,
        "suite": suite.name,
        "version": suite.version,
        "sha256": files_sha(files),
        "files": files,
        "worlds": task_worlds(suite),
        "anchors": anchors,
        "agentplaykit": __version__,
    }
    if recipes:
        lock["recipes"] = recipes
    if suite.solver is not None:
        lock["solver"] = ref_label(suite.solver)
    if sites:
        lock["sites"] = sites
    path = suite.folder / LOCK
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    echo(f"locked {suite.name} {suite.version} ({lock['sha256'][:12]}) -> {path}")
    return lock


def read_lock(suite: Suite) -> Dict[str, Any]:
    """The suite's lock, checked against its files and worlds (BEN-002)."""
    path = suite.folder / LOCK
    source = str(suite.path)
    try:
        lock: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise _fail(
            source,
            "",
            f"suite {suite.name} has no {LOCK}",
            f"run agentplaykit bench lock {suite.folder}",
        ) from None
    except (OSError, ValueError) as exc:
        raise _fail(str(path), "", f"cannot read it: {exc}", "lock the suite again") from exc
    if lock.get("suite") != suite.name or lock.get("version") != suite.version:
        raise _fail(
            str(path),
            "",
            f"the lock is for {lock.get('suite')} {lock.get('version')}, "
            f"not {suite.name} {suite.version}",
            f"run agentplaykit bench lock {suite.folder}",
        )
    files = suite_files(suite.folder)
    locked: Dict[str, str] = lock.get("files") or {}
    changed = sorted(
        [f"{n} (changed)" for n in files if n in locked and files[n] != locked[n]]
        + [f"{n} (new)" for n in files if n not in locked]
        + [f"{n} (removed)" for n in locked if n not in files]
    )
    if changed:
        raise _fail(
            source,
            "",
            f"the files of {suite.name} {suite.version} no longer match {LOCK}: "
            f"{', '.join(changed)}; a changed suite needs a new version (BEN-003)",
            LOCK_FIX,
        )
    worlds = task_worlds(suite)
    moved = [
        f"{t}: {worlds[t]} (locked: {lock.get('worlds', {}).get(t)})"
        for t in worlds
        if worlds[t] != (lock.get("worlds") or {}).get(t)
    ]
    if moved:
        raise _fail(
            source,
            "",
            f"a world changed since {suite.name} {suite.version} was locked: {'; '.join(moved)}; "
            "a changed world needs a new suite version (BEN-003)",
            LOCK_FIX,
        )
    recipes = task_recipes(suite)
    locked_recipes = lock.get("recipes") or {}
    rebuilt = sorted(
        t for t in set(recipes) | set(locked_recipes) if recipes.get(t) != locked_recipes.get(t)
    )
    if rebuilt:
        raise _fail(
            source,
            "",
            f"the container image of {', '.join(rebuilt)} is built differently since "
            f"{suite.name} {suite.version} was locked; a changed image needs a new suite "
            "version (WEB-010)",
            LOCK_FIX,
        )
    return lock


# ---------------- scoring (BEN-005, BEN-006) ----------------


def _read_events(path: Path) -> List[Dict[str, Any]]:
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def _read_evals(log: Path) -> List[Dict[str, Any]]:
    path = eval_path(log)
    if not path.is_file():
        return []
    results = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


def run_value(metric: str, role: str, end: Dict[str, Any], evals: List[Dict[str, Any]]) -> float:
    """One run's value for a metric (BEN-005)."""
    if metric == "win_rate":
        winners = (end.get("outcome") or {}).get("winners") or []
        return 1.0 if role in winners else 0.0
    if metric == "pass_rate":
        verdicts = [r["passed"] for r in evals if isinstance(r.get("passed"), bool)]
        return 1.0 if verdicts and all(verdicts) else 0.0
    name, _, field = metric[len("evaluator:") :].partition(".")
    for result in evals:
        if result.get("name") != name:
            continue
        value = (
            result.get(field)
            if field in ("score", "passed")
            else (result.get("details") or {}).get(field)
        )
        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if isinstance(value, (int, float)) and math.isfinite(value):
            return float(value)
        return 0.0
    return 0.0


def _sha(path: Path) -> Optional[str]:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def task_runs(
    task: Task, cell: Cell, folder: Path, records: Optional[Dict[str, Dict[str, Any]]] = None
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The scored runs of a task, and why any run cannot be scored (failed or not played).
    `records` are the manifest's runs by log path: a run that failed before writing its log
    is known only there."""
    runs, problems = [], []
    name = cell.doc.get("name", "run")
    for seed in task.seeds:
        log = folder / cell.id / f"{name}-{seed}.jsonl"
        try:
            events = _read_events(log)
        except (OSError, ValueError):
            events = []
        end = events[-1] if events and events[-1].get("type") == "run_end" else None
        if end is None or events[0].get("scenario_sha256") != cell.sha256:
            record = (records or {}).get(log.relative_to(folder).as_posix()) or {}
            if record.get("state") == "failed":
                what = (record.get("problem") or {}).get("what") or record.get("error")
                problems.append(f"seed {seed} failed: {what or record.get('reason')}")
            else:
                problems.append(f"seed {seed} was not played")
            continue
        if end.get("reason") in FAILED:
            what = (end.get("explanation") or {}).get("what") or end.get("error") or end["reason"]
            code = (end.get("explanation") or {}).get("code")
            problems.append(f"seed {seed} failed: {what}" + (f" [{code}]" if code else ""))
            continue
        runs.append(
            {
                "seed": seed,
                "log": log.relative_to(folder).as_posix(),
                "log_sha256": _sha(log),
                "eval_sha256": _sha(eval_path(log)),
                "value": run_value(task.metric, task.role, end, _read_evals(log)),
                "reason": end.get("reason"),
            }
        )
        site = site_hash(end)
        if site:
            runs[-1]["site_sha256"] = site
    return runs, problems


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _interval(value: float, samples: List[float]) -> Dict[str, float]:
    ordered = sorted(samples)
    n = len(ordered)
    tail = (1 - CONFIDENCE) / 2
    low = ordered[int(math.floor(tail * n))]
    high = ordered[max(0, int(math.ceil((1 - tail) * n)) - 1)]
    return {
        "value": round(value, DIGITS),
        "low": round(min(low, value), DIGITS),
        "high": round(max(high, value), DIGITS),
    }


def score(
    tasks: List[Dict[str, Any]],
    samples: int = SAMPLES,
    seed: int = BOOTSTRAP_SEED,
    tags: Optional[Dict[str, Optional[Dict[str, float]]]] = None,
) -> Optional[Dict[str, float]]:
    """Fill `raw` and `normalised` of every scored task; return the combined score, or None
    when any task was skipped (BEN-005 to BEN-007). Uses only `random()`, in a fixed order, so
    the intervals are the same on every Python version and platform.

    `tags`, when given, is filled with a score per task tag from the same samples (WEB-012):
    None for a tag with a skipped task."""
    scored = [t for t in tasks if t["state"] == "scored"]
    rng = random.Random(seed)
    raw_s: List[List[float]] = [[] for _ in scored]
    norm_s: List[List[float]] = [[] for _ in scored]
    combined: List[float] = []
    weights = sum(t["weight"] for t in scored)
    for _ in range(samples):
        total = 0.0
        for i, t in enumerate(scored):
            values = [r["value"] for r in t["runs"]]
            n = len(values)
            mean = sum(values[int(rng.random() * n)] for _ in range(n)) / n
            b, r = t["baseline"]["value"], t["reference"]["value"]
            norm = (mean - b) / (r - b)
            raw_s[i].append(mean)
            norm_s[i].append(norm)
            total += t["weight"] * norm
        if scored:
            combined.append(total / weights)
    point = 0.0
    norms: List[float] = []
    for i, t in enumerate(scored):
        raw = _mean([r["value"] for r in t["runs"]])
        b, r = t["baseline"]["value"], t["reference"]["value"]
        norm = (raw - b) / (r - b)
        norms.append(norm)
        t["raw"] = _interval(raw, raw_s[i])
        t["normalised"] = _interval(norm, norm_s[i])
        point += t["weight"] * norm
    for t in tasks:
        if t["state"] != "scored":
            t["raw"] = t["normalised"] = None
    if tags is not None:
        names: List[str] = []
        for t in tasks:
            names += [g for g in t.get("tags") or [] if g not in names]
        for name in sorted(names):
            members = [t for t in tasks if name in (t.get("tags") or [])]
            if any(t["state"] != "scored" for t in members):
                tags[name] = None
                continue
            index = [scored.index(t) for t in members]
            w = sum(scored[i]["weight"] for i in index)
            draws = [
                sum(scored[i]["weight"] * norm_s[i][k] for i in index) / w for k in range(samples)
            ]
            tags[name] = _interval(sum(scored[i]["weight"] * norms[i] for i in index) / w, draws)
    if not scored or len(scored) < len(tasks):
        return None
    return _interval(point / weights, combined)


# ---------------- running a suite (BEN-004, BEN-007) ----------------


LIMITS = ("step_limit", "time_limit", "budget_exceeded")


def _activity(
    folder: Path, tasks: List[Dict[str, Any]]
) -> Tuple[int, int, List[Dict[str, Optional[str]]]]:
    """The tested agent's actions, the runs that ended at a limit, and the distinct browsers
    the runs used (WEB-010, WEB-013)."""
    actions, limited = 0, 0
    browsers: List[Dict[str, Optional[str]]] = []
    for t in tasks:
        for run in t["runs"]:
            try:
                events = _read_events(folder / run["log"])
            except (OSError, ValueError):
                continue
            actions += sum(
                1 for e in events if e.get("type") == "action" and e.get("agent") == t["role"]
            )
            end = events[-1] if events and events[-1].get("type") == "run_end" else {}
            if end.get("reason") in LIMITS:
                limited += 1
            info = ((end.get("outcome") or {}).get("browser")) or None
            if isinstance(info, dict):
                b = {"version": info.get("version"), "digest": info.get("digest")}
                if b not in browsers:
                    browsers.append(b)
    return actions, limited, browsers


def _served(folder: Path, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The distinct model containers that served the tested agent (SPEC-033 SRV-016)."""
    found: List[Dict[str, Any]] = []
    for t in tasks:
        for run in t["runs"]:
            try:
                events = _read_events(folder / run["log"])
            except (OSError, ValueError):
                continue
            start = events[0] if events and events[0].get("type") == "run_start" else {}
            for a in start.get("agents") or []:
                info = a.get("serving") if a.get("id") == t["role"] else None
                if isinstance(info, dict):
                    keep = {k: v for k, v in info.items() if k != "start_s"}
                    if keep not in found:
                        found.append(keep)
    return found


def _usage(folder: Path, logs: List[str]) -> Tuple[float, int]:
    cost, tokens = 0.0, 0
    for rel in logs:
        try:
            events = _read_events(folder / rel)
        except (OSError, ValueError):
            continue
        for event in events:
            if event.get("type") == "usage":
                tokens += int(event.get("input_tokens") or 0) + int(event.get("output_tokens") or 0)
            if event.get("type") == "run_end":
                cost += float(event.get("total_cost_usd") or 0.0)
    return round(cost, 10), tokens


def run_bench(
    target: PathLike,
    agent: Dict[str, Any],
    *,
    name: Optional[str] = None,
    out: PathLike = "runs",
    workers: int = 1,
    budget: Optional[float] = None,
    echo: Callable[[str], None] = print,
) -> Tuple[Dict[str, Any], Path]:
    """Run every task of a suite for one agent; write and return `submission.json` (BEN-004)."""
    suite = load_suite(target)
    lock = read_lock(suite)
    problems = check_cells(suite, agent)
    if problems:
        raise BenchError(problems)
    label = name or agent_name(agent)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", label):
        raise _fail("--name", "", f"{label!r} cannot be a folder name", "use a-z, 0-9, ., _ or -")
    folder = Path(out) / suite.key / label
    missing: Dict[str, str] = {}  # task id -> why its requirement is not met (BEN-007)
    for task in suite.tasks:
        unmet = [m for r in task.requires if (m := requirement_missing(r))]
        if unmet:
            missing[task.id] = unmet[0]
    cells = {t.id: task_cell(t, agent) for t in suite.tasks}
    playable = [cells[t.id] for t in suite.tasks if t.id not in missing]
    for task_id, why in missing.items():
        echo(f"skipping {task_id}: it {why}")
    exp = Experiment(
        suite.key, suite.path, lock["sha256"], {}, playable, budget, 2, f"{suite.name}/{SUITE_FILE}"
    )
    manifest = execute(exp, folder, workers, echo=echo)
    records = {str(r["log"]): r for r in manifest["runs"]}

    tasks: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for task in suite.tasks:
        anchors = lock["anchors"][task.id]
        entry: Dict[str, Any] = {
            "id": task.id,
            "role": task.role,
            "metric": task.metric,
            "weight": task.weight,
            "baseline": anchors["baseline"],
            "reference": anchors["reference"],
            "state": "scored",
            "runs": [],
        }
        if task.tags:
            entry["tags"] = list(task.tags)
        if task.id in missing:
            reason = f"it {missing[task.id]}"
        else:
            runs, problems_ = task_runs(task, cells[task.id], folder, records)
            entry["runs"] = runs
            reason = "; ".join(problems_[:3]) + (" ..." if len(problems_) > 3 else "")
            if problems_ and all(p.endswith("not played") for p in problems_) and budget:
                reason = f"the budget of ${budget:.2f} was reached: {reason}"
        if reason:
            entry["state"] = "skipped"
            entry["reason"] = reason
            skipped.append({"task": task.id, "reason": reason})
        tasks.append(entry)
    tag_scores: Dict[str, Optional[Dict[str, float]]] = {}
    combined = score(tasks, tags=tag_scores)
    logs = [r["log"] for t in tasks for r in t["runs"]]
    cost, tokens = _usage(folder, logs)
    actions, limited, browsers = _activity(folder, tasks)
    secrets = [
        os.environ[env]
        for env in [(agent.get("config") or {}).get("api_key_env")]
        if isinstance(env, str) and os.environ.get(env)
    ]
    submission = {
        "submission_version": 1,
        "suite": {"name": suite.name, "version": suite.version, "sha256": lock["sha256"]},
        "agent": {
            "name": label,
            "spec": redact(_portable(agent), secrets),
            "model_revisions": list(manifest.get("model_revisions") or []),
            **({"serving": served} if (served := _served(folder, tasks)) else {}),
        },
        "created": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "versions": {
            "agentplaykit": __version__,
            "python": platform.python_version(),
            "platform": sys.platform,
        },
        "bootstrap": {"samples": SAMPLES, "seed": BOOTSTRAP_SEED, "confidence": CONFIDENCE},
        "tasks": tasks,
        "partial": bool(skipped),
        "skipped": skipped,
        "score": combined,
        "cost_usd": cost,
        "tokens": tokens,
        "actions": actions,
        "limit_runs": limited,
    }
    if tag_scores:
        submission["tags"] = tag_scores
    if browsers:
        submission["environment"] = {"browser": browsers}
    path = folder / SUBMISSION
    path.write_text(json.dumps(submission, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return submission, path


def _portable(agent: Dict[str, Any]) -> Dict[str, Any]:
    """The agent as recorded: a file reference keeps only its file name, not a local path."""
    spec: Dict[str, Any] = json.loads(json.dumps(agent, default=str))
    use = str(spec.get("use", ""))
    if ".py" in use:
        file, _, rest = use.partition(".py")
        spec["use"] = Path(file).name + ".py" + rest
    return spec


def _fmt(iv: Optional[Dict[str, float]]) -> str:
    if iv is None:
        return "—"
    return f"{iv['value']:.2f} ({iv['low']:.2f} to {iv['high']:.2f})"


def format_submission(sub: Dict[str, Any], path: Optional[Path] = None) -> str:
    head = f"{sub['suite']['name']} {sub['suite']['version']} · {sub['agent']['name']}: "
    if sub["score"] is not None:
        head += f"score {_fmt(sub['score'])}"
    else:
        n = len(sub["skipped"])
        head += f"partial, no combined score ({n} task{'s' if n != 1 else ''} skipped)"
    lines = [head]
    width = max(len(t["id"]) for t in sub["tasks"])
    for t in sub["tasks"]:
        if t["state"] == "scored":
            note = ""
            v = t["normalised"]["value"]
            if v < 0:
                note = "  below the baseline"
            elif v > 1:
                note = "  above the reference"
            lines.append(
                f"  {t['id']:<{width}}  {_fmt(t['normalised'])}  raw {t['raw']['value']:.2f}{note}"
            )
        else:
            lines.append(f"  {t['id']:<{width}}  skipped: {t.get('reason', '')}")
    if sub.get("tags"):
        lines.append(
            "  by tag: "
            + "   ".join(
                f"{name} {v['value']:.2f}" if v else f"{name} —" for name, v in sub["tags"].items()
            )
        )
    lines.append(f"cost ${sub['cost_usd']:.4f}, {sub['tokens']} tokens")
    if "actions" in sub:
        lines.append(f"{sub['actions']} actions, {sub.get('limit_runs', 0)} runs ended at a limit")
    if path is not None:
        lines.append(f"-> {path}")
    return "\n".join(lines)


# ---------------- verifying (BEN-008) ----------------


def read_submission(path: PathLike) -> Tuple[Dict[str, Any], Path]:
    p = Path(path)
    if p.is_dir():
        p = p / SUBMISSION
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _fail(str(p), "", f"cannot read it: {exc}", "give a submission.json") from exc
    if not isinstance(data, dict):
        raise _fail(str(p), "", "not a submission", "give a submission.json")
    return data, p


def _locked_sites(sub: Dict[str, Any], suite: Optional[PathLike]) -> Optional[Dict[str, Any]]:
    """The site hashes the suite's lock recorded (WEB-011), from `suite` or the built-in suite
    of the submission's name; None when no lock for that exact suite version is found."""
    name = str(sub["suite"]["name"])
    target: Optional[PathLike] = suite
    if target is None:
        if name not in builtin_suites():
            return None
        target = name
    try:
        found = load_suite(target)
        lock = json.loads((found.folder / LOCK).read_text(encoding="utf-8"))
    except (BenchError, OSError, ValueError):
        return None
    if lock.get("sha256") != sub["suite"]["sha256"]:
        return None
    return dict(lock.get("sites") or {})


def verify(path: PathLike, suite: Optional[PathLike] = None) -> List[str]:
    """Every difference between a submission and its logs; empty when it checks out.

    `suite` names the suite folder when it is not built in, so site hashes can be checked
    against its lock (WEB-011)."""
    import jsonschema

    sub, file = read_submission(path)
    folder = file.parent
    schema = load_schema("submission.schema.json")
    errors = [
        f"{'.'.join(str(p) for p in e.absolute_path) or 'submission'}: {e.message}"
        for e in jsonschema.Draft202012Validator(schema).iter_errors(sub)
    ]
    if errors:
        return errors
    problems: List[str] = []
    tasks = json.loads(json.dumps(sub["tasks"]))
    locked = _locked_sites(sub, suite)
    for t in tasks:
        for r in t["runs"]:
            log = folder / r["log"]
            if Path(r["log"]).is_absolute() or ".." in Path(r["log"]).parts:
                problems.append(f"{t['id']} seed {r['seed']}: the log path must stay in the folder")
                continue
            if not log.is_file():
                problems.append(f"{t['id']} seed {r['seed']}: {r['log']} is missing")
                continue
            if _sha(log) != r["log_sha256"]:
                problems.append(f"{t['id']} seed {r['seed']}: {r['log']} does not match its hash")
                continue
            if _sha(eval_path(log)) != r["eval_sha256"]:
                problems.append(
                    f"{t['id']} seed {r['seed']}: {eval_path(log).name} does not match its hash"
                )
                continue
            events = _read_events(log)
            end = events[-1] if events and events[-1].get("type") == "run_end" else {}
            value = run_value(t["metric"], t["role"], end, _read_evals(log))
            if value != r["value"]:
                problems.append(f"{t['id']} seed {r['seed']}: value {r['value']}, logs say {value}")
            r["value"] = value
            site = site_hash(end)
            if site != r.get("site_sha256"):
                problems.append(f"{t['id']} seed {r['seed']}: site hash differs from the log")
            want = (locked or {}).get(t["id"], {}).get(str(r["seed"]))
            if site and locked is None:
                problems.append(
                    f"{t['id']} seed {r['seed']}: cannot check the site, the suite's lock was "
                    "not found (give the suite folder)"
                )
            elif want and site != want:
                problems.append(
                    f"{t['id']} seed {r['seed']}: the site differs from the locked suite's "
                    "(a changed site, WEB-011)"
                )
    tag_scores: Dict[str, Optional[Dict[str, float]]] = {}
    combined = score(tasks, sub["bootstrap"]["samples"], sub["bootstrap"]["seed"], tag_scores)
    if (tag_scores or None) != sub.get("tags"):
        problems.append(f"tag scores {sub.get('tags')}, logs say {tag_scores or None}")
    for mine, theirs in zip(tasks, sub["tasks"]):
        for key in ("raw", "normalised"):
            if mine[key] != theirs[key]:
                problems.append(f"{mine['id']}: {key} {theirs[key]}, logs say {mine[key]}")
    if combined != sub["score"]:
        problems.append(f"score {sub['score']}, logs say {combined}")
    skipped = [t["id"] for t in tasks if t["state"] == "skipped"]
    if sub["partial"] != bool(skipped) or [s["task"] for s in sub["skipped"]] != skipped:
        problems.append("partial and skipped do not match the skipped tasks")
    cost, tokens = _usage(folder, [r["log"] for t in tasks for r in t["runs"]])
    if abs(cost - float(sub["cost_usd"])) > 1e-9 or tokens != sub["tokens"]:
        problems.append(
            f"cost ${sub['cost_usd']} and {sub['tokens']} tokens, logs say ${cost} and {tokens}"
        )
    if "actions" in sub:  # submissions before 0.22 do not have these
        actions, limited, browsers = _activity(folder, tasks)
        if actions != sub["actions"] or limited != sub.get("limit_runs"):
            problems.append(
                f"{sub['actions']} actions and {sub.get('limit_runs')} runs at a limit, logs say "
                f"{actions} and {limited}"
            )
        if browsers != (sub.get("environment") or {}).get("browser", []):
            problems.append("the browsers recorded do not match the logs")
    return problems


# ---------------- leaderboards (BEN-011, BEN-012) ----------------


def _overlap(a: Dict[str, float], b: Dict[str, float]) -> bool:
    return a["low"] <= b["high"] and b["low"] <= a["high"]


def board_data(paths: Sequence[PathLike]) -> Tuple[Dict[str, Any], List[Tuple[Path, str, str]]]:
    """board.json data and the replay pages to write: (log, page path, title)."""
    groups: Dict[Tuple[str, str, str], List[Tuple[Dict[str, Any], Path]]] = {}
    for p in paths:
        sub, file = read_submission(p)
        try:
            key = (sub["suite"]["name"], sub["suite"]["version"], sub["suite"]["sha256"])
        except (KeyError, TypeError) as exc:
            raise _fail(str(file), "suite", "not a submission", "give a submission.json") from exc
        groups.setdefault(key, []).append((sub, file))
    pages: List[Tuple[Path, str, str]] = []
    used: Dict[str, int] = {}
    out_groups = []
    for (name, version, sha), subs in sorted(groups.items()):
        ranked = sorted(
            [s for s in subs if s[0]["score"] is not None],
            key=lambda s: (-s[0]["score"]["value"], s[0]["agent"]["name"]),
        )
        partial = sorted(
            [s for s in subs if s[0]["score"] is None], key=lambda s: s[0]["agent"]["name"]
        )
        task_ids: List[str] = []
        tag_names: List[str] = []
        for sub, _ in subs:
            for t in sub["tasks"]:
                if t["id"] not in task_ids:
                    task_ids.append(t["id"])
            for name in sub.get("tags") or {}:
                if name not in tag_names:
                    tag_names.append(name)
        entries = []
        for rank, (sub, file) in enumerate(ranked + partial, start=1):
            folder_name = sub["agent"]["name"]
            n = used.get(folder_name, 0)
            used[folder_name] = n + 1
            slot = folder_name if n == 0 else f"{folder_name}-{n + 1}"
            tasks = {}
            for t in sub["tasks"]:
                runs = []
                for r in t["runs"]:
                    page = f"replays/{slot}/{t['id']}-{r['seed']}.html"
                    pages.append((file.parent / r["log"], page, f"{t['id']} seed {r['seed']}"))
                    runs.append({"seed": r["seed"], "value": r["value"], "page": page})
                tasks[t["id"]] = {
                    "normalised": t["normalised"],
                    "raw": t["raw"],
                    "state": t["state"],
                    "reason": t.get("reason"),
                    "runs": runs,
                }
            entries.append(
                {
                    "rank": rank if sub["score"] is not None else None,
                    "agent": sub["agent"]["name"],
                    "spec": sub["agent"]["spec"],
                    "score": sub["score"],
                    "partial": sub["partial"],
                    "skipped": sub["skipped"],
                    "tasks": tasks,
                    "cost_usd": sub["cost_usd"],
                    "tokens": sub["tokens"],
                    "model_revisions": sub["agent"]["model_revisions"],
                    "created": sub["created"],
                    "close_to_next": False,
                    "tags": sub.get("tags") or {},
                    "actions": sub.get("actions"),
                    "limit_runs": sub.get("limit_runs"),
                    "browsers": (sub.get("environment") or {}).get("browser", []),
                    "serving": sub["agent"].get("serving", []),
                }
            )
        notes = []
        scored = [e for e in entries if e["score"] is not None]
        for upper, lower in zip(scored, scored[1:]):
            if _overlap(upper["score"], lower["score"]):
                upper["close_to_next"] = True
                notes.append(
                    f"{upper['agent']} and {lower['agent']}: intervals overlap, "
                    "not clearly different"
                )
        out_groups.append(
            {
                "suite": name,
                "version": version,
                "sha256": sha,
                "tasks": task_ids,
                "tags": sorted(tag_names),
                "entries": entries,
                "notes": notes,
            }
        )
    return {"board_version": 1, "groups": out_groups}, pages


def write_board(paths: Sequence[PathLike], out: PathLike) -> Path:
    """Write board.json, board.html and a replay page for every run (BEN-011, BEN-012)."""
    from agentplaykit.viewer import render, write_run_page

    if not paths:
        raise _fail("bench board", "", "no submissions given", "give submission.json files")
    board, pages = board_data(paths)
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    for log, page, _ in pages:
        target = folder / page
        target.parent.mkdir(parents=True, exist_ok=True)
        write_run_page(log, target)
    (folder / "board.json").write_text(
        json.dumps(board, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    names = ", ".join(sorted({f"{g['suite']} {g['version']}" for g in board["groups"]}))
    with (folder / "board.html").open("w", encoding="utf-8", newline="\n") as f:
        f.write(render(f"{names} · leaderboard · AgentPlay", {"agentplay-board": board}))
    return folder


def format_board(board: Dict[str, Any]) -> str:
    lines = []
    for g in board["groups"]:
        lines.append(f"{g['suite']} {g['version']} ({g['sha256'][:12]})")
        for e in g["entries"]:
            rank = f"{e['rank']:>2}" if e["rank"] else " -"
            text = _fmt(e["score"]) if e["score"] else "partial: no combined score"
            lines.append(f"  {rank}  {e['agent']:<24} {text}")
        for note in g["notes"]:
            lines.append(f"  note: {note}")
    return "\n".join(lines)


__all__ = [
    "BenchError",
    "Suite",
    "Task",
    "agent_name",
    "agent_ref",
    "board_data",
    "builtin_suites",
    "find_suite",
    "format_board",
    "format_submission",
    "load_suite",
    "lock_suite",
    "parse_agent",
    "read_lock",
    "read_submission",
    "requirement_missing",
    "run_bench",
    "run_value",
    "score",
    "suite_files",
    "task_cell",
    "verify",
    "write_board",
]
