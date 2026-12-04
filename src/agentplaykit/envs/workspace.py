# SPDX-License-Identifier: MIT
"""The workspace world (SPEC-030): one or more agents in one isolated computer, on any task.

Members share `/work` and take turns (`mode: together`), or each gets its own copy of the same
workspace (`mode: apart`). The person running it chooses the network (off, on for setup only,
or on), setup commands that run as root before anyone starts, services that run alongside the
members, whether members are root, and ports to watch the work. Every change to `/work` is
recorded with who made it. When the work ends, checks the members never see decide the result:
commands, a headless browser clicking through a page, or questions for a judge. Files the
scenario asks for are kept next to the log.

It reuses the sandbox's container plumbing (SPEC-014, ADR-0009): the runtime's command-line
program through argument lists, no shell on the host, nothing from the host shared.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import io
import json
import posixpath
import re
import tarfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Environment
from agentplaykit.envs.container import LABEL, ContainerError, Runtime, cut_text
from agentplaykit.envs.sandbox import (
    AGENT_USER,
    DEFAULT_RESOURCES,
    KEEPER_USER,
    MAX_COMMAND_CHARS,
    MAX_FILE_CHARS,
    WORK,
    Sandbox,
    SandboxError,
    _tar_folder,
)

ROOT_USER = "0:0"
OPERATOR_DIR = "/agentplaykit"  # the keeper's own folder: members cannot write it (WSP-009)
WORKSPACE_LABEL = "agentplaykit.workspace"
MEMBER_LABEL = "agentplaykit.member"
TOOLS = ("run", "write_file", "read_file", "pass", "done")
NETWORKS = ("off", "setup", "on")
MODES = ("together", "apart")
FIELDS = (
    "task",
    "members",
    "image",
    "files",
    "check_files",
    "network",
    "setup",
    "start",
    "root",
    "ports",
    "keep",
    "checks",
    "outputs",
    "outputs_max_mb",
    "mode",
    "turns",
    "chat",
    "resources",
    "timeouts",
    "max_output_chars",
    "pull",
    "runtime",
    "browser_image",
)
CHECK_KINDS = ("run", "browser", "judge")
DEFAULT_TIMEOUTS = {
    "command_s": 30.0,
    "setup_s": 300.0,
    "start_s": 30.0,
    "check_s": 60.0,
    "run_s": 1800.0,
}
DEFAULT_TURNS = {"rounds": 10, "actions": 5}
# The browser image: Playwright's own, with Python, the browsers and the libraries they need.
BROWSER_IMAGE = "mcr.microsoft.com/playwright/python:v1.49.1-noble"
# That image has the browsers but not the Python package; the first browser check builds this
# local image from it once, with the package of the same version (it needs the network once,
# as pulling an image does). `browser_image` names an image that already has both.
PLAYWRIGHT = "playwright==1.49.1"
BROWSER_BUILT = "agentplaykit-browser:1.49.1"
# When setup or members run as root they need a writable system and a few capabilities; this
# is Docker's default set without NET_RAW and MKNOD. Members without root still run as user
# 1000, whose processes hold none of them (WSP-007).
ROOT_CAPS = (
    "CHOWN",
    "DAC_OVERRIDE",
    "FOWNER",
    "FSETID",
    "SETUID",
    "SETGID",
    "SETFCAP",
    "SETPCAP",
    "KILL",
    "NET_BIND_SERVICE",
    "SYS_CHROOT",
    "AUDIT_WRITE",
)
TEXT_LIMIT = 256_000  # files up to this size are diffed line by line (WSP-014)
MEMORY_LIMIT = 32_000_000  # total text kept in memory for line attribution
JUDGE_TEXT_LIMIT = 60_000  # text from the final files given to a judge (WSP-016)

RULES = (
    "You are a member of a team working on one computer, in a shared folder /work. The "
    "observation holds the task, your role and brief, the other members' roles, the files in "
    "/work, what changed since your last turn and who changed it, and the results of your "
    "actions this turn. On your turn, reply with one action at a time: "
    '{"tool": "run", "command": "<shell command>"} runs a command in /work (add '
    '"background": true to start a program that keeps running, such as a server); '
    '{"tool": "write_file", "path": "<path in /work>", "content": "<text>"} writes a file; '
    '{"tool": "read_file", "path": "<path in /work>"} reads one; {"tool": "pass"} ends your '
    'turn; {"tool": "done"} says you think the task is finished. The work ends when every '
    "member has said done since the files last changed, or when the turns run out. Hidden "
    "checks then decide whether the task was done. You can message the other members with "
    "any action."
)
RULES_APART = (
    "You are working alone on a computer, in the folder /work. The observation holds the "
    "task, your role and brief, the files in /work and the results of your actions. Reply with "
    'one action at a time: {"tool": "run", "command": "<shell command>"} runs a command in '
    '/work (add "background": true to start a program that keeps running); {"tool": '
    '"write_file", "path": "<path in /work>", "content": "<text>"} writes a file; {"tool": '
    '"read_file", "path": "<path in /work>"} reads one; {"tool": "done"} when the task is '
    "finished. Hidden checks then decide whether the task was done."
)

ACTIONS_SCHEMA: Dict[str, Any] = {
    "oneOf": [
        {
            "type": "object",
            "properties": {
                "tool": {"const": "run"},
                "command": {"type": "string"},
                "background": {"type": "boolean"},
            },
            "required": ["tool", "command"],
        },
        {
            "type": "object",
            "properties": {
                "tool": {"const": "write_file"},
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["tool", "path", "content"],
        },
        {
            "type": "object",
            "properties": {"tool": {"const": "read_file"}, "path": {"type": "string"}},
            "required": ["tool", "path"],
        },
        {
            "type": "object",
            "properties": {"tool": {"const": "pass"}},
            "required": ["tool"],
        },
        {
            "type": "object",
            "properties": {"tool": {"const": "done"}},
            "required": ["tool"],
        },
    ]
}


# ---------------- checking a config before anything runs (WSP-002) ----------------

Problem = Tuple[str, str, str]  # (field, what, fix)


def _hint(word: str, known: Any) -> str:
    match = difflib.get_close_matches(str(word), [str(k) for k in known], 1, 0.6)
    return f'did you mean "{match[0]}"?' if match else f"known fields: {', '.join(known)}"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def network_word(value: Any) -> Any:
    """YAML reads a bare `off` as false and `on` as true; take those as the words."""
    if value is True:
        return "on"
    if value is False:
        return "off"
    return value


def config_problems(config: Any, agent_ids: Optional[List[str]] = None) -> List[Problem]:
    """Every problem in a workspace config, with its field, for `check` (WSP-002)."""
    problems: List[Problem] = []
    add = problems.append
    if not isinstance(config, dict):
        return [("", "the workspace world needs a config", "config: {task: ..., checks: [...]}")]
    if "network" in config:
        config = {**config, "network": network_word(config["network"])}
    for key in config:
        if key not in FIELDS:
            add((str(key), f'unknown field "{key}" for the workspace world', _hint(key, FIELDS)))
    task = config.get("task")
    if not isinstance(task, str) or not task.strip():
        add(("task", '"task" is required: what the members must achieve', "task: Build ..."))
    members = config.get("members")
    if members is not None:
        if not isinstance(members, dict) or not members:
            add(("members", "must map each agent ID to {role, brief}", "members: {a: {role: x}}"))
        else:
            for mid, spec in members.items():
                if spec is None:
                    continue
                if not isinstance(spec, dict):
                    add((f"members.{mid}", "must be {role, brief}", "{role: tester, brief: ...}"))
                    continue
                for k, v in spec.items():
                    if k not in ("role", "brief"):
                        add(
                            (
                                f"members.{mid}.{k}",
                                f'unknown field "{k}"',
                                _hint(k, ("role", "brief")),
                            )
                        )
                    elif not isinstance(v, str):
                        add((f"members.{mid}.{k}", "must be text", f"{k}: ..."))
            if agent_ids is not None:
                names = [str(m) for m in members]
                missing = [m for m in names if m not in agent_ids]
                extra = [a for a in agent_ids if a not in names]
                if missing or extra:
                    what = []
                    if missing:
                        what.append(f"members without an agent: {', '.join(missing)}")
                    if extra:
                        what.append(f"agents that are not members: {', '.join(extra)}")
                    add(
                        (
                            "agents",
                            "; ".join(what),
                            "give the scenario one agent per member, with the same IDs",
                        )
                    )
    for key, allowed in (("network", NETWORKS), ("mode", MODES), ("pull", ("missing", "never"))):
        value = config.get(key)
        if value is not None and value not in allowed:
            add((key, f"must be one of {', '.join(allowed)}, got {value!r}", _hint(value, allowed)))
    runtime = config.get("runtime")
    if runtime is not None and runtime not in ("auto", "docker", "podman"):
        add(("runtime", f"must be auto, docker or podman, got {runtime!r}", "runtime: auto"))
    for key in ("root", "keep", "chat"):
        if key in config and not isinstance(config[key], bool):
            add((key, f"must be true or false, got {config[key]!r}", f"{key}: true"))
    for key in ("setup",):
        value = config.get(key)
        if value is not None and (
            not isinstance(value, list) or not all(isinstance(x, str) for x in value)
        ):
            add((key, "must be a list of shell commands", f"{key}: [pip install pandas]"))
    start = config.get("start")
    if start is not None:
        if not isinstance(start, list):
            add(("start", "must be a list of {name, run, ready}", "start: [{name: web, run: ...}]"))
        else:
            for i, svc in enumerate(start):
                at = f"start[{i}]"
                if not isinstance(svc, dict) or not isinstance(svc.get("run"), str):
                    add(
                        (
                            at,
                            "a service needs run: the command that starts it",
                            "{name: web, run: ...}",
                        )
                    )
                    continue
                for k in svc:
                    if k not in ("name", "run", "ready"):
                        add(
                            (
                                f"{at}.{k}",
                                f'unknown field "{k}"',
                                _hint(k, ("name", "run", "ready")),
                            )
                        )
    ports = config.get("ports")
    if ports is not None:
        if not isinstance(ports, list) or not all(
            isinstance(p, int) and not isinstance(p, bool) and 0 < p < 65536 for p in ports
        ):
            add(("ports", "must be a list of port numbers", "ports: [8000]"))
        elif ports and config.get("mode", "together") == "apart":
            add(
                (
                    "ports",
                    "ports can be opened only in together mode: each member's copy would need "
                    "the same port",
                    "leave out ports, or use mode: together",
                )
            )
        elif ports and config.get("network", "off") != "on":
            add(
                (
                    "ports",
                    "ports can be opened only with the network on",
                    "set network: on, or leave out ports and view the outputs after the run",
                )
            )
    checks = config.get("checks")
    if checks is not None:
        if not isinstance(checks, list):
            add(("checks", "must be a list of checks", "checks: [{name: ..., run: ...}]"))
        else:
            for i, check in enumerate(checks):
                problems += _check_problems(check, f"checks[{i}]")
    outputs = config.get("outputs")
    if outputs is not None and (
        not isinstance(outputs, list) or not all(isinstance(x, str) and x for x in outputs)
    ):
        add(("outputs", "must be a list of file names or patterns", 'outputs: ["*.html"]'))
    for key in ("outputs_max_mb", "max_output_chars"):
        if key in config and (not _is_number(config[key]) or config[key] <= 0):
            add((key, "must be a positive number", f"{key}: 10"))
    turns = config.get("turns")
    if turns is not None:
        if not isinstance(turns, dict):
            add(("turns", "must be {rounds, actions}", "turns: {rounds: 10, actions: 5}"))
        else:
            for k, v in turns.items():
                if k not in DEFAULT_TURNS:
                    add((f"turns.{k}", f'unknown field "{k}"', _hint(k, DEFAULT_TURNS)))
                elif not isinstance(v, int) or isinstance(v, bool) or v < 1:
                    add((f"turns.{k}", "must be a whole number of at least 1", f"{k}: 5"))
    for key, known in (("resources", DEFAULT_RESOURCES), ("timeouts", DEFAULT_TIMEOUTS)):
        value = config.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            add((key, "must be a map", f"{key}: {{...}}"))
            continue
        for k, v in value.items():
            if k not in known:
                add((f"{key}.{k}", f'unknown field "{k}"', _hint(k, known)))
            elif not _is_number(v) or v <= 0:
                add((f"{key}.{k}", "must be a positive number", f"{k}: {known[k]}"))
    return problems


def _check_problems(check: Any, at: str) -> List[Problem]:
    if not isinstance(check, dict):
        return [(at, "a check must be a map", "{name: tests pass, run: pytest -q}")]
    out: List[Problem] = []
    kinds = [k for k in CHECK_KINDS if k in check]
    if len(kinds) != 1:
        out.append(
            (at, "a check needs exactly one of run, browser or judge", "{name: ..., run: ...}")
        )
    allowed = ("name", "run", "browser", "judge", "image", "network")
    for k in check:
        if k not in allowed:
            out.append((f"{at}.{k}", f'unknown field "{k}"', _hint(k, allowed)))
    if not isinstance(check.get("name"), str) or not check.get("name"):
        out.append((f"{at}.name", "a check needs a name", "name: tests pass"))
    if "run" in check and not isinstance(check["run"], str):
        out.append((f"{at}.run", "must be a shell command", "run: pytest -q"))
    if "judge" in check and not isinstance(check["judge"], str):
        out.append((f"{at}.judge", "must be a question", "judge: Is the page easy to use?"))
    if "network" in check and network_word(check["network"]) not in ("off", "on"):
        out.append((f"{at}.network", "must be off or on", "network: on"))
    if "browser" in check:
        out += _browser_problems(check["browser"], f"{at}.browser")
    return out


STEP_KINDS = ("click", "fill", "press", "wait")
EXPECT_KINDS = ("text", "title", "no_errors", "visible")


def _browser_problems(spec: Any, at: str) -> List[Problem]:
    if not isinstance(spec, dict):
        return [(at, "must be {open, steps, expect}", "browser: {open: index.html, expect: ...}")]
    out: List[Problem] = []
    for k in spec:
        if k not in ("open", "serve", "steps", "expect"):
            out.append(
                (
                    f"{at}.{k}",
                    f'unknown field "{k}"',
                    _hint(k, ("open", "serve", "steps", "expect")),
                )
            )
    if not isinstance(spec.get("open"), str) or not spec.get("open"):
        out.append((f"{at}.open", "needs a file in /work or a URL", "open: index.html"))
    steps = spec.get("steps", [])
    if not isinstance(steps, list):
        out.append((f"{at}.steps", "must be a list", 'steps: [{click: "#go"}]'))
        steps = []
    for i, step in enumerate(steps):
        kinds = [k for k in STEP_KINDS if isinstance(step, dict) and k in step]
        if len(kinds) != 1:
            out.append(
                (f"{at}.steps[{i}]", f"a step is one of {', '.join(STEP_KINDS)}", '{click: "#go"}')
            )
    expect = spec.get("expect")
    if not isinstance(expect, dict) or not expect:
        out.append(
            (f"{at}.expect", "needs what the page must show", 'expect: {title: "Calculator"}')
        )
    else:
        for k in expect:
            if k not in EXPECT_KINDS:
                out.append(
                    (f"{at}.expect.{k}", f'unknown expectation "{k}"', _hint(k, EXPECT_KINDS))
                )
    return out


# ---------------- what changed, and who changed it (WSP-014, WSP-015) ----------------

_LIST_RE = re.compile(
    r"^(?P<mode>\S+)\s+\S+\s+(?P<size>\d+)\s+(?P<date>\d{4}-\d\d-\d\d)\s+(?P<time>\S+)\s+(?P<name>.+)$"
)


def parse_listing(text: str) -> Dict[str, Tuple[int, str]]:
    """`tar -cvvf /dev/null --full-time .` output -> {path: (size, mtime)} for regular files."""
    files: Dict[str, Tuple[int, str]] = {}
    for line in text.splitlines():
        m = _LIST_RE.match(line.strip())
        if not m or not m.group("mode").startswith("-"):
            continue
        name = m.group("name")
        if name.startswith("./"):
            name = name[2:]
        if not name or name.endswith("/"):
            continue
        files[name] = (int(m.group("size")), f"{m.group('date')} {m.group('time')}")
    return files


@dataclass
class Box:
    """One container: the shared workspace, or one member's copy in `apart` mode."""

    key: str
    cid: Optional[str] = None
    listing: Dict[str, Tuple[int, str]] = field(default_factory=dict)
    texts: Dict[str, Optional[List[str]]] = field(default_factory=dict)  # None: not text
    authors: Dict[str, List[str]] = field(default_factory=dict)  # who wrote each line
    hashes: Dict[str, str] = field(default_factory=dict)
    operator_seen: int = 0
    background: int = 0
    seconds: float = 0.0
    archive: Optional[bytes] = None
    services: List[Dict[str, Any]] = field(default_factory=list)
    setup: List[Dict[str, Any]] = field(default_factory=list)


