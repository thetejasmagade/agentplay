# SPDX-License-Identifier: MIT
"""Registry of worlds, agents and evaluators (SPEC-006).

Lookup order: a file path, then local names (``@register`` and ``agentplaykit.yaml``),
then installed plugins (entry points), then built-ins. Listing never imports plugin code.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import importlib.util
import inspect
import re
import sys
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import yaml

GROUPS = {
    "env": "agentplaykit.envs",
    "agent": "agentplaykit.agents",
    "evaluator": "agentplaykit.evaluators",
    "wrapper": "agentplaykit.wrappers",  # SPEC-016 REG-012
}
ANALYSTS_GROUP = "agentplaykit.analysts"  # SPEC-022 STR-001, REG-013: "<world>@<version>"
PROJECT_SECTIONS = {
    "envs": "env",
    "agents": "agent",
    "evaluators": "evaluator",
    "wrappers": "wrapper",
}
PROJECT_FILE = "agentplaykit.yaml"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")
FILE_REF_RE = re.compile(r"^(?P<path>.+\.py)(?::(?P<attr>[A-Za-z_][\w.]*))?$")

# Built-in names that were removed, with their replacement (ADP-025).
RENAMED: Dict[str, Dict[str, str]] = {"agent": {"openai_compat": "chat_api"}}

BUILTINS: Dict[str, Dict[str, Tuple[str, str]]] = {
    "env": {
        "tic-tac-toe": (
            "agentplaykit.envs.tic_tac_toe:TicTacToe",
            "Tic-tac-toe for two agents, x and o",
        ),
        "blank": ("agentplaykit.envs.blank:Blank", "Minimal world; a template for new worlds"),
        "rps": ("agentplaykit.envs.rps:RPS", "Rock-paper-scissors; both agents move at once"),
        "chess": ("agentplaykit.envs.chess:Chess", "Chess for two agents, with the full rules"),
        "openspiel": (
            "agentplaykit.envs.openspiel:OpenSpiel",
            "Any OpenSpiel game, as openspiel/<game>: poker, Liar's Dice, Hanabi and 120 more "
            '(pip install "agentplaykit[openspiel]"; env list openspiel lists them)',
        ),
        "sandbox": (
            "agentplaykit.envs.sandbox:Sandbox",
            "A real task in a locked-down container, checked afterwards (needs Docker or Podman)",
        ),
        "workspace": (
            "agentplaykit.envs.workspace:Workspace",
            "Agents share one isolated computer to do any task, checked afterwards "
            "(needs Docker or Podman)",
        ),
        "http": (
            "agentplaykit.envs.http_world:HttpWorld",
            "A world that runs as its own server, in any language (SPEC-034)",
        ),
        "browser": (
            "agentplaykit.envs.browser:Browser",
            "Agents use a real web browser on a local or allowed site, with evidence and "
            "hidden checks (needs Docker or Podman)",
        ),
    },
    "agent": {
        "scripted/random": (
            "agentplaykit.agents.scripted:RandomAgent",
            "Random legal action; free",
        ),
        "scripted/minimax": (
            "agentplaykit.agents.scripted:MinimaxTicTacToe",
            "Perfect tic-tac-toe player; free",
        ),
        "scripted/biased": (
            "agentplaykit.agents.scripted:BiasedAgent",
            "Plays a favourite move with probability p, else a random one; free",
        ),
        "scripted/lines": (
            "agentplaykit.agents.scripted:LinesAgent",
            "Types its config lines in turn for text moves (quizzes, conversations); free",
        ),
        "scripted/chess": (
            "agentplaykit.agents.scripted:ChessOpponent",
            "A chess opponent at level 1, 2 or 3 (half-moves it looks ahead); free",
        ),
        "testkit/sloppy": (
            "agentplaykit.testkit:SloppyModel",
            "A stand-in for a small model that makes format mistakes; free, no model needed",
        ),
        "human": (
            "agentplaykit.agents.human:HumanAgent",
            "You: play a move yourself, in the terminal or the browser (play --human); free",
        ),
        "scripted/shell": (
            "agentplaykit.agents.scripted:ShellAgent",
            "Sends a fixed list of sandbox tool actions, then done; free",
        ),
        "chat_api": (
            "agentplaykit.agents.chat_api:ChatApiAgent",
            "Any chat API in the OpenAI-compatible format, via base_url (LM Studio, vLLM, ...)",
        ),
        # Provider presets over chat_api (ADP-020, ADR-0005)
        "openai": ("agentplaykit.agents.providers:OpenAIAgent", "OpenAI (key: OPENAI_API_KEY)"),
        "openrouter": (
            "agentplaykit.agents.providers:OpenRouterAgent",
            "Hundreds of models via OpenRouter, with reported cost (key: OPENROUTER_API_KEY)",
        ),
        "groq": ("agentplaykit.agents.providers:GroqAgent", "Groq (key: GROQ_API_KEY)"),
        "deepseek": (
            "agentplaykit.agents.providers:DeepSeekAgent",
            "DeepSeek (key: DEEPSEEK_API_KEY)",
        ),
        "gemini": (
            "agentplaykit.agents.providers:GeminiAgent",
            "Google Gemini, OpenAI-compatible endpoint (key: GEMINI_API_KEY)",
        ),
        "huggingface": (
            "agentplaykit.agents.providers:HuggingFaceAgent",
            "Open models on the Hugging Face Hub via Inference Providers (key: HF_TOKEN)",
        ),
        "transformers": (
            "agentplaykit.agents.hf_local:TransformersAgent",
            'Hub models run on this machine (pip install "agentplaykit[hf]" and PyTorch)',
        ),
        "mistral": (
            "agentplaykit.agents.providers:MistralAgent",
            "Mistral (key: MISTRAL_API_KEY)",
        ),
        "together": (
            "agentplaykit.agents.providers:TogetherAgent",
            "Together AI (key: TOGETHER_API_KEY)",
        ),
        "ollama": (
            "agentplaykit.agents.providers:OllamaAgent",
            "A local Ollama server; no key, free",
        ),
        "anthropic": (
            "agentplaykit.agents.anthropic_agent:AnthropicAgent",
            "Claude models via the Anthropic SDK (installed; key: ANTHROPIC_API_KEY)",
        ),
        "claude": (
            "agentplaykit.agents.providers:ClaudeAgent",
            "Claude via Anthropic's OpenAI-compatible endpoint (key: ANTHROPIC_API_KEY)",
        ),
        "command": (
            "agentplaykit.agents.command:CommandAgent",
            "Any local program speaking JSON lines on stdin/stdout",
        ),
        "http": ("agentplaykit.agents.http_agent:HttpAgent", "Any agent behind a URL (JSON POST)"),
        "mcp": (
            "agentplaykit.agents.mcp_agent:McpAgent",
            "A tool on an MCP server (extra: mcp; Python 3.10+)",
        ),
    },
    "wrapper": {
        "memory": (
            "agentplaykit.wrappers:Memory",
            "Shows the agent its last turns: what it heard, did and said",
        ),
        "instructions": (
            "agentplaykit.wrappers:Instructions",
            "Adds your text to every turn (a persona, a house rule, talk more)",
        ),
        "format_hints": (
            "agentplaykit.wrappers:FormatHints",
            "After a rejected reply, shows an example of a valid reply",
        ),
    },
    "evaluator": {
        "outcome": (
            "agentplaykit.evals.outcome:OutcomeChecker",
            "Pass/fail and score from the run outcome",
        ),
        "judge": (
            "agentplaykit.evals.judge:JudgeEvaluator",
            "A model (any agent adapter) grades the run",
        ),
        "behaviour": (
            "agentplaykit.evals.behaviour:BehaviourEvaluator",
            "How agents behave: rule-following, recovery, messages, world labels",
        ),
        "strategy": (
            "agentplaykit.evals.strategy:StrategyEvaluator",
            "How well agents play, move by move, from the world's analyst",
        ),
    },
}

Project = Dict[str, Dict[str, "Entry"]]
EntryPointsFn = Callable[[str], Sequence[metadata.EntryPoint]]


class RegistryError(Exception):
    """A registration or lookup problem (bad name, duplicate, unloadable target)."""


@dataclass(frozen=True)
class FileTarget:
    path: Path
    attr: Optional[str] = None


@dataclass
class Entry:
    kind: str
    name: str
    level: str  # "file", "local", "global" or "builtin"
    target: Any  # an object, "module:attr", or a FileTarget
    source: str
    description: str = ""
    shadows: List[Entry] = field(default_factory=list)


def _default_entry_points(group: str) -> Sequence[metadata.EntryPoint]:
    eps = metadata.entry_points()
    if hasattr(eps, "select"):
        return list(eps.select(group=group))
    return list(eps.get(group, []))  # type: ignore[attr-defined,unused-ignore]  # 3.8, 3.9


def _check_kind(kind: str) -> None:
    if kind not in GROUPS:
        raise RegistryError(f"unknown kind {kind!r}; use one of {', '.join(GROUPS)}")


def _doc_line(obj: Any) -> str:
    doc = inspect.getdoc(obj) or ""
    return doc.strip().splitlines()[0] if doc.strip() else ""


def _base_class(kind: str) -> Optional[type]:
    from agentplaykit.core import Agent, Environment, Evaluator

    return {"env": Environment, "agent": Agent, "evaluator": Evaluator}.get(kind)


class Registry:
    def __init__(
        self,
        entry_points: Optional[EntryPointsFn] = None,
        notice: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._entry_points = entry_points or _default_entry_points
        self._notice = notice or (lambda msg: print(msg, file=sys.stderr))
        self._local: Dict[str, Dict[str, Entry]] = {k: {} for k in GROUPS}
        self._global: Optional[Dict[str, Dict[str, Entry]]] = None
        self._conflicts: Dict[Tuple[str, str], str] = {}
        self._noticed: Set[str] = set()

    # ---- registration (REG-001, REG-004) ----
    def register(
        self, kind: str, name: str, *, description: Optional[str] = None
    ) -> Callable[[Any], Any]:
        _check_kind(kind)
        if not NAME_RE.match(name):
            raise RegistryError(
                f"invalid name {name!r}: use lowercase letters, digits, '-' and '_', "
                "with '/' between namespaces (for example 'scripted/random')"
            )

        def decorator(obj: Any) -> Any:
            source = f"{obj.__module__}:{obj.__qualname__}"
            existing = self._local[kind].get(name)
            if existing is not None and existing.target is not obj:
                raise RegistryError(
                    f'{kind} "{name}" is registered twice: {existing.source} and {source}'
                )
            desc = description if description is not None else _doc_line(obj)
            self._local[kind][name] = Entry(kind, name, "local", obj, source, desc)
            return obj

        return decorator

    # ---- discovery (REG-002, REG-005, REG-010) ----
    def _globals(self) -> Dict[str, Dict[str, Entry]]:
        if self._global is None:
            found: Dict[str, Dict[str, Entry]] = {k: {} for k in GROUPS}
            for kind, group in GROUPS.items():
                for ep in self._entry_points(group):
                    dist = getattr(getattr(ep, "dist", None), "name", None)
                    source = f"{ep.value} (package {dist})" if dist else ep.value
                    if ep.name in found[kind]:
                        self._conflicts[(kind, ep.name)] = (
                            f'{kind} "{ep.name}" is provided twice by installed plugins: '
                            f"{found[kind][ep.name].source} and {source}; uninstall one"
                        )
                    found[kind][ep.name] = Entry(kind, ep.name, "global", ep.value, source)
            self._global = found
        return self._global

    def project_entries(self, start: Path) -> Project:
        """Read local names from the nearest agentplaykit.yaml without importing anything."""
        project: Project = {k: {} for k in GROUPS}
        path = self._find_project_file(Path(start).resolve())
        if path is None:
            return project
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise RegistryError(f"{path}: invalid YAML: {exc}") from exc
        if not isinstance(data, dict):
            raise RegistryError(f"{path}: must map envs/agents/evaluators to names")
        for section, names in data.items():
            kind = PROJECT_SECTIONS.get(section)
            if kind is None or not isinstance(names, dict):
                raise RegistryError(
                    f"{path}: unknown section {section!r}; use {', '.join(PROJECT_SECTIONS)}"
                )
            for name, target in names.items():
                project[kind][str(name)] = Entry(
                    kind,
                    str(name),
                    "local",
                    self._parse_target(str(target), path.parent),
                    str(path),
                )
        return project

    @staticmethod
    def _find_project_file(start: Path) -> Optional[Path]:
        for directory in [start, *start.parents]:
            candidate = directory / PROJECT_FILE
            if candidate.is_file():
                return candidate
            if (directory / ".git").exists():
                return None
        return None

    @staticmethod
    def _parse_target(target: str, base: Path) -> Any:
        m = FILE_REF_RE.match(target)
        if m:
            return FileTarget(base / m.group("path"), m.group("attr"))
        if target.lower().endswith((".yaml", ".yml")):  # a world file (SPEC-029)
            return FileTarget(base / target)
        return target

    def file_entry(self, kind: str, ref: str, base_dir: Optional[Path] = None) -> Entry:
        """An entry for a file reference such as "worlds/maze.py:Maze" (REG-011)."""
        m = FILE_REF_RE.match(ref)
        path, attr = (m.group("path"), m.group("attr")) if m else (ref, None)
        full = Path(path) if base_dir is None else base_dir / path
        return Entry(kind, ref, "file", FileTarget(full, attr), str(full))

    # ---- lookup (REG-003, REG-004) ----
    def find(self, kind: str, name: str, project: Optional[Project] = None) -> Optional[Entry]:
        _check_kind(kind)
        installed = self._globals()
        if (kind, name) in self._conflicts:
            raise RegistryError(self._conflicts[(kind, name)])
        candidates: List[Entry] = []
        runtime = self._local[kind].get(name)
        from_file = (project or {}).get(kind, {}).get(name)
        if runtime and from_file:
            raise RegistryError(
                f'{kind} "{name}" is defined twice locally: {runtime.source} and {from_file.source}'
            )
        for entry in (runtime or from_file, installed[kind].get(name)):
            if entry is not None:
                candidates.append(entry)
        if name in BUILTINS[kind]:
            target, desc = BUILTINS[kind][name]
            candidates.append(Entry(kind, name, "builtin", target, target, desc))
        if not candidates:
            return None
        return dataclasses.replace(candidates[0], shadows=candidates[1:])

    def names(self, kind: str, project: Optional[Project] = None) -> List[str]:
        _check_kind(kind)
        names = set(self._local[kind]) | set(self._globals()[kind]) | set(BUILTINS[kind])
        names |= set((project or {}).get(kind, {}))
        return sorted(names)

    def list(self, kind: str, project: Optional[Project] = None) -> List[Entry]:
        """Winning entry per name, sorted by name (REG-007). Imports nothing."""
        return [e for n in self.names(kind, project) if (e := self.find(kind, n, project))]

    # ---- loading (REG-006, REG-011) ----
    def analyst(self, world: str, version: Any) -> Optional[Any]:
        """An installed analyst for `<world>@<version>` (REG-013), or None."""
        key = f"{world}@{version}"
        for ep in self._entry_points(ANALYSTS_GROUP):
            if ep.name == key:
                return ep.load()
        return None

    def load_ref(self, ref: str, base_dir: Optional[Path] = None) -> Any:
        """Load "file.py:Attr" (relative to `base_dir`) or "module:attr" (SPEC-022 STR-001)."""
        if FILE_REF_RE.match(ref) or ref.endswith(".py"):
            entry = self.file_entry("env", ref, base_dir)
            assert isinstance(entry.target, FileTarget)
            if not entry.target.attr:
                raise RegistryError(f'name the class, for example "{ref}:MyAnalyst"')
            return self._load_file("env", entry.target)
        module, _, attr = ref.partition(":")
        obj: Any = importlib.import_module(module)
        for part in attr.split(".") if attr else []:
            obj = getattr(obj, part)
        return obj

    def load(self, entry: Entry) -> Any:
        target = entry.target
        if isinstance(target, FileTarget):
            return self._load_file(entry.kind, target)
        if not isinstance(target, str):
            return target
        if entry.level == "local" and entry.source.endswith(PROJECT_FILE):
            key = f"{entry.source}:{target}"
            if key not in self._noticed:  # SEC-012: code named by agentplaykit.yaml
                self._noticed.add(key)
                self._notice(f"note: running code from {target} (named in {entry.source})")
        if entry.level == "global" and entry.source not in self._noticed:
            self._noticed.add(entry.source)
            self._notice(
                f'note: loading third-party plugin "{entry.name}" from {entry.source}; '
                "it runs with your permissions"
            )
        module_name, _, attr = target.partition(":")
        try:
            obj: Any = importlib.import_module(module_name)
            for part in attr.split(".") if attr else []:
                obj = getattr(obj, part)
        except (ImportError, AttributeError) as exc:
            raise RegistryError(
                f'cannot load {entry.kind} "{entry.name}" from {target}: {exc}'
            ) from exc
        return obj

    def _load_file(self, kind: str, target: FileTarget) -> Any:
        path = target.path.resolve()
        if not path.is_file():
            raise RegistryError(f"file not found: {path}")
        if kind == "env" and path.suffix.lower() in (".yaml", ".yml"):  # SPEC-029: no code runs
            from agentplaykit.worlds.files import world_class

            return world_class(path)
        mod_name = "agentplaykit_user_" + hashlib.sha1(str(path).encode()).hexdigest()[:12]
        module = sys.modules.get(mod_name)
        if module is None:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            if spec is None or spec.loader is None:
                raise RegistryError(f"cannot import {path}")
            module = importlib.util.module_from_spec(spec)
            self._notice(f"note: running code from {path}; it runs with your permissions")
            sys.modules[mod_name] = module
            try:
                spec.loader.exec_module(module)
            except BaseException:
                del sys.modules[mod_name]
                raise
        if target.attr:
            obj: Any = module
            for part in target.attr.split("."):
                if not hasattr(obj, part):
                    raise RegistryError(f"{path} has no {target.attr!r}")
                obj = getattr(obj, part)
            return obj
        base = _base_class(kind)
        if base is None:
            raise RegistryError(f"name the class to use, for example {path.name}:MyClass")
        found = [
            v
            for v in vars(module).values()
            if isinstance(v, type)
            and issubclass(v, base)
            and v.__module__ == module.__name__
            and not v.__name__.startswith("_")
            and not inspect.isabstract(v)
        ]
        if len(found) != 1:
            names = ", ".join(c.__name__ for c in found) or "none"
            example = f"{path.name}:{found[0].__name__}" if found else f"{path.name}:MyClass"
            raise RegistryError(
                f"{path} defines {len(found)} {base.__name__} classes ({names}); "
                f'name one, for example "{example}"'
            )
        return found[0]


REGISTRY = Registry()
register = REGISTRY.register

__all__ = [
    "BUILTINS",
    "RENAMED",
    "Entry",
    "FileTarget",
    "REGISTRY",
    "Registry",
    "RegistryError",
    "register",
]
