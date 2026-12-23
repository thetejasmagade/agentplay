# SPDX-License-Identifier: MIT
"""Scenario loading, validation and running (SPEC-005).

`check_scenario` and `load_scenario` never import plugin code (SCN-013); only
`prepare` and `run_scenario` do.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

import jsonschema
import yaml

from agentplaykit.core import (
    Agent,
    Environment,
    Evaluator,
    Limits,
    RunResult,
    WrappedAgent,
    load_schema,
    run_episode,
    run_evaluators,
)
from agentplaykit.registry import (
    REGISTRY,
    RENAMED,
    Entry,
    FileTarget,
    Project,
    Registry,
    RegistryError,
)

SECRET_KEY = re.compile(r"(api[_-]?key|token|secret|password|passwd|access[_-]?key)$", re.I)
OPENSPIEL_PREFIX = "openspiel/"  # `use: openspiel/<game>` (SPEC-028 OSP-001)
OPENSPIEL_TARGET = "agentplaykit.envs.openspiel:OpenSpiel"
SANDBOX_TARGET = "agentplaykit.envs.sandbox:Sandbox"
WORKSPACE_TARGET = "agentplaykit.envs.workspace:Workspace"
BROWSER_TARGET = "agentplaykit.envs.browser:Browser"
HTTP_TARGET = "agentplaykit.envs.http_world:HttpWorld"
KIND_WORD = {"env": "world", "agent": "agent", "evaluator": "evaluator", "wrapper": "wrapper"}
MISSING_FIX = {
    "agentplay": 'add "agentplay: 1" as the first line',
    "name": 'add "name: <short-name>"',
    "world": 'add "world: {use: <world name>}"',
    "agents": 'add "agents:" with at least one "{id: <id>, use: <agent>}"',
    "use": 'add "use: <name>"',
    "id": 'add "id: <unique name>"',
}
SPEC_HINT = "see specs/SPEC-005-scenario.md"
PathLike = Union[str, Path]


@dataclass(frozen=True)
class Problem:
    """One user-facing problem, printed as `error: <what> (<file>:<field>) -> <fix> [<code>]`
    (CLI-007, SPEC-023)."""

    file: str
    field: str
    what: str
    fix: str
    code: str = "config.invalid"

    def __str__(self) -> str:
        where = f"{self.file}:{self.field}" if self.field else self.file
        return f"error: {self.what} ({where}) -> {self.fix} [{self.code}]"


class ScenarioError(Exception):
    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("\n".join(str(p) for p in problems))
        self.problems = list(problems)


@dataclass
class Component:
    location: str
    use: str
    config: Dict[str, Any] = field(default_factory=dict)
    id: Optional[str] = None
    entry: Optional[Entry] = None
    name: Optional[str] = None  # display name for reports (SCN-015)
    # Wrappers around an agent, in order: (reference, config, resolved entry) (SCN-017)
    wrap: List[Tuple[str, Dict[str, Any], Optional[Entry]]] = field(default_factory=list)


@dataclass
class Tournament:
    """Entrants to play against each other in every seating (SPEC-013 RPT-003)."""

    roles: List[str]
    entrants: List[Component]
    games: int = 2
    max_total_cost_usd: Optional[float] = None


@dataclass
class Scenario:
    source: str
    base_dir: Optional[Path]
    name: str
    seed: int
    world: Component
    agents: List[Component]
    limits: Dict[str, Any]
    log_path: Optional[str]
    evaluators: List[Component]
    description: str
    sha256: str
    tournament: Optional[Tournament] = None


@dataclass
class Prepared:
    world: Environment
    agents: Dict[str, Agent]
    limits: Limits
    seed: int
    log_path: Path
    sha256: str
    secrets: List[str]
    evaluators: List[Evaluator] = field(default_factory=list)


def _field(path: Sequence[Any]) -> str:
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


class _Loader:
    def __init__(self, source: str, base_dir: Optional[Path], registry: Registry) -> None:
        self.source = source
        self.base_dir = base_dir
        self.registry = registry
        self.problems: List[Problem] = []
        self.failed: Set[str] = set()

    def add(self, fld: str, what: str, fix: str, code: str = "config.invalid") -> None:
        problem = Problem(self.source, fld, what, fix, code)
        if problem not in self.problems:
            self.problems.append(problem)

    def skip(self, fld: str) -> bool:
        return any(
            fld == f or fld.startswith(f + ".") or fld.startswith(f + "[") for f in self.failed
        )

    # -- 1. parse
    def parse(self, text: str) -> Any:
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            line = f"line {mark.line + 1}" if mark is not None else ""
            what = getattr(exc, "problem", None) or str(exc)
            self.add(line, f"invalid YAML: {what}", "fix the syntax near that line")
            return None

    # -- 2. split layout (SCN-009)
    def expand(self, doc: Dict[str, Any]) -> None:
        slots: List[tuple] = [("world", doc, "world")]  # type: ignore[type-arg]
        for key in ("agents", "evaluators"):
            if isinstance(doc.get(key), list):
                slots += [(f"{key}[{i}]", doc[key], i) for i in range(len(doc[key]))]
        tour = doc.get("tournament")
        if isinstance(tour, dict) and isinstance(tour.get("entrants"), list):
            ents = tour["entrants"]
            slots += [(f"tournament.entrants[{i}]", ents, i) for i in range(len(ents))]
        for fld, parent, key in slots:
            comp = parent.get(key) if isinstance(parent, dict) else parent[key]
            if not isinstance(comp, dict) or "file" not in comp:
                continue
            ref = str(comp["file"])
            path = (self.base_dir or Path.cwd()) / ref
            if not path.is_file():
                self.add(
                    f"{fld}.file",
                    f'file not found "{ref}"',
                    "paths are relative to the scenario file",
                )
                self.failed.add(fld)
                continue
            loaded = self.parse(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                self.add(
                    f"{fld}.file", f'"{ref}" must hold a mapping such as "use: <name>"', SPEC_HINT
                )
                self.failed.add(fld)
                continue
            merged = {**loaded, **{k: v for k, v in comp.items() if k != "file"}}
            parent[key] = merged

    # -- 3. schema (SCN-001..007)
    def validate(self, doc: Dict[str, Any]) -> None:
        schema = load_schema("scenario.schema.json")
        validator = jsonschema.Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(doc), key=lambda e: [str(p) for p in e.absolute_path])
        for err in errors:
            self.schema_problem(err, schema)

    def schema_problem(self, err: jsonschema.ValidationError, schema: Dict[str, Any]) -> None:
        path = list(err.absolute_path)
        fld = _field(path)
        if self.skip(fld):
            return
        inst = err.instance
        kind = str(err.validator)  # str(): jsonschema stub types differ between versions
        sub_schema: Dict[str, Any] = err.schema if isinstance(err.schema, dict) else {}
        required: Any = err.validator_value
        if kind == "additionalProperties" and isinstance(inst, dict):
            allowed = sorted(sub_schema.get("properties", {}))
            for extra in sorted(set(inst) - set(allowed)):
                match = difflib.get_close_matches(str(extra), allowed, 1, 0.6)
                fix = (
                    f'did you mean "{match[0]}"?'
                    if match
                    else f"remove it; valid fields: {', '.join(allowed)}"
                )
                self.add(_field([*path, extra]), f'unknown field "{extra}"', fix)
        elif kind == "required" and isinstance(inst, dict):
            for req in required:
                if req not in inst:
                    self.add(fld, f'missing field "{req}"', MISSING_FIX.get(req, f'add "{req}"'))
        elif kind == "oneOf" and isinstance(inst, dict) and ("use" in inst) == ("file" in inst):
            if "use" in inst:
                self.add(fld, 'both "use" and "file" are set', "keep only one")
            else:
                self.add(fld, 'missing field "use"', MISSING_FIX["use"])
        elif path == ["log", "path"]:
            self.add(fld, "a log path must end in .jsonl", "use a name such as runs/my-run.jsonl")
        elif path == ["agentplay"]:
            self.add(fld, f"unsupported scenario version {inst!r}", 'set "agentplay: 1"')
        else:
            self.add(fld, err.message, SPEC_HINT)

    # -- 4. meaning (SCN-004, SCN-008)
    def semantics(self, doc: Dict[str, Any]) -> None:
        if "agents" in doc and "tournament" in doc:  # SCN-016
            self.add(
                "tournament",
                'both "agents" and "tournament" are set',
                'keep one: "agents" for fixed players, "tournament" to compare entrants',
            )
        elif "agents" not in doc and "tournament" not in doc:
            self.add("", 'missing field "agents"', MISSING_FIX["agents"])
        tour = doc.get("tournament")
        if isinstance(tour, dict) and isinstance(tour.get("entrants"), list):
            names: Set[str] = set()
            for i, ent in enumerate(tour["entrants"]):
                name = ent.get("name") if isinstance(ent, dict) else None
                if isinstance(name, str):
                    if name in names:
                        self.add(
                            f"tournament.entrants[{i}].name",
                            f'duplicate entrant name "{name}"',
                            "give each entrant a unique name",
                        )
                    names.add(name)
            roles = tour.get("roles")
            if isinstance(roles, list) and len(tour["entrants"]) < len(roles):
                self.add(
                    "tournament",
                    f"the tournament has {len(roles)} roles, so it needs at least as many "
                    f"entrants as roles (it has {len(tour['entrants'])})",
                    "add entrants, or remove roles",
                )
        seen: Set[str] = set()
        for i, agent in enumerate(doc.get("agents") or []):
            if isinstance(agent, dict) and isinstance(agent.get("id"), str):
                if agent["id"] in seen:
                    self.add(
                        f"agents[{i}].id",
                        f'duplicate agent id "{agent["id"]}"',
                        "give each agent a unique id",
                    )
                seen.add(agent["id"])
        for fld, comp in self.components(doc):
            self.find_secrets(comp.get("config"), f"{fld}.config")

    def find_secrets(self, value: Any, fld: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                if isinstance(k, str) and SECRET_KEY.search(k) and isinstance(v, str) and v:
                    self.add(
                        f"{fld}.{k}",
                        "secret in scenario",
                        "remove it and set api_key_env to the name of an environment "
                        "variable that holds it",
                    )
                else:
                    self.find_secrets(v, f"{fld}.{k}")

    @staticmethod
    def components(doc: Dict[str, Any]) -> List[tuple]:  # type: ignore[type-arg]
        out: List[tuple] = []  # type: ignore[type-arg]
        if isinstance(doc.get("world"), dict):
            out.append(("world", doc["world"]))
        for key in ("agents", "evaluators"):
            for i, comp in enumerate(doc.get(key) or []):
                if isinstance(comp, dict):
                    out.append((f"{key}[{i}]", comp))
        tour = doc.get("tournament")
        if isinstance(tour, dict):
            for i, comp in enumerate(tour.get("entrants") or []):
                if isinstance(comp, dict):
                    out.append((f"tournament.entrants[{i}]", comp))
        return out

    # -- 5. references (SCN-010, SCN-011)
    def resolve(
        self, kind: str, ref: str, fld: str, project: Project, at: str = ".use"
    ) -> Optional[Entry]:
        """The entry for `ref`, or a problem reported at `fld` + `at`."""
        if self.base_dir is not None:
            m = re.match(r"^(.+\.py)(?::[A-Za-z_][\w.]*)?$", ref)
            if m is None and kind == "env":  # a world file (SPEC-029 NCW-002)
                m = re.match(r"^(.+\.ya?ml)$", ref, re.I)
            path_part = m.group(1) if m else ref
            if (self.base_dir / path_part).is_file():
                return self.registry.file_entry(kind, ref, self.base_dir)
            if m:
                self.add(
                    f"{fld}{at}",
                    f'file not found "{path_part}"',
                    "paths are relative to the scenario file",
                )
                return None
        try:
            entry = self.registry.find(kind, ref, project)
        except RegistryError as exc:
            self.add(f"{fld}{at}", str(exc), "rename or remove one of them")
            return None
        if entry is None and ref in RENAMED.get(kind, {}):
            new = RENAMED[kind][ref]
            self.add(
                f"{fld}{at}",
                f'"{ref}" was renamed to "{new}" in AgentPlay 0.7.0',
                f'change "use: {ref}" to "use: {new}"; nothing else changes',
            )
            return None
        if entry is None:
            word = KIND_WORD[kind]
            names = self.registry.names(kind, project)
            match = difflib.get_close_matches(ref, names, 1, 0.6)
            if kind == "env":
                fix = (
                    f'did you mean "{match[0]}"? ' if match else ""
                ) + "run `agentplaykit env list`"
            else:
                fix = (
                    f'did you mean "{match[0]}"?'
                    if match
                    else f"known {word}s: {', '.join(names) or 'none'}"
                )
            self.add(
                f"{fld}{at}",
                f'unknown {word} "{ref}": not a file, or a local, installed or built-in name',
                fix,
            )
        return entry


def _load(
    text: str, source: str, base_dir: Optional[Path], registry: Optional[Registry]
) -> Scenario:
    reg = registry or REGISTRY
    loader = _Loader(source, base_dir, reg)
    doc = loader.parse(text)
    if loader.problems:
        raise ScenarioError(loader.problems)
    if not isinstance(doc, dict):
        raise ScenarioError(
            [
                Problem(
                    source, "", "the scenario must be a YAML mapping", 'start with "agentplay: 1"'
                )
            ]
        )
    loader.expand(doc)
    loader.validate(doc)
    loader.semantics(doc)

    project: Project = {}
    if base_dir is not None:
        try:
            project = reg.project_entries(base_dir)
        except RegistryError as exc:
            loader.add("", str(exc), "fix agentplaykit.yaml")

    def component(fld: str, raw: Any, kind: str) -> Component:
        raw = raw if isinstance(raw, dict) else {}
        comp = Component(fld, str(raw.get("use", "")), dict(raw.get("config") or {}), raw.get("id"))
        shorthand = ""
        if kind == "env" and comp.use.startswith(OPENSPIEL_PREFIX):  # OSP-001
            shorthand, game = comp.use, comp.use[len(OPENSPIEL_PREFIX) :]
            if comp.config.get("game", game) != game:
                loader.add(
                    f"{fld}.config.game",
                    f'"{comp.config["game"]}" does not match "use: {comp.use}"',
                    'remove config.game, or use "use: openspiel"',
                )
            comp.config["game"] = game
            comp.use = "openspiel"
        if isinstance(raw.get("name"), str):
            comp.name = raw["name"]
        if comp.use and not loader.skip(fld):
            comp.entry = loader.resolve(kind, comp.use, fld, project)
        comp.use = shorthand or comp.use  # messages keep the name the scenario used
        for j, item in enumerate(raw.get("wrap") or [] if kind == "agent" else []):
            where = f"{fld}.wrap[{j}]"
            if isinstance(item, str):
                ref, config = item, {}
            elif isinstance(item, dict) and len(item) == 1:
                ref, value = next(iter(item.items()))
                config = dict(value or {}) if isinstance(value, dict) or value is None else {}
            else:
                continue  # the schema already reported it
            entry = None
            if not loader.skip(where):
                entry = loader.resolve("wrapper", str(ref), where, project, at="")
            comp.wrap.append((str(ref), config, entry))
        return comp

    world = component("world", doc.get("world"), "env")
    target = world.entry.target if world.entry is not None else None
    if isinstance(target, FileTarget) and target.path.suffix.lower() in (".yaml", ".yml"):
        from agentplaykit.worlds.files import check_file  # NCW-004: the world file's own problems

        tour = doc.get("tournament")
        roles = (tour.get("roles") or []) if isinstance(tour, dict) else []
        ids = [str(a.get("id")) for a in doc.get("agents") or [] if isinstance(a, dict)]
        seats = [str(r) for r in roles] or ids or None
        shown = world.use
        for fld, what, fix in check_file(target.path, world.config, seats):
            if fld.startswith("config."):
                loader.add(f"world.{fld}", what, fix)
            elif fld == "players" and "scenario lists" in what:
                loader.add("agents", what, fix)
            else:
                loader.problems.append(Problem(shown, fld, what, fix))
    if world.entry is not None and world.entry.target == OPENSPIEL_TARGET:
        from agentplaykit.envs.openspiel import config_problems  # OSP-003: OpenSpiel's own check

        tour = doc.get("tournament")
        count = len(doc.get("agents") or []) or len(
            (tour.get("roles") or []) if isinstance(tour, dict) else []
        )
        for fld, message, fix, code in config_problems(world.config, count):
            loader.add("agents" if fld == "agents" else f"world.{fld}", message, fix, code)
    if world.entry is not None and world.entry.target == HTTP_TARGET:
        from agentplaykit.envs.http_world import config_problems as http_problems

        for fld, what, fix in http_problems(world.config, base_dir):  # HTW-007, offline
            loader.add(f"world.config.{fld}", what, fix)
    if world.entry is not None and world.entry.target == BROWSER_TARGET:
        from agentplaykit.envs.browser import config_problems as browser_problems

        tour = doc.get("tournament")
        ids = [str(a.get("id")) for a in doc.get("agents") or [] if isinstance(a, dict)]
        ids = [str(r) for r in ((tour.get("roles") or []) if isinstance(tour, dict) else [])] or ids
        for fld, what, fix in browser_problems(world.config, ids or None, base_dir):  # BRW-002
            loader.add("agents" if fld == "agents" else f"world.config.{fld}", what, fix)
    if world.entry is not None and world.entry.target in (SANDBOX_TARGET, WORKSPACE_TARGET):
        tour = doc.get("tournament")
        ids = [str(a.get("id")) for a in doc.get("agents") or [] if isinstance(a, dict)]
        ids = [str(r) for r in ((tour.get("roles") or []) if isinstance(tour, dict) else [])] or ids
        if world.entry.target == SANDBOX_TARGET:  # SCN-013: the sandbox has one agent, "agent"
            if ids and ids != ["agent"]:
                loader.add(
                    "agents",
                    f"the sandbox world has one agent, agent, but the scenario lists "
                    f"{', '.join(ids)}",
                    "give the scenario one agent with id: agent, or use the workspace world "
                    "for several agents",
                )
        else:
            from agentplaykit.envs.workspace import config_problems as workspace_problems

            for fld, what, fix in workspace_problems(world.config, ids or None):  # WSP-002
                loader.add("agents" if fld == "agents" else f"world.config.{fld}", what, fix)
    agents = [component(f"agents[{i}]", a, "agent") for i, a in enumerate(doc.get("agents") or [])]
    tournament: Optional[Tournament] = None
    tour = doc.get("tournament")
    if isinstance(tour, dict):
        tournament = Tournament(
            roles=[str(r) for r in tour.get("roles") or []],
            entrants=[
                component(f"tournament.entrants[{i}]", e, "agent")
                for i, e in enumerate(tour.get("entrants") or [])
            ],
            games=int(tour.get("games", 2)),
            max_total_cost_usd=tour.get("max_total_cost_usd"),
        )
    from agentplaykit.agents.serving import config_problems as serve_problems

    served = agents + (tournament.entrants if tournament is not None else [])
    for comp in served:  # SPEC-033 SRV-001..004
        for fld, what, fix in serve_problems(comp.use, comp.config):
            loader.add(f"{comp.location}.config.{fld}", what, fix)
    evaluators = [
        component(f"evaluators[{i}]", e, "evaluator")
        for i, e in enumerate(doc.get("evaluators") or [])
    ]
    if loader.problems:
        raise ScenarioError(loader.problems)
    canonical = json.dumps(
        doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return Scenario(
        source=source,
        base_dir=base_dir,
        name=doc["name"],
        seed=int(doc.get("seed", 0)),
        world=world,
        agents=agents,
        limits=dict(doc.get("limits") or {}),
        log_path=(doc.get("log") or {}).get("path"),
        evaluators=evaluators,
        description=str(doc.get("description", "")),
        sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        tournament=tournament,
    )


def load_scenario(path: PathLike, registry: Optional[Registry] = None) -> Scenario:
    """Load and validate a scenario file; raise ScenarioError listing every problem."""
    p = Path(path)
    if not p.is_file():
        from agentplaykit.shipped_examples import hint

        raise ScenarioError(
            [
                Problem(
                    str(path),
                    "",
                    "scenario file not found",
                    hint(str(path))  # CLI-023: a shipped example not copied here yet
                    or "check the path, or run `agentplaykit play` with no arguments for a demo",
                )
            ]
        )
    return _load(p.read_text(encoding="utf-8"), str(path), p.resolve().parent, registry)


def load_scenario_text(
    text: str, source: str = "<text>", registry: Optional[Registry] = None
) -> Scenario:
    """Load a scenario from a string; only registered names are resolved (no file references)."""
    return _load(text, source, None, registry)


def check_scenario(path: PathLike, registry: Optional[Registry] = None) -> List[Problem]:
    """Every problem in a scenario, without importing plugin code (CLI-003, SCN-013)."""
    try:
        load_scenario(path, registry)
    except ScenarioError as exc:
        return exc.problems
    return []


def _inner(agent: Agent) -> Agent:
    """The agent inside any wrappers."""
    return agent.inner if isinstance(agent, WrappedAgent) else agent


def _describe(world: Environment) -> Dict[str, Any]:
    try:
        return dict(world.describe())
    except Exception:  # a world bug; the runner reports it when the run starts
        return {}


def prepare(scenario: Scenario, registry: Optional[Registry] = None) -> Prepared:
    """Import and build the world and agents. This is where plugin code first runs."""
    reg = registry or REGISTRY

    def build(comp: Component, kind: str) -> Any:
        assert comp.entry is not None
        try:
            cls = reg.load(comp.entry)
        except Exception as exc:
            raise ScenarioError(
                [
                    Problem(
                        scenario.source,
                        f"{comp.location}.use",
                        f'could not load {KIND_WORD[kind]} "{comp.use}": {exc}',
                        "fix the error in that file, or run with --debug for details",
                    )
                ]
            ) from exc
        if kind == "agent" and comp.config.get("constrain") and not getattr(cls, "constrains", 0):
            raise ScenarioError(  # REL-001
                [
                    Problem(
                        scenario.source,
                        f"{comp.location}.config.constrain",
                        f'agent "{comp.use}" does not support "constrain"',
                        'remove it; "constrain" works with chat_api and its presets, such as '
                        "ollama, openai and openrouter",
                    )
                ]
            )
        config = comp.config
        seats = getattr(cls, "seats_from_scenario", False) if kind == "env" else False
        if seats:  # OSP-005, NCW-008: the world takes the scenario's agent IDs
            key = seats if isinstance(seats, str) else "players"
            config = {key: [str(a.id) for a in scenario.agents], **config}
        try:
            return cls(config)
        except Exception as exc:  # bad config, missing key or missing extra
            code = getattr(exc, "code", None)
            if not isinstance(code, str):
                code = "config.missing_extra" if isinstance(exc, ImportError) else "config.invalid"
            raise ScenarioError(
                [
                    Problem(
                        scenario.source,
                        f"{comp.location}.config",
                        f'could not start {KIND_WORD[kind]} "{comp.use}": {exc}',
                        getattr(exc, "fix", "fix its config, or run with --debug for details"),
                        code,
                    )
                ]
            ) from exc

    log_path = Path(scenario.log_path or f"runs/{scenario.name}-{scenario.seed}.jsonl")
    if log_path.suffix != ".jsonl":  # SEC-011, also catches --out
        raise ScenarioError(
            [
                Problem(
                    scenario.source,
                    "log.path",
                    f"a log path must end in .jsonl, got {log_path}",
                    "use a name such as runs/my-run.jsonl",
                )
            ]
        )
    world: Environment = build(scenario.world, "env")
    if hasattr(world, "base_dir") and scenario.base_dir is not None:
        world.base_dir = scenario.base_dir  # task folders are relative to the scenario
    server_hook = getattr(world, "start_server", None)
    if callable(server_hook):  # SPEC-034 HTW-014: started before the run's clock
        server_hook(log_path.parent / f"{log_path.stem}-files")

    def build_agent(comp: Component) -> Agent:
        agent: Agent = build(comp, "agent")
        stack = []
        for j, (ref, config, entry) in enumerate(comp.wrap):
            sub = Component(f"{comp.location}.wrap[{j}]", ref, config, entry=entry)
            stack.append((ref, build(sub, "wrapper")))
        return WrappedAgent(agent, stack) if stack else agent

    agents: Dict[str, Agent] = {str(a.id): build_agent(a) for a in scenario.agents}
    serving_dir = log_path.parent / f"{log_path.stem}-files" / "serving"
    for aid, agent in agents.items():  # SPEC-033 SRV-007: ready before the run's clock starts
        inner = _inner(agent)
        spec = getattr(inner, "serve_spec", None)
        if spec is not None and getattr(inner, "server", None) is None:
            from agentplaykit.agents.serving import ensure

            inner.attach(ensure(spec, who=f"model {aid}", log_dir=serving_dir))  # type: ignore[attr-defined]
    try:
        world.reset(scenario.seed)
        needed = list(world.agents())
    except Exception:  # a world bug; the runner reports it as world_error
        needed = list(agents)
    if sorted(needed) != sorted(agents):
        raise ScenarioError(
            [
                Problem(
                    scenario.source,
                    "agents",
                    f"the world needs agents {', '.join(needed)} "
                    f"but the scenario lists {', '.join(agents)}",
                    "list one agent per player",
                )
            ]
        )
    secrets = [
        os.environ[v]
        for a in scenario.agents
        if isinstance(v := a.config.get("api_key_env"), str) and os.environ.get(v)
    ]
    limits = Limits(**scenario.limits)
    humans = [a for a in agents.values() if _inner(a).capabilities().get("human")]
    if humans:
        description = _describe(world)
        for aid, agent in agents.items():  # the world's name and view, to draw the board, and
            hook = getattr(_inner(agent), "see_world", None)  # its own final position (HUM-006)
            if callable(hook) and agent in humans:
                look = getattr(world, "human_view", None)  # a browser's page now (BRW-021)
                if callable(look):
                    hook(
                        description,
                        lambda aid=aid: world.observe(aid),
                        lambda aid=aid, look=look: look(aid),
                    )
                else:
                    hook(description, lambda aid=aid: world.observe(aid))
        if "max_seconds" not in scenario.limits:
            limits.max_seconds = None  # HUM-013: a person may take their time
    evaluators: List[Evaluator] = [build(e, "evaluator") for e in scenario.evaluators]
    for evaluator in evaluators:  # the world's class, to find its analyst (SPEC-022 STR-001)
        if hasattr(evaluator, "world_class"):
            evaluator.world_class = type(world)
    return Prepared(
        world=world,
        agents=agents,
        limits=limits,
        seed=scenario.seed,
        log_path=log_path,
        sha256=scenario.sha256,
        secrets=secrets,
        evaluators=evaluators,
    )


def seat_human(
    scenario: Scenario, agent_id: Optional[str] = None, interface: str = "terminal"
) -> str:
    """Put a person in one seat: agent `agent_id` (default: the first) becomes `{use: human}`,
    keeping its id (SPEC-027 HUM-012). Returns the id."""
    ids = [str(a.id) for a in scenario.agents]
    seat = agent_id if agent_id is not None else (ids[0] if ids else "")
    if seat not in ids:
        raise ScenarioError(
            [
                Problem(
                    scenario.source,
                    "agents",
                    f'--human names agent "{seat}", but the agents are {", ".join(ids)}',
                    f"use one of: --human {' or --human '.join(ids)}",
                )
            ]
        )
    for i, a in enumerate(scenario.agents):
        if str(a.id) == seat:
            config = dict(a.config) if a.use == "human" else {}
            config["interface"] = interface
            scenario.agents[i] = Component(
                a.location, "human", config, a.id, REGISTRY.find("agent", "human"), a.name
            )
    return seat


def humans(scenario: Scenario) -> List[str]:
    """The ids of the agents a person plays (SPEC-027)."""
    return [str(a.id) for a in scenario.agents if a.use == "human"]


def run_scenario(scenario: Scenario, registry: Optional[Registry] = None) -> RunResult:
    """Run the scenario, then its evaluators on the finished log (SPEC-010)."""
    if scenario.tournament is not None:
        raise ScenarioError(
            [
                Problem(
                    scenario.source,
                    "tournament",
                    "a tournament plays many games, not one",
                    "run it with `agentplaykit play`, or agentplaykit.evals.tournament",
                )
            ]
        )
    p = prepare(scenario, registry)
    result = run_episode(
        p.world,
        p.agents,
        seed=p.seed,
        log_path=p.log_path,
        limits=p.limits,
        secrets=p.secrets,
        scenario_sha256=p.sha256,
        agent_labels={  # LOG-023
            str(a.id): {"use": a.use, **({"name": a.name} if a.name else {})}
            for a in scenario.agents
        },
    )
    for agent in p.agents.values():  # SRV-018: keep a failed server's own log
        server = getattr(_inner(agent), "server", None)
        if server is not None and server.failed():
            server.save_log(result.log_path.parent / f"{result.log_path.stem}-files" / "serving")
    if p.evaluators:
        result.evals = run_evaluators(result.log_path, p.evaluators, secrets=p.secrets)
    return result


__all__ = [
    "Component",
    "Prepared",
    "Problem",
    "Scenario",
    "ScenarioError",
    "Tournament",
    "check_scenario",
    "load_scenario",
    "load_scenario_text",
    "humans",
    "prepare",
    "run_scenario",
    "seat_human",
]