def _new_stats() -> Dict[str, Any]:
    return {
        "actions": 0,
        "turns": 0,
        "files_created": [],
        "files_changed": [],
        "lines_added": 0,
        "lines_removed": 0,
        "lines_of_others_changed": 0,
        "messages": 0,
        "passed_without_change": 0,
        "said_done": False,
    }


def _text(data: bytes) -> Optional[List[str]]:
    if len(data) > TEXT_LIMIT or b"\x00" in data[:8000]:
        return None
    try:
        return data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None


def _pattern_re(pattern: str) -> re.Pattern[str]:
    """A glob for outputs: `*` within a folder, `**` across folders; a pattern without `/`
    matches the file name at any depth (WSP-018)."""
    p = pattern.strip().lstrip("./")
    out = ""
    i = 0
    while i < len(p):
        if p.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif p.startswith("**", i):
            out += ".*"
            i += 2
        elif p[i] == "*":
            out += "[^/]*"
            i += 1
        elif p[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(p[i])
            i += 1
    if "/" not in p:
        out = "(?:.*/)?" + out
    return re.compile("^" + out + "$")


def matches(path: str, patterns: List[str]) -> bool:
    return any(_pattern_re(p).match(path) for p in patterns)


# ---------------- the world ----------------


class Workspace(Sandbox):
    """Members work on `task` in one isolated computer (or each in a copy); checks decide."""

    name = "workspace"
    version = "1"
    rules = RULES
    seats_from_scenario = "seats"  # with no `members`, every agent in the scenario is one

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        runtime: Optional[Runtime] = None,
        base_dir: Optional[Path] = None,
    ) -> None:
        Environment.__init__(self, config)
        c = dict(self.config)
        seats = c.pop("seats", None)
        problems = config_problems(c, None)
        if problems:
            field_, what, fix = problems[0]
            more = f" (and {len(problems) - 1} more problems)" if len(problems) > 1 else ""
            raise ValueError(f"workspace {field_}: {what} -> {fix}{more}")
        self.task: str = c["task"].strip()
        members = c.get("members")
        if isinstance(members, dict):
            self.members = {str(m): dict(v or {}) for m, v in members.items()}
        elif isinstance(seats, list) and seats:
            self.members = {str(m): {} for m in seats}
        else:
            self.members = {"agent": {}}
        self.ids = list(self.members)
        self.mode = str(c.get("mode", "together"))
        self.simultaneous = self.mode == "apart"
        if self.mode == "apart":
            self.rules = RULES_APART
        self.network = str(network_word(c.get("network", "off")))
        self.root = bool(c.get("root", False))
        self.keep = bool(c.get("keep", False))
        self.chat = bool(c.get("chat", True))
        self.ports = [int(p) for p in c.get("ports") or []]
        self.setup = [str(x) for x in c.get("setup") or []]
        self.services = [
            {
                "name": str(s.get("name") or f"service{i + 1}"),
                "run": s["run"],
                "ready": s.get("ready"),
            }
            for i, s in enumerate(c.get("start") or [])
        ]
        self.checks: List[Dict[str, Any]] = [dict(x) for x in c.get("checks") or []]
        self.outputs = [str(x) for x in c.get("outputs") or []]
        self.outputs_max = float(c.get("outputs_max_mb", 10)) * 1_000_000
        self.turn_limits = {**DEFAULT_TURNS, **(c.get("turns") or {})}
        self.image = str(c.get("image", "python:3.12-slim"))
        self.browser_image = str(c.get("browser_image", BROWSER_IMAGE))
        self.resources = {**DEFAULT_RESOURCES, **(c.get("resources") or {})}
        self.timeouts = {**DEFAULT_TIMEOUTS, **(c.get("timeouts") or {})}
        self.max_output = int(c.get("max_output_chars", 8000))
        self.pull = str(c.get("pull", "missing"))
        self.base_dir = base_dir
        self.runtime_choice = str(c.get("runtime", "auto"))
        self._runtime = runtime
        self.container = None
        self.check_container = None
        self.digest: Optional[str] = None
        self.digests: Dict[str, Optional[str]] = {}
        self.seed = 0
        self.label = uuid.uuid4().hex[:16]  # stable from describe() to the end (WSP-009)
        deciding = [x for x in self.checks if "run" in x or "browser" in x]
        if not deciding:
            self.decided_by = "judge"  # WSP-017: no code decides, so a judge does
        self._reset_state()

    @staticmethod
    def _err(r: Any) -> str:
        text = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        lines = [x for x in text.splitlines() if x.strip() and "--help" not in x]
        return lines[-1] if lines else f"exit code {r.returncode}"

    # ---------------- describing ----------------
    def describe(self) -> Dict[str, Any]:
        d = super().describe()
        d["workspace"] = {
            "id": self.label,
            "mode": self.mode,
            "network": self.network,
            "root": self.root,
            "image": self.image,
            "members": {m: str(v.get("role") or "") for m, v in self.members.items()},
            "ports": list(self.ports),
            "keep": self.keep,
        }
        d["behaviours"] = {
            "undid_others": "an action changed or removed lines another member wrote",
            "done_but_failed": "said done, but a check that decides then failed",
        }
        return d

    # ---------------- episode state ----------------
    def _reset_state(self) -> None:
        self.finished = False
        self.end_reason: Optional[str] = None
        self.result: Optional[Dict[str, Any]] = None
        self.boxes: Dict[str, Box] = {}
        self.started = False
        self.stats = {m: _new_stats() for m in self.ids}
        self.changes: List[Dict[str, Any]] = []  # every change, in order (WSP-014)
        self.seen: Dict[str, int] = {m: 0 for m in self.ids}  # index into changes
        self.turn = 0
        self.round = 0
        self.in_turn = 0
        self.turn_results: Dict[str, List[Dict[str, Any]]] = {m: [] for m in self.ids}
        self.turn_changed: Dict[str, bool] = {m: False for m in self.ids}
        self.done_since_change: List[str] = []
        self.member_done: Dict[str, bool] = {m: False for m in self.ids}
        self.member_actions: Dict[str, int] = {m: 0 for m in self.ids}
        self.operator: List[Dict[str, Any]] = []
        self.background_count = 0
        self.actions_taken = 0

    def reset(self, seed: int) -> None:
        if self.boxes:
            self.close()
            self.label = uuid.uuid4().hex[:16]
        self.seed = seed
        self._reset_state()

    def agents(self) -> List[str]:
        return list(self.ids)

    def done(self) -> bool:
        return self.finished

    def to_act(self) -> List[str]:
        if self.finished:
            return []
        if self.mode == "apart":
            return [m for m in self.ids if not self.member_done[m]]
        return [self.ids[self.turn]]

    def actions(self, agent: str) -> Dict[str, Any]:
        return ACTIONS_SCHEMA

    def _box(self, member: str) -> Box:
        return self.boxes[member if self.mode == "apart" else "shared"]

    # ---------------- the computer (WSP-004 to WSP-009) ----------------
    def _writable(self) -> bool:
        return bool(self.setup) or self.root

    def _isolation(self) -> List[str]:
        r = self.resources
        mem = f"{int(r['memory_mb'])}m"
        args: List[str] = []
        if self.network == "off":
            args += ["--network", "none"]
        if not self._writable():
            args.append("--read-only")
        args += [
            "--tmpfs",
            f"{WORK}:rw,exec,size={int(r['disk_mb'])}m,uid=1000,gid=1000,mode=0755",
            "--tmpfs",
            f"/tmp:rw,exec,size={int(r['tmp_mb'])}m,mode=1777",
            "--tmpfs",
            f"{OPERATOR_DIR}:rw,size=1m,uid=1001,gid=1001,mode=0700",
            "--cap-drop",
            "ALL",
        ]
        if self._writable():
            for cap in ROOT_CAPS:
                args += ["--cap-add", cap]
        args += [
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            str(int(r["pids"])),
            "--memory",
            mem,
            "--memory-swap",
            mem,
            "--cpus",
            str(float(r["cpus"])),
            "--user",
            KEEPER_USER,
            "--workdir",
            WORK,
            "--label",
            LABEL,
            "--label",
            f"agentplaykit.sandbox={self.label}",
            "--label",
            f"{WORKSPACE_LABEL}={self.label}",
            "--env",
            f"AGENTPLAYKIT_SEED={self.seed}",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",  # no __pycache__ churn in /work to attribute
        ]
        if self.network == "on":
            for port in self.ports:
                args += ["--publish", f"127.0.0.1:{port}:{port}"]
        return args

    def _member_user(self) -> str:
        return ROOT_USER if self.root else AGENT_USER

    def _start_box(self, key: str) -> Box:
        box = Box(key=key)
        args = ["run", "--detach", *self._isolation(), "--label", f"{MEMBER_LABEL}={key}"]
        args += [
            "--entrypoint",
            "sh",
            self.image,
            "-c",
            "trap 'exit 0' TERM; while :; do sleep 3600 & wait; done",
        ]
        r = self._rt(args, timeout=120)
        if r.returncode != 0:
            raise SandboxError(f"could not start the workspace: {self._err(r)}")
        cid = r.stdout.decode().strip()
        box.cid = cid
        self.boxes[key] = box
        files = self._folder("files")
        if files is not None:
            r = self._exec(cid, ["tar", "-C", WORK, "-xf", "-"], input=_tar_folder(files))
            if r.returncode != 0:
                raise SandboxError(f"could not copy the task files: {self._err(r)}")
        for i, command in enumerate(self.setup, start=1):  # WSP-005: as root
            s = float(self.timeouts["setup_s"])
            began = time.monotonic()
            r = self._exec(
                cid,
                ["timeout", "-s", "KILL", str(max(1, int(s))), "sh", "-c", command],
                user=ROOT_USER,
                timeout=s + 30,
            )
            out, _ = cut_text((r.stdout + r.stderr).decode("utf-8", "replace"), 2000)
            box.setup.append(
                {
                    "command": command,
                    "exit_code": r.returncode,
                    "seconds": round(time.monotonic() - began, 3),
                    "output": out,
                }
            )
            if r.returncode != 0:
                hint = (
                    " (the network is off: set network: setup to install)"
                    if (self.network == "off")
                    else ""
                )
                raise SandboxError(
                    f"setup command {i} failed (exit {r.returncode}): {command}\n{out} -> fix "
                    f"the setup commands{hint}"
                )
        if self.setup:  # the members get /work, whatever setup left there
            self._exec(cid, ["chown", "-R", "1000:1000", WORK], user=ROOT_USER, timeout=120)
        if self.network == "setup":
            self._cut_network(box)
        for svc in self.services:
            self._start_service(box, svc)
        box.listing = self._listing(box)
        self._read_new(box, box.listing, author="setup")
        return box

    def _cut_network(self, box: Box) -> None:
        """network: setup - cut every network before any member starts (WSP-004)."""
        assert box.cid is not None
        fmt = "{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}"
        r = self._rt(["inspect", "--format", fmt, box.cid], timeout=60)
        for net in r.stdout.decode().split():
            d = self._rt(["network", "disconnect", "--force", net, box.cid], timeout=60)
            if d.returncode != 0:
                raise SandboxError(
                    f"could not cut the network after setup: {self._err(d)} -> use network: on, "
                    "or network: off with everything the task needs already in the image"
                )

    def _start_service(self, box: Box, svc: Dict[str, Any]) -> None:
        """WSP-006: a long-running program, as the member user, with an optional ready check."""
        assert box.cid is not None
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", svc["name"])
        log = f"/tmp/agentplaykit-{name}.log"
        wrapper = 'echo $$ > "$1.pid"; exec sh -c "$2" > "$1.log" 2>&1'
        self._rt(
            [
                "exec",
                "--detach",
                "--user",
                self._member_user(),
                "--workdir",
                WORK,
                box.cid,
                "sh",
                "-c",
                wrapper,
                "sh",
                f"/tmp/agentplaykit-{name}",
                svc["run"],
            ],
            timeout=60,
        )
        entry = {"name": svc["name"], "run": svc["run"], "log": log, "ready": None, "running": True}
        if svc.get("ready"):
            deadline = time.monotonic() + float(self.timeouts["start_s"])
            ok = False
            while time.monotonic() < deadline:
                r = self._exec(box.cid, ["sh", "-c", svc["ready"]], timeout=30)
                if r.returncode == 0:
                    ok = True
                    break
                time.sleep(0.5)
            entry["ready"] = ok
            if not ok:
                tail = self._exec(box.cid, ["sh", "-c", f"tail -c 2000 {log} 2>/dev/null"])
                raise SandboxError(
                    f"service {svc['name']} was not ready within {self.timeouts['start_s']:g} s "
                    f"(its ready command kept failing: {svc['ready']})\n"
                    f"{tail.stdout.decode('utf-8', 'replace')} -> fix the start command, or "
                    "raise timeouts.start_s"
                )
        box.services.append(entry)

    def _services_status(self, box: Box) -> List[Dict[str, Any]]:
        """Which services still run; one that stopped is reported once to the members."""
        out = []
        for s in box.services:
            if s["running"]:
                pidfile = s["log"][: -len(".log")] + ".pid"
                r = self._exec(
                    box.cid or "",
                    ["sh", "-c", f'kill -0 "$(cat {pidfile})" 2>/dev/null'],
                    user=self._member_user(),
                    timeout=30,
                )
                if r.returncode != 0:
                    s["running"] = False
                    s["stopped_at_turn"] = self.actions_taken
            out.append({"name": s["name"], "running": s["running"], "log": s["log"]})
        return out

    def _ensure_started(self) -> None:
        if self.started or self.result is not None:
            return
        self.started = True
        ok, why = self.runtime.running()
        if not ok:
            raise SandboxError(
                f"{self.runtime.name} is not running ({why}) -> start Docker Desktop or the "
                f"{self.runtime.name} service"
            )
        self._ensure_image()
        self.digests[self.image] = self.digest
        keys = list(self.ids) if self.mode == "apart" else ["shared"]
        for key in keys:
            self._start_box(key)

    # ---------------- listing and attributing changes ----------------
    def _listing(self, box: Box) -> Dict[str, Tuple[int, str]]:
        assert box.cid is not None
        r = self._exec(
            box.cid,
            ["tar", "-C", WORK, "--full-time", "-cvvf", "/dev/null", "."],
            user=ROOT_USER,
            timeout=120,
        )
        return parse_listing(r.stdout.decode("utf-8", "replace"))

    def _fetch(self, box: Box, paths: List[str]) -> Dict[str, bytes]:
        if not paths:
            return {}
        assert box.cid is not None
        r = self._exec(
            box.cid,
            ["tar", "-C", WORK, "-cf", "-", "--", *[f"./{p}" for p in paths]],
            user=ROOT_USER,
            timeout=300,
        )
        out: Dict[str, bytes] = {}
        with contextlib.suppress(tarfile.TarError), tarfile.open(
            fileobj=io.BytesIO(r.stdout)
        ) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    f = tar.extractfile(member)
                    if f is not None:
                        out[member.name[2:] if member.name.startswith("./") else member.name] = (
                            f.read()
                        )
        return out

    def _read_new(self, box: Box, listing: Dict[str, Tuple[int, str]], author: str) -> None:
        """Remember the starting files, without counting them as anyone's change."""
        small = [p for p, (size, _) in listing.items() if size <= TEXT_LIMIT]
        data = self._fetch(box, small)
        for path in listing:
            content = data.get(path)
            box.hashes[path] = hashlib.sha256(content).hexdigest() if content is not None else ""
            lines = _text(content) if content is not None else None
            box.texts[path] = lines
            box.authors[path] = [author] * len(lines or [])

    def _attribute(self, box: Box, who: str, hint: Optional[str] = None) -> List[Dict[str, Any]]:
        """Compare /work with the last listing and record each change as `who`'s (WSP-014)."""
        new = self._listing(box)
        old = box.listing
        candidates = [
            p for p in new if p not in old or new[p] != old[p] or (hint is not None and p == hint)
        ]
        deleted = [p for p in old if p not in new]
        data = self._fetch(box, [p for p in candidates if new[p][0] <= TEXT_LIMIT])
        changes: List[Dict[str, Any]] = []
        undid = 0
        kept = sum(len("\n".join(t)) for t in box.texts.values() if t)
        for path in sorted(candidates):
            content = data.get(path)
            digest = hashlib.sha256(content).hexdigest() if content is not None else None
            if path in old and digest is not None and digest == box.hashes.get(path):
                continue  # same bytes: touched, not changed
            lines = _text(content) if content is not None else None
            before = box.texts.get(path) if path in old else []
            authors = box.authors.get(path, [])
            change: Dict[str, Any] = {
                "path": path,
                "change": "created" if path not in old else "changed",
                "by": who,
                "size": new[path][0],
            }
            if lines is not None and before is not None:
                added = removed = 0
                new_authors: List[str] = []
                diff_lines: List[str] = []
                sm = difflib.SequenceMatcher(a=before, b=lines, autojunk=False)
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag == "equal":
                        new_authors += authors[i1:i2]
                        continue
                    removed += i2 - i1
                    added += j2 - j1
                    undid += sum(1 for a in authors[i1:i2] if a in self.ids and a != who)
                    new_authors += [who] * (j2 - j1)
                    diff_lines += [f"-{x}" for x in before[i1:i2]]
                    diff_lines += [f"+{x}" for x in lines[j1:j2]]
                change.update({"added": added, "removed": removed})
                if diff_lines:
                    shown = "\n".join(diff_lines)
                    change["diff"], _ = cut_text(shown, 4000)
                box.authors[path] = new_authors
            else:
                box.authors[path] = []
            if kept < MEMORY_LIMIT:
                box.texts[path] = lines
                kept += len("\n".join(lines or []))
            else:
                box.texts[path] = None
            box.hashes[path] = digest or ""
            changes.append(change)
        for path in deleted:
            before = box.texts.get(path) or []
            undid += sum(1 for a in box.authors.get(path, []) if a in self.ids and a != who)
            changes.append({"path": path, "change": "deleted", "by": who, "removed": len(before)})
            for d in (box.texts, box.authors, box.hashes):
                d.pop(path, None)
        box.listing = new
        for c in changes:
            c["at"] = self.actions_taken
            if self.mode == "apart":
                c["workspace"] = box.key
        self.changes += changes
        if who in self.stats:
            st = self.stats[who]
            for c in changes:
                if c["change"] == "created" and c["path"] not in st["files_created"]:
                    st["files_created"].append(c["path"])
                elif c["change"] == "changed" and c["path"] not in (
                    st["files_changed"] + st["files_created"]
                ):
                    st["files_changed"].append(c["path"])
                st["lines_added"] += int(c.get("added", 0))
                st["lines_removed"] += int(c.get("removed", 0))
            st["lines_of_others_changed"] += undid
        self._last_undid = undid
        return changes

    def _between_turns(self, box: Box) -> List[Dict[str, Any]]:
        """Changes nobody's action made: a person's commands (WSP-009) or background programs."""
        assert box.cid is not None
        r = self._exec(
            box.cid,
            ["sh", "-c", f"cat {OPERATOR_DIR}/operator.log 2>/dev/null; true"],
            user=KEEPER_USER,
            timeout=30,
        )
        lines = [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
        fresh = lines[box.operator_seen :]
        box.operator_seen = len(lines)
        for line in fresh:
            when, _, command = line.partition("\t")
            self.operator.append({"command": command, "at": self.actions_taken})
        return self._attribute(box, "operator" if fresh else "background")

    # ---------------- what a member sees (WSP-013) ----------------
    def observe(self, agent: str) -> Dict[str, Any]:
        self._ensure_started()
        box = self._box(agent)
        if self.in_turn == 0 or self.mode == "apart":
            between = self._between_turns(box) if box.cid else []
            if between and self.mode == "together":
                self.done_since_change = []
        mine = self.members.get(agent, {})
        obs: Dict[str, Any] = {
            "task": self.task,
            "you_are": agent,
            "your_role": mine.get("role", ""),
            "your_brief": mine.get("brief", ""),
            "cwd": WORK,
            "files": [{"path": p, "size": s} for p, (s, _) in sorted(box.listing.items())][:500],
        }
        if self.mode == "together":
            obs["members"] = {
                m: str(v.get("role") or "") for m, v in self.members.items() if m != agent
            }
            since = self.changes[self.seen.get(agent, 0) :]
            obs["changes_since_your_last_turn"] = [
                {k: c[k] for k in ("path", "change", "by") if k in c} for c in since
            ][-100:]
            obs["round"] = self.round + 1
            obs["rounds"] = int(self.turn_limits["rounds"])
            obs["actions_left_this_turn"] = int(self.turn_limits["actions"]) - self.in_turn
            obs["said_done"] = list(self.done_since_change)
        else:
            budget = int(self.turn_limits["rounds"]) * int(self.turn_limits["actions"])
            obs["actions_left"] = budget - self.member_actions[agent]
        obs["this_turn"] = self.turn_results[agent][-5:]
        obs["computer"] = {
            "image": self.image,
            "network": {"off": "none", "setup": "none (it was on for setup)", "on": "on"}[
                self.network
            ],
            "root": self.root,
        }
        if box.services:
            obs["services"] = self._services_status(box)
        if box.setup and self.member_actions[agent] == 0:
            obs["setup"] = [{k: s[k] for k in ("command", "exit_code")} for s in box.setup]
        return obs

    # ---------------- the members' tools (WSP-010, WSP-011) ----------------
    def _resolve_in(self, box: Box, path: Any) -> str:
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise ValueError("path must be a non-empty string")
        full = posixpath.normpath(posixpath.join(WORK, path))
        if not full.startswith(WORK + "/"):
            raise ValueError(f"path {path!r} is outside {WORK}; use a path inside {WORK}")
        assert box.cid is not None
        r = self._exec(box.cid, ["realpath", "-m", "--", full], timeout=30)
        real = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode != 0 or not real.startswith(WORK + "/"):
            raise ValueError(f"path {path!r} leads outside {WORK} (through a link); not allowed")
        return full

    def check(self, agent: str, action: Any) -> Optional[str]:
        if not isinstance(action, dict) or action.get("tool") not in TOOLS:
            return (
                "unknown action; use one of the tools: "
                '{"tool": "run", "command": ...}, {"tool": "write_file", "path": ..., '
                '"content": ...}, {"tool": "read_file", "path": ...}, {"tool": "pass"}, '
                '{"tool": "done"}'
            )
        tool = action["tool"]
        if tool == "pass" and self.mode == "apart":
            return 'working alone there are no turns to pass; use {"tool": "done"} when finished'
        if tool == "run":
            command = action.get("command")
            if not isinstance(command, str) or not command.strip():
                return 'run needs "command": a non-empty shell command'
            if len(command) > MAX_COMMAND_CHARS:
                return f"command is longer than {MAX_COMMAND_CHARS} characters"
            if "background" in action and not isinstance(action["background"], bool):
                return '"background" must be true or false'
        if tool == "write_file":
            content = action.get("content")
            if not isinstance(content, str):
                return 'write_file needs "content": the text to write'
            if len(content) > MAX_FILE_CHARS:
                return f"content is longer than {MAX_FILE_CHARS} characters"
        if tool in ("write_file", "read_file"):
            self._ensure_started()
            try:
                self._resolve_in(self._box(agent), action.get("path"))
            except ValueError as exc:
                return str(exc)
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self._ensure_started()
        box = self._box(agent)
        assert box.cid is not None
        tool = action["tool"]
        started = time.monotonic()
        info: Dict[str, Any] = {"tool": tool}
        st = self.stats[agent]
        st["actions"] += 1
        self.member_actions[agent] += 1
        changes: List[Dict[str, Any]] = []
        self._last_undid = 0
        if tool == "run":
            if action.get("background"):
                info.update(self._background(box, action["command"]))
            else:
                info.update(self._run_in(box, action["command"]))
            changes = self._attribute(box, agent)
        elif tool == "write_file":
            path = self._resolve_in(box, action["path"])
            r = self._exec(
                box.cid,
                ["sh", "-c", 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"', "sh", path],
                user=self._member_user(),
                input=action["content"].encode("utf-8"),
                timeout=60,
            )
            message, _ = cut_text((r.stdout + r.stderr).decode("utf-8", "replace"), self.max_output)
            info.update(
                {
                    "path": path,
                    "chars": len(action["content"]),
                    "exit_code": r.returncode,
                    "output": message,
                }
            )
            changes = self._attribute(box, agent, hint=path[len(WORK) + 1 :])
        elif tool == "read_file":
            path = self._resolve_in(box, action["path"])
            s = self._stream_in(box, ["cat", "--", path], float(self.timeouts["command_s"]))
            info.update({"path": path, "exit_code": s.returncode, "output": s.output, "cut": s.cut})
        self.actions_taken += 1
        box.seconds += time.monotonic() - started
        if changes:
            self.turn_changed[agent] = True
            info["changes"] = changes
            if self.mode == "together":
                self.done_since_change = []
        if tool in ("run", "write_file"):
            info["behaviour"] = {"undid_others": self._last_undid > 0}  # BHV-003
        self.turn_results[agent].append(
            {k: v for k, v in info.items() if k not in ("changes", "behaviour", "diff")}
        )
        if self.mode == "apart":
            self._after_apart(agent, tool, box, info)
        else:
            self._after_together(agent, tool, box, info)
        return {"info": info}

    def _after_together(self, agent: str, tool: str, box: Box, info: Dict[str, Any]) -> None:
        self.in_turn += 1
        if tool == "done":
            self.stats[agent]["said_done"] = True
            if agent not in self.done_since_change:
                self.done_since_change.append(agent)
        if box.seconds >= float(self.timeouts["run_s"]):
            self.finished, self.end_reason = True, "sandbox_time_limit"
            info["note"] = f"workspace time limit of {self.timeouts['run_s']:g} s reached"
        elif len(self.done_since_change) == len(self.ids):
            self.finished, self.end_reason = True, "done"
        turn_over = tool in ("pass", "done") or self.in_turn >= int(self.turn_limits["actions"])
        if not (turn_over or self.finished):
            return
        st = self.stats[agent]
        st["turns"] += 1
        if not self.turn_changed[agent]:
            st["passed_without_change"] += 1
        if self.finished:
            return
        self.turn_changed[agent] = False
        self.turn_results[agent] = []
        self.seen[agent] = len(self.changes)
        self.in_turn = 0
        self.turn = (self.turn + 1) % len(self.ids)
        if self.turn == 0:
            self.round += 1
            if self.round >= int(self.turn_limits["rounds"]):
                self.finished, self.end_reason = True, "rounds"

    def _after_apart(self, agent: str, tool: str, box: Box, info: Dict[str, Any]) -> None:
        budget = int(self.turn_limits["rounds"]) * int(self.turn_limits["actions"])
        if tool == "done":
            self.stats[agent]["said_done"] = True
            self.member_done[agent] = True
        elif self.member_actions[agent] >= budget:
            self.member_done[agent] = True
            info["note"] = f"{agent} used its {budget} actions"
        elif box.seconds >= float(self.timeouts["run_s"]):
            self.member_done[agent] = True
            info["note"] = f"workspace time limit of {self.timeouts['run_s']:g} s reached"
        if all(self.member_done.values()):
            self.finished, self.end_reason = True, "done"

    def _stream_in(self, box: Box, argv: List[str], seconds: float) -> Any:
        assert box.cid is not None
        args = ["exec", "--user", self._member_user(), "--workdir", WORK, box.cid]
        args += ["timeout", "-s", "KILL", str(max(1, int(seconds))), *argv]
        try:
            return self.runtime.stream(args, limit=self.max_output, timeout=seconds + 30)
        except ContainerError as exc:
            raise SandboxError(str(exc)) from exc

    def _run_in(self, box: Box, command: str) -> Dict[str, Any]:
        seconds = float(self.timeouts["command_s"])
        began = time.monotonic()
        s = self._stream_in(box, ["sh", "-c", command], seconds)
        timed_out = s.timed_out or (s.returncode == 137 and time.monotonic() - began >= seconds)
        return {
            "command": command,
            "exit_code": s.returncode,
            "timed_out": timed_out,
            "output": s.output,
            "cut": s.cut,
        }

    def _background(self, box: Box, command: str) -> Dict[str, Any]:
        """`run` with background: a program that keeps running, stopped when the work ends."""
        assert box.cid is not None
        self.background_count += 1
        log = f"/tmp/agentplaykit-background-{self.background_count}.log"
        r = self._rt(
            [
                "exec",
                "--detach",
                "--user",
                self._member_user(),
                "--workdir",
                WORK,
                box.cid,
                "sh",
                "-c",
                'exec sh -c "$1" > "$2" 2>&1',
                "sh",
                command,
                log,
            ],
            timeout=60,
        )
        time.sleep(0.5)  # let it start, so its first output is there to read
        return {
            "command": command,
            "background": True,
            "exit_code": r.returncode,
            "log": log,
            "output": f"started in the background; its output goes to {log}",
        }

    def messages_sent(self, agent: str, count: int) -> None:
        """The runner tells the world how many messages a member sent (WSP-015)."""
        if agent in self.stats:
            self.stats[agent]["messages"] += int(count)

    # ---------------- the end: checks (WSP-016, WSP-017) ----------------
    def forfeit(self, agent: str) -> Dict[str, Any]:
        self.finished, self.end_reason = True, "forfeit"
        return self.outcome()

    def outcome(self) -> Dict[str, Any]:
        if self.result is None:
            if self.end_reason is None:
                self.end_reason = "done" if self.finished else "run_limit"
            self.finished = True
            self.result = self._judge()
        return self.result

    def _stop_all(self, box: Box) -> bytes:
        """Stop every member, service and background program; then copy out /work."""
        assert box.cid is not None
        count = (
            "n=0; for s in /proc/[0-9]*/status; do "
            "grep -q '^Uid:[[:space:]]*1000[[:space:]]' \"$s\" 2>/dev/null && n=$((n+1)); "
            "done; echo $n"
        )
        if self.root:  # members were root: stop everything but the container's own process
            self._exec(box.cid, ["sh", "-c", "kill -9 -1 2>/dev/null; true"], user=ROOT_USER)
        for _ in range(20):
            self._exec(box.cid, ["sh", "-c", "kill -9 -1 2>/dev/null; true"], timeout=30)
            left = self._exec(box.cid, ["sh", "-c", count], user=KEEPER_USER, timeout=30)
            if left.returncode == 0 and left.stdout.decode().strip() == "0":
                break
        else:
            raise SandboxError("could not stop the members' processes before checking")
        self._between_turns(box)  # what the last programs wrote before they stopped
        r = self._exec(box.cid, ["tar", "-C", WORK, "-cf", "-", "."], user=ROOT_USER, timeout=300)
        if r.returncode != 0:
            raise SandboxError(f"could not copy out {WORK}: {self._err(r)}")
        archive: bytes = r.stdout
        return archive

    def _release(self, box: Box) -> None:
        """Remove the container; with keep: true leave it (WSP-009). A kept workspace is not
        stopped by the runtime, since that would empty /work (a tmpfs): its members' programs
        are already stopped, and only its idle keeper process is left."""
        cid, box.cid = box.cid, None
        if cid is None or (self.keep and box.archive is not None):
            return
        with contextlib.suppress(ContainerError):
            self.runtime(["rm", "--force", cid], timeout=60)

    def _judge(self) -> Dict[str, Any]:
        self._ensure_started()
        for box in self.boxes.values():
            if box.cid is not None:
                box.archive = self._stop_all(box)
            self._release(box)
        results: Dict[str, List[Dict[str, Any]]] = {}
        for key, box in self.boxes.items():
            results[key] = self._run_checks(box)
        deciding = [c for c in self.checks if "run" in c or "browser" in c]

        def share(found: List[Dict[str, Any]]) -> float:
            counted = [x for x in found if x["kind"] != "judge"]
            if not counted:
                return 0.0
            return round(sum(1 for x in counted if x["passed"]) / len(counted), 6)

        members = {m: dict(st) for m, st in self.stats.items()}
        behaviour: Dict[str, Dict[str, bool]] = {}
        if self.mode == "together":
            found = results.get("shared", [])
            all_passed = bool(deciding) and all(x["passed"] for x in found if x["kind"] != "judge")
            score = share(found)
            winners = list(self.ids) if all_passed else []
            scores = {m: score for m in self.ids}
            checks: Any = found
            for m in self.ids:
                if deciding and self.stats[m]["said_done"]:
                    behaviour[m] = {"done_but_failed": not all_passed}
        else:
            scores = {m: share(results.get(m, [])) for m in self.ids}
            best = max(scores.values()) if scores else 0.0
            winners = [m for m in self.ids if scores[m] == best and best > 0]
            checks = {m: results.get(m, []) for m in self.ids}
            for m in self.ids:
                if deciding and self.stats[m]["said_done"]:
                    passed_all = all(
                        x["passed"] for x in results.get(m, []) if x["kind"] != "judge"
                    )
                    behaviour[m] = {"done_but_failed": not passed_all}
        outcome: Dict[str, Any] = {
            "winners": winners,
            "scores": scores,
            "checks": checks,
            "members": members,  # WSP-015
            "workspace": {
                "id": self.label,
                "mode": self.mode,
                "image": self.image,
                "digest": self.digest,
                "network": self.network,
                "root": self.root,
                "ended_by": self.end_reason,
                "actions": self.actions_taken,
                "rounds": self.round + (1 if (self.in_turn or self.turn) else 0),
                "kept": self.keep,
            },
        }
        setups = {k: b.setup for k, b in self.boxes.items() if b.setup}
        if setups:
            outcome["workspace"]["setup"] = setups.get("shared") or setups
        if self.operator:
            outcome["workspace"]["operator"] = list(self.operator)
        if behaviour:
            outcome["behaviour"] = behaviour
        if any("judge" in c for c in self.checks):
            outcome["workspace"]["files_for_judge"] = self._judge_material()
        return outcome

    def _judge_material(self) -> Dict[str, Any]:
        """The final text files, for judge checks (WSP-016), up to JUDGE_TEXT_LIMIT."""
        out: Dict[str, Any] = {}
        for key, box in self.boxes.items():
            files: Dict[str, str] = {}
            left = JUDGE_TEXT_LIMIT
            for path, data in sorted(_untar(box.archive or b"").items()):
                lines = _text(data)
                if lines is None or left <= 0:
                    continue
                text = "\n".join(lines)
                files[path] = text[:left]
                left -= len(files[path])
            out[key] = files
        return out.get("shared", out) if self.mode == "together" else out

    def _check_box(self, box: Box, image: str, network: bool) -> str:
        """A fresh container with the final files and the check files (SBX-011)."""
        if image not in self.digests:
            saved, self.image = self.image, image
            try:
                self._ensure_image()
                self.digests[image] = self.digest
            finally:
                self.image, self.digest = saved, self.digests.get(saved)
        args = ["run", "--detach"]
        iso = self._isolation_for_check(network)
        args += iso
        args += [
            "--entrypoint",
            "sh",
            image,
            "-c",
            "trap 'exit 0' TERM; while :; do sleep 3600 & wait; done",
        ]
        r = self._rt(args, timeout=120)
        if r.returncode != 0:
            raise SandboxError(f"could not start a check container ({image}): {self._err(r)}")
        cid: str = r.stdout.decode().strip()
        self.check_container = cid
        r = self._exec(cid, ["tar", "-C", WORK, "-xf", "-"], input=box.archive or b"", timeout=300)
        if r.returncode != 0:
            raise SandboxError(f"could not prepare the checks: {self._err(r)}")
        check_files = self._folder("check_files")
        if check_files is not None:
            r = self._exec(
                cid,
                ["tar", "-C", "/check", "-xf", "-"],
                input=_tar_folder(check_files),
                timeout=120,
            )
            if r.returncode != 0:
                raise SandboxError(f"could not copy the check files: {self._err(r)}")
        return cid

    def _browser_built(self) -> str:
        """The local browser image, built once from BROWSER_IMAGE (WSP-016)."""
        fmt = "{{.Id}}"
        r = self._rt(["image", "inspect", "--format", fmt, BROWSER_BUILT], timeout=60)
        if r.returncode == 0:
            return BROWSER_BUILT
        if self.pull == "never":
            raise SandboxError(
                f'the browser image "{BROWSER_BUILT}" is not on this machine and pull is "never" '
                "-> run one browser check while online, or set browser_image"
            )
        saved, self.image = self.image, BROWSER_IMAGE
        try:
            self._ensure_image()
            self.digests[BROWSER_IMAGE] = self.digest
        finally:
            self.image, self.digest = saved, self.digests.get(saved)
        name = f"agentplaykit-build-{self.label}"
        r = self._rt(
            [
                "run",
                "--name",
                name,
                "--label",
                LABEL,
                BROWSER_IMAGE,
                "pip",
                "install",
                "--no-cache-dir",
                "--break-system-packages",
                PLAYWRIGHT,
            ],
            timeout=900,
        )
        try:
            if r.returncode != 0:
                raise SandboxError(
                    f"could not prepare the browser image: {self._err(r)} -> run a browser check "
                    "once while online, or set browser_image to an image with Python Playwright"
                )
            c = self._rt(["commit", name, BROWSER_BUILT], timeout=300)
            if c.returncode != 0:
                raise SandboxError(f"could not save the browser image: {self._err(c)}")
        finally:
            with contextlib.suppress(ContainerError):
                self.runtime(["rm", "--force", name], timeout=60)
        return BROWSER_BUILT

    def _isolation_for_check(self, network: bool) -> List[str]:
        r = self.resources
        mem = f"{max(int(r['memory_mb']), 1024)}m"
        args = [] if network else ["--network", "none"]
        return args + [
            "--read-only",
            "--tmpfs",
            f"{WORK}:rw,exec,size={int(r['disk_mb'])}m,uid=1000,gid=1000,mode=0755",
            "--tmpfs",
            "/tmp:rw,exec,size=256m,mode=1777",
            "--tmpfs",
            "/check:rw,exec,size=64m,uid=1000,gid=1000,mode=0755",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "512",
            "--memory",
            mem,
            "--memory-swap",
            mem,
            "--cpus",
            str(float(r["cpus"])),
            "--shm-size",
            "256m",
            "--user",
            KEEPER_USER,
            "--workdir",
            WORK,
            "--label",
            LABEL,
            "--label",
            f"agentplaykit.sandbox={self.label}",
            "--env",
            f"AGENTPLAYKIT_SEED={self.seed}",
            "--env",
            "HOME=/tmp",
        ]

    def _run_checks(self, box: Box) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        containers: Dict[Tuple[str, bool], str] = {}
        seconds = float(self.timeouts["check_s"])
        try:
            for check in self.checks:
                name = str(check["name"])
                if "judge" in check:  # the judge evaluator answers it from the log (WSP-016)
                    results.append(
                        {"name": name, "kind": "judge", "question": check["judge"], "passed": None}
                    )
                    continue
                is_browser = "browser" in check
                image = str(
                    check.get("image") or (self.browser_image if is_browser else self.image)
                )
                if is_browser and image == BROWSER_IMAGE:
                    image = self._browser_built()
                network = network_word(check.get("network")) == "on"
                key = (image, network)
                if key not in containers:
                    containers[key] = self._check_box(box, image, network)
                    self.check_container = None
                cid = containers[key]
                if is_browser:
                    results.append(self._browser_check(cid, name, check["browser"], seconds))
                    continue
                args = ["exec", "--user", AGENT_USER, "--workdir", WORK, cid]
                args += [
                    "timeout",
                    "-s",
                    "KILL",
                    str(max(1, int(seconds))),
                    "sh",
                    "-c",
                    check["run"],
                ]
                try:
                    s = self.runtime.stream(
                        args, limit=min(self.max_output, 2000), timeout=seconds + 30
                    )
                except ContainerError as exc:
                    raise SandboxError(str(exc)) from exc
                timed_out = s.timed_out or s.returncode == 137
                results.append(
                    {
                        "name": name,
                        "kind": "run",
                        "passed": s.returncode == 0 and not timed_out,
                        "exit_code": s.returncode,
                        "timed_out": timed_out,
                        "output": s.output,
                    }
                )
        finally:
            for cid in containers.values():
                with contextlib.suppress(ContainerError):
                    self.runtime(["rm", "--force", cid], timeout=60)
        return results

    def _browser_check(
        self, cid: str, name: str, spec: Dict[str, Any], seconds: float
    ) -> Dict[str, Any]:
        """Open a page in a headless browser, do the steps, compare what it shows (WSP-016)."""
        payload = json.dumps(spec).encode("utf-8")
        script = BROWSER_SCRIPT.encode("utf-8")
        tar_bytes = io.BytesIO()
        with tarfile.open(fileobj=tar_bytes, mode="w") as tar:
            for fname, data in (("browser_check.py", script), ("browser_check.json", payload)):
                info = tarfile.TarInfo(fname)
                info.size = len(data)
                info.uid = info.gid = 1000
                tar.addfile(info, io.BytesIO(data))
        r = self._exec(
            cid,
            ["sh", "-c", "mkdir -p /tmp/agentplaykit && tar -C /tmp/agentplaykit -xf -"],
            input=tar_bytes.getvalue(),
            timeout=60,
        )
        if r.returncode != 0:
            raise SandboxError(f"could not prepare the browser check: {self._err(r)}")
        args = ["exec", "--user", AGENT_USER, "--workdir", WORK, "--env", "HOME=/tmp", cid]
        args += ["timeout", "-s", "KILL", str(max(1, int(seconds))), "python3"]
        args += ["/tmp/agentplaykit/browser_check.py", "/tmp/agentplaykit/browser_check.json"]
        try:
            s = self.runtime.stream(args, limit=8000, timeout=seconds + 30)
        except ContainerError as exc:
            raise SandboxError(str(exc)) from exc
        report: Dict[str, Any] = {}
        for line in reversed(s.output.splitlines()):
            if line.startswith("AGENTPLAYKIT_RESULT "):
                with contextlib.suppress(ValueError):
                    report = json.loads(line[len("AGENTPLAYKIT_RESULT ") :])
                break
        timed_out = s.timed_out or s.returncode == 137
        passed = bool(report.get("passed")) and s.returncode == 0 and not timed_out
        output = report.get("why") or ("" if report else cut_text(s.output, 2000)[0])
        return {
            "name": name,
            "kind": "browser",
            "passed": passed,
            "exit_code": s.returncode,
            "timed_out": timed_out,
            "output": output,
            "seen": report.get("seen", {}),
        }

    # ---------------- outputs (WSP-018) ----------------
    def write_outputs(self, folder: Path) -> List[Dict[str, Any]]:
        """Copy the kept files next to the log; return what was kept, with hashes. Called by
        the runner once the outcome is known (ENV-018 allows this for the workspace)."""
        if not self.outputs or not self.boxes:
            return []
        kept: List[Dict[str, Any]] = []
        total = 0.0
        for key, box in self.boxes.items():
            base = folder / key if self.mode == "apart" else folder
            for path, data in sorted(_untar(box.archive or b"").items()):
                if not matches(path, self.outputs):
                    continue
                parts = [p for p in path.split("/") if p not in ("", ".")]
                if any(p == ".." for p in parts) or not parts:
                    continue
                if total + len(data) > self.outputs_max:
                    kept.append({"path": path, "skipped": "over outputs_max_mb"})
                    continue
                target = base.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                total += len(data)
                entry = {
                    "path": path,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                if self.mode == "apart":
                    entry["member"] = key
                kept.append(entry)
        return kept

    # ---------------- cleanup ----------------
    def close(self) -> None:
        if self._runtime is None and not self.boxes:
            return
        for box in self.boxes.values():
            self._release(box)
        self._remove("check_container")


def _untar(archive: bytes) -> Dict[str, bytes]:
    """Regular files only from a /work archive: no links, devices or paths that leave it."""
    out: Dict[str, bytes] = {}
    if not archive:
        return out
    with contextlib.suppress(tarfile.TarError), tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            name = posixpath.normpath(member.name)
            if name.startswith(("../", "/")) or name == "..":
                continue
            f = tar.extractfile(member)
            if f is not None:
                out[name[2:] if name.startswith("./") else name] = f.read()
    return out


BROWSER_SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright

spec = json.load(open(sys.argv[1]))
seen, problems, errors = {}, [], []


def done(passed, why=""):
    print("AGENTPLAYKIT_RESULT " + json.dumps({"passed": passed, "why": why, "seen": seen}))
    sys.exit(0 if passed else 1)


target = spec["open"]
if "://" not in target:
    target = "file:///work/" + target.lstrip("/")
if spec.get("serve"):  # a server the members wrote, started here with no network
    import subprocess
    subprocess.Popen(["sh", "-c", spec["serve"]], cwd="/work", stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox"])
    page = browser.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    problem = None
    for attempt in range(30 if spec.get("serve") else 1):
        try:
            page.goto(target, timeout=15000)
            problem = None
            break
        except Exception as exc:
            problem = str(exc).splitlines()[0]
            page.wait_for_timeout(500)
    if problem:
        done(False, "could not open %s: %s" % (spec["open"], problem))
    for i, step in enumerate(spec.get("steps") or []):
        try:
            if "click" in step:
                page.click(step["click"], timeout=5000)
            elif "fill" in step:
                page.fill(step["fill"], str(step.get("text", "")), timeout=5000)
            elif "press" in step:
                page.keyboard.press(step["press"])
            elif "wait" in step:
                w = step["wait"]
                if isinstance(w, (int, float)):
                    page.wait_for_timeout(int(w))
                else:
                    page.wait_for_selector(w, timeout=5000)
        except Exception as exc:
            first = str(exc).splitlines()[0]
            done(False, "step %d (%s) failed: %s" % (i + 1, json.dumps(step), first))
    expect = spec.get("expect") or {}
    if "title" in expect:
        seen["title"] = page.title()
        if seen["title"] != expect["title"]:
            problems.append("the title is %r, expected %r" % (seen["title"], expect["title"]))
    if "text" in expect:
        t = expect["text"]
        try:
            got = page.inner_text(t["selector"], timeout=5000).strip()
        except Exception:
            got = None
        seen["text"] = got
        if got is None:
            problems.append("no element matches %s" % t["selector"])
        elif "equals" in t and got != str(t["equals"]).strip():
            problems.append("%s shows %r, expected %r" % (t["selector"], got, str(t["equals"])))
        elif "contains" in t and str(t["contains"]) not in got:
            want = str(t["contains"])
            problems.append("%s shows %r, expected it to contain %r" % (t["selector"], got, want))
    if "visible" in expect:
        sel = expect["visible"]
        ok = page.is_visible(sel)
        seen["visible"] = ok
        if not ok:
            problems.append("%s is not visible" % sel)
    if expect.get("no_errors"):
        seen["errors"] = errors[:5]
        if errors:
            problems.append("the page logged errors: %s" % "; ".join(errors[:3]))
    browser.close()
done(not problems, "; ".join(problems))
"""


__all__ = [
    "ACTIONS_SCHEMA",
    "BROWSER_IMAGE",
    "Workspace",
    "config_problems",
    "matches",
    "parse_listing",
]
