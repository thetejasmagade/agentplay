# SPDX-License-Identifier: MIT
"""The browser world (SPEC-031): agents use a real headless browser on any web task.

Each member drives a Chromium inside a locked-down container (`mode: apart`, the default, gives
each member its own container, site and browser; `mode: together` shares one). A local site is
served from files or programs in that container, so runs can be offline and repeatable. Real
sites are reached only through a filtering proxy in a second container, on a network with no
other way out, with an allow-list of hosts and read-only requests by default. Every action
leaves evidence: the action, the address before and after, the requests it caused and a
screenshot. Findings keep theirs. Hidden checks score the result when the work ends.

The container plumbing is the workspace's (SPEC-030), which is the sandbox's (SPEC-014,
ADR-0009): the runtime's command-line program through argument lists, no shell on the host.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import re
import tarfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from agentplaykit.core import Environment
from agentplaykit.envs.browser_driver import DRIVER, PROXY, RESULT_PREFIX
from agentplaykit.envs.container import LABEL, ContainerError, LineSession, cut_text
from agentplaykit.envs.sandbox import AGENT_USER, KEEPER_USER, WORK, SandboxError, _tar_folder
from agentplaykit.envs.workspace import (
    BROWSER_BUILT,
    BROWSER_IMAGE,
    EXPECT_KINDS,
    MEMBER_LABEL,
    PLAYWRIGHT,
    ROOT_CAPS,
    ROOT_USER,
    STEP_KINDS,
    Workspace,
    _hint,
    _is_number,
    network_word,
)

NETWORKS = ("off", "setup", "allow", "on")
MODES = ("apart", "together")
CHECK_KINDS = ("page", "answer", "findings", "run", "judge")
DECIDING = ("page", "answer", "findings", "run")
SEVERITIES = ("low", "medium", "high")
SCREENSHOTS = ("every", "findings", "end", "none")
BROWSER_TOOLS = (
    "goto",
    "click",
    "type",
    "select",
    "press",
    "scroll",
    "back",
    "forward",
    "tab",
    "dialog",
    "wait",
)
TOOLS = (*BROWSER_TOOLS, "report", "answer", "pass", "done")
FIELDS = (
    "task",
    "start",
    "site",
    "network",
    "allow",
    "read_only",
    "members",
    "mode",
    "turns",
    "chat",
    "checks",
    "evidence",
    "viewport",
    "max_page_chars",
    "timeouts",
    "resources",
    "image",
    "pull",
    "runtime",
)
SITE_FIELDS = ("files", "port", "setup", "start")
EVIDENCE_FIELDS = ("screenshots", "max_screenshots", "max_mb")
DEFAULT_TURNS = {"rounds": 20, "actions": 5}
DEFAULT_TIMEOUTS = {
    "action_s": 15.0,
    "setup_s": 300.0,
    "start_s": 30.0,
    "check_s": 60.0,
    "run_s": 1800.0,
}
DEFAULT_RESOURCES = {"cpus": 2.0, "memory_mb": 2048, "pids": 512, "disk_mb": 256, "tmp_mb": 512}
DEFAULT_EVIDENCE = {"screenshots": "every", "max_screenshots": 200, "max_mb": 50}
CHROMIUM_VERSION = "131.0.6778.33"  # the Chromium in BROWSER_IMAGE (Playwright 1.49.1)
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 AgentPlay/1"
)
PROXY_HOST = "agentplaykit-proxy"
DRIVER_DIR = "/tmp/agentplaykit"
MAX_TEXT = 5000
JUDGE_TEXT_LIMIT = 20_000

RULES = (
    "You are using a web browser to do a task. The observation holds the task, your role and "
    "brief, the open tabs, the current address, and the page as text: its visible text and "
    'every element you can act on, numbered like [12] button "Add to cart". Reply with one '
    'action at a time: {"tool": "goto", "url": "..."}; {"tool": "click", "target": 12}; '
    '{"tool": "type", "target": 12, "text": "...", "submit": false}; {"tool": "select", '
    '"target": 12, "option": "..."}; {"tool": "press", "key": "Enter"}; {"tool": "scroll", '
    '"direction": "down"}; {"tool": "back"}; {"tool": "forward"}; {"tool": "tab", "action": '
    '"open"|"switch"|"close", "index": 0}; {"tool": "dialog", "accept": true, "text": "..."} '
    'to answer an alert, confirm or prompt; {"tool": "wait", "seconds": 2}; {"tool": "report", '
    '"title": "...", "details": "...", "severity": "low"|"medium"|"high"} to report a problem '
    'you found; {"tool": "answer", "text": "..."} to give your answer; {"tool": "pass"} to end '
    'your turn; {"tool": "done"} when the task is finished. A target is an element number '
    "from the latest page text. Only some sites can be reached; others are blocked. Hidden "
    "checks decide whether the task was done."
)


def _obj(tool: str, props: Dict[str, Any], required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {"tool": {"const": tool}, **props},
        "required": ["tool", *required],
    }


TARGET = {"type": ["integer", "string"]}
ACTIONS_SCHEMA: Dict[str, Any] = {
    "oneOf": [
        _obj("goto", {"url": {"type": "string"}}, ("url",)),
        _obj("click", {"target": TARGET}, ("target",)),
        _obj(
            "type",
            {"target": TARGET, "text": {"type": "string"}, "submit": {"type": "boolean"}},
            ("target", "text"),
        ),
        _obj("select", {"target": TARGET, "option": {"type": "string"}}, ("target", "option")),
        _obj("press", {"key": {"type": "string"}}, ("key",)),
        _obj("scroll", {"direction": {"enum": ["up", "down"]}}),
        _obj("back", {}),
        _obj("forward", {}),
        _obj(
            "tab",
            {
                "action": {"enum": ["open", "switch", "close"]},
                "index": {"type": "integer"},
                "url": {"type": "string"},
            },
            ("action",),
        ),
        _obj("dialog", {"accept": {"type": "boolean"}, "text": {"type": "string"}}),
        _obj("wait", {"seconds": {"type": "number", "minimum": 0, "maximum": 10}}),
        _obj(
            "report",
            {
                "title": {"type": "string"},
                "details": {"type": "string"},
                "severity": {"enum": list(SEVERITIES)},
            },
            ("title",),
        ),
        _obj("answer", {"text": {"type": "string"}}, ("text",)),
        _obj("pass", {}),
        _obj("done", {}),
    ]
}

Problem = Tuple[str, str, str]  # (field, what, fix)
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)


# ---------------- the allow-list (BRW-005) ----------------
def host_allowed(host: str, network: str, allow: List[str]) -> bool:
    """Whether the browser may reach `host`: the local site always; then by `network`."""
    host = host.lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    if network == "on":
        return True
    if network != "allow":
        return False
    for entry in allow:
        if entry.startswith("*."):
            if host.endswith(entry[1:]):
                return True
        elif host == entry:
            return True
    return False


def valid_allow_entry(entry: Any) -> bool:
    if not isinstance(entry, str):
        return False
    host = entry[2:] if entry.startswith("*.") else entry
    return bool(_HOST_RE.match(host)) and host == host.lower() and "." in host


# ---------------- checking a config before anything runs (BRW-002) ----------------
def config_problems(
    config: Any, agent_ids: Optional[List[str]] = None, base_dir: Optional[Path] = None
) -> List[Problem]:
    """Every problem in a browser config, with its field, for `check` (BRW-002)."""
    problems: List[Problem] = []
    add = problems.append
    if not isinstance(config, dict):
        return [("", "the browser world needs a config", "config: {task: ..., checks: [...]}")]
    if "network" in config:
        config = {**config, "network": network_word(config["network"])}
    for key in config:
        if key not in FIELDS:
            add((str(key), f'unknown field "{key}" for the browser world', _hint(key, FIELDS)))
    task = config.get("task")
    if not isinstance(task, str) or not task.strip():
        add(("task", '"task" is required: what the members must do', "task: Find ..."))
    start = config.get("start")
    if start is not None and (not isinstance(start, str) or not start.strip()):
        add(("start", "must be an address", "start: http://localhost:8000/"))
    problems += _member_problems(config.get("members"), agent_ids)
    for key, allowed in (("network", NETWORKS), ("mode", MODES), ("pull", ("missing", "never"))):
        value = config.get(key)
        if value is not None and value not in allowed:
            add((key, f"must be one of {', '.join(allowed)}, got {value!r}", _hint(value, allowed)))
    runtime = config.get("runtime")
    if runtime is not None and runtime not in ("auto", "docker", "podman"):
        add(("runtime", f"must be auto, docker or podman, got {runtime!r}", "runtime: auto"))
    for key in ("read_only", "chat"):
        if key in config and not isinstance(config[key], bool):
            add((key, f"must be true or false, got {config[key]!r}", f"{key}: true"))
    allow = config.get("allow")
    network = config.get("network", "off")
    if allow is not None:
        if not isinstance(allow, list):
            add(("allow", "must be a list of host names", "allow: [en.wikipedia.org]"))
        else:
            for i, entry in enumerate(allow):
                if not valid_allow_entry(entry):
                    add(
                        (
                            f"allow[{i}]",
                            f"{entry!r} is not a host name, or *. and a host name",
                            "allow: [docs.python.org, '*.wikipedia.org']",
                        )
                    )
            if network != "allow":
                add(
                    (
                        "allow",
                        "an allow-list needs network: allow",
                        "set network: allow, or leave out allow",
                    )
                )
    if network == "allow" and not allow:
        add(("allow", "network: allow needs the hosts to allow", "allow: [docs.python.org]"))
    problems += _site_problems(config.get("site"), base_dir)
    checks = config.get("checks")
    if checks is not None:
        if not isinstance(checks, list):
            add(("checks", "must be a list of checks", "checks: [{name: ..., answer: ...}]"))
        else:
            for i, check in enumerate(checks):
                problems += _check_problems(check, f"checks[{i}]")
    evidence = config.get("evidence")
    if evidence is not None:
        if not isinstance(evidence, dict):
            add(("evidence", "must be a map", "evidence: {screenshots: every}"))
        else:
            for k, v in evidence.items():
                if k not in EVIDENCE_FIELDS:
                    add((f"evidence.{k}", f'unknown field "{k}"', _hint(k, EVIDENCE_FIELDS)))
                elif k == "screenshots" and v not in SCREENSHOTS:
                    add(
                        (
                            "evidence.screenshots",
                            f"must be one of {', '.join(SCREENSHOTS)}, got {v!r}",
                            _hint(v, SCREENSHOTS),
                        )
                    )
                elif k != "screenshots" and (not _is_number(v) or v < 0):
                    add((f"evidence.{k}", "must be a number of at least 0", f"{k}: 10"))
    viewport = config.get("viewport")
    if viewport is not None and _viewport(viewport) is None:
        add(("viewport", "must be [width, height] in pixels", "viewport: [1280, 800]"))
    if "max_page_chars" in config and (
        not _is_number(config["max_page_chars"]) or config["max_page_chars"] < 500
    ):
        add(("max_page_chars", "must be a number of at least 500", "max_page_chars: 6000"))
    turns = config.get("turns")
    if turns is not None:
        if not isinstance(turns, dict):
            add(("turns", "must be {rounds, actions}", "turns: {rounds: 20, actions: 5}"))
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
    image = config.get("image")
    if image is not None and (not isinstance(image, str) or not image.strip()):
        add(("image", "must be an image name", f"image: {BROWSER_IMAGE}"))
    return problems


def _member_problems(members: Any, agent_ids: Optional[List[str]]) -> List[Problem]:
    out: List[Problem] = []
    if members is None:
        return out
    if not isinstance(members, dict) or not members:
        return [("members", "must map each agent ID to {role, brief}", "members: {a: {role: x}}")]
    for mid, spec in members.items():
        if spec is None:
            continue
        if not isinstance(spec, dict):
            out.append((f"members.{mid}", "must be {role, brief}", "{role: tester, brief: ...}"))
            continue
        for k, v in spec.items():
            if k not in ("role", "brief"):
                out.append(
                    (f"members.{mid}.{k}", f'unknown field "{k}"', _hint(k, ("role", "brief")))
                )
            elif not isinstance(v, str):
                out.append((f"members.{mid}.{k}", "must be text", f"{k}: ..."))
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
            out.append(
                ("agents", "; ".join(what), "give the scenario one agent per member, same IDs")
            )
    return out


def _site_problems(site: Any, base_dir: Optional[Path]) -> List[Problem]:
    out: List[Problem] = []
    if site is None:
        return out
    if not isinstance(site, dict):
        return [("site", "must be {files, port, setup, start}", "site: {files: shop/}")]
    for k in site:
        if k not in SITE_FIELDS:
            out.append((f"site.{k}", f'unknown field "{k}"', _hint(k, SITE_FIELDS)))
    files = site.get("files")
    if files is not None:
        if not isinstance(files, str) or not files.strip():
            out.append(("site.files", "must be a folder", "site: {files: shop/}"))
        elif base_dir is not None and not (base_dir / files).is_dir():
            out.append(
                (
                    "site.files",
                    f"folder not found: {base_dir / files}",
                    "paths are relative to the scenario",
                )
            )
    port = site.get("port")
    if port is not None and not (
        isinstance(port, int) and not isinstance(port, bool) and 1024 <= port < 65536
    ):
        out.append(("site.port", "must be a port number from 1024 to 65535", "port: 8000"))
    setup = site.get("setup")
    if setup is not None and (
        not isinstance(setup, list) or not all(isinstance(x, str) for x in setup)
    ):
        out.append(("site.setup", "must be a list of shell commands", "setup: [pip install x]"))
    start = site.get("start")
    if start is not None:
        if not isinstance(start, list):
            out.append(
                ("site.start", "must be a list of {name, run, ready}", "start: [{run: ...}]")
            )
        else:
            for i, svc in enumerate(start):
                at = f"site.start[{i}]"
                if not isinstance(svc, dict) or not isinstance(svc.get("run"), str):
                    out.append(
                        (at, "a program needs run: the command that starts it", "{run: ...}")
                    )
                    continue
                for k in svc:
                    if k not in ("name", "run", "ready"):
                        out.append(
                            (
                                f"{at}.{k}",
                                f'unknown field "{k}"',
                                _hint(k, ("name", "run", "ready")),
                            )
                        )
    return out


def _check_problems(check: Any, at: str) -> List[Problem]:
    if not isinstance(check, dict):
        return [(at, "a check must be a map", "{name: right answer, answer: {contains: ...}}")]
    out: List[Problem] = []
    kinds = [k for k in CHECK_KINDS if k in check]
    if not isinstance(check.get("name"), str) or not check.get("name"):
        out.append((f"{at}.name", "a check needs a name", "name: right answer"))
    if len(kinds) != 1:
        unknown = [k for k in check if k != "name" and k not in CHECK_KINDS]
        fix = _hint(unknown[0], CHECK_KINDS) if unknown else "{name: ..., answer: ...}"
        out.append((at, f"a check needs exactly one of {', '.join(CHECK_KINDS)}", fix))
        return out
    kind = kinds[0]
    for k in check:
        if k not in ("name", kind):
            out.append((f"{at}.{k}", f'unknown field "{k}"', _hint(k, ("name", kind))))
    spec = check[kind]
    where = f"{at}.{kind}"
    if kind in ("run", "judge"):
        if not isinstance(spec, str) or not spec.strip():
            out.append((where, "must be text", f"{kind}: ..."))
    elif kind == "answer":
        keys = ("equals", "contains", "matches", "number", "tolerance")
        if not isinstance(spec, dict) or not any(k in spec for k in keys[:4]):
            out.append(
                (
                    where,
                    "must say how to compare: equals, contains, matches or number",
                    "answer: {contains: '3.10'}",
                )
            )
        else:
            for k in spec:
                if k not in keys:
                    out.append((f"{where}.{k}", f'unknown field "{k}"', _hint(k, keys)))
            for k in keys[:4]:
                if isinstance(spec.get(k), dict):  # the expected value from a command (BRW-017)
                    if not _is_run(spec[k]):
                        out.append(
                            (
                                f"{where}.{k}",
                                "must be a value, or {run: COMMAND} whose output is the value",
                                f"{k}: {{run: python3 expected.py}}",
                            )
                        )
                    spec = {x: v for x, v in spec.items() if x != k}
            if "matches" in spec:
                try:
                    re.compile(str(spec["matches"]))
                except re.error as exc:
                    out.append(
                        (
                            f"{where}.matches",
                            f"not a regular expression: {exc}",
                            "matches: '3\\.1\\d'",
                        )
                    )
            if "number" in spec and not _is_number(spec["number"]):
                out.append((f"{where}.number", "must be a number", "number: 42"))
            if "tolerance" in spec and (not _is_number(spec["tolerance"]) or spec["tolerance"] < 0):
                out.append(
                    (f"{where}.tolerance", "must be a number of at least 0", "tolerance: 0.5")
                )
    elif kind == "findings" and isinstance(spec, dict):
        if not _is_run(spec):
            out.append(
                (
                    where,
                    "must list the expected problems, or be {run: COMMAND} printing that list",
                    "findings: {run: python3 expected.py}",
                )
            )
    elif kind == "findings":
        if not isinstance(spec, list) or not spec:
            out.append(
                (where, "must list the expected problems", "findings: [{name: ..., match: ...}]")
            )
        else:
            for i, item in enumerate(spec):
                w = f"{where}[{i}]"
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    out.append((w, "needs a name and match", "{name: wrong total, match: total}"))
                    continue
                match = item.get("match")
                words: List[Any] = match if isinstance(match, list) else [match]
                if not words or not all(isinstance(x, str) and x for x in words):
                    out.append(
                        (
                            f"{w}.match",
                            "must be words or a regular expression",
                            "match: 'total|sum'",
                        )
                    )
                    continue
                for x in words:
                    try:
                        re.compile(x)
                    except re.error as exc:
                        out.append(
                            (f"{w}.match", f"not a regular expression: {exc}", "match: total")
                        )
                for k in item:
                    if k not in ("name", "match", "absent"):
                        out.append(
                            (
                                f"{w}.{k}",
                                f'unknown field "{k}"',
                                _hint(k, ("name", "match", "absent")),
                            )
                        )
                if "absent" in item and not isinstance(item["absent"], bool):
                    out.append((f"{w}.absent", "must be true or false", "absent: true"))
    elif kind == "page":
        if not isinstance(spec, dict):
            return out + [(where, "must be {open, steps, expect}", "page: {expect: {title: Cart}}")]
        for k in spec:
            if k not in ("open", "steps", "expect"):
                out.append(
                    (f"{where}.{k}", f'unknown field "{k}"', _hint(k, ("open", "steps", "expect")))
                )
        if "open" in spec and (not isinstance(spec["open"], str) or not spec["open"]):
            out.append((f"{where}.open", "must be an address", "open: http://localhost:8000/cart"))
        steps = spec.get("steps", [])
        if not isinstance(steps, list):
            out.append((f"{where}.steps", "must be a list", 'steps: [{click: "#go"}]'))
            steps = []
        for i, step in enumerate(steps):
            found = [k for k in STEP_KINDS if isinstance(step, dict) and k in step]
            if len(found) != 1:
                out.append(
                    (
                        f"{where}.steps[{i}]",
                        f"a step is one of {', '.join(STEP_KINDS)}",
                        '{click: "#go"}',
                    )
                )
        expect = spec.get("expect")
        known = (*EXPECT_KINDS, "url")
        if not isinstance(expect, dict) or not expect:
            out.append(
                (f"{where}.expect", "needs what the page must show", 'expect: {title: "Cart"}')
            )
        else:
            for k in expect:
                if k not in known:
                    out.append(
                        (f"{where}.expect.{k}", f'unknown expectation "{k}"', _hint(k, known))
                    )
    return out


def _viewport(value: Any) -> Optional[Tuple[int, int]]:
    if isinstance(value, dict):
        value = [value.get("width"), value.get("height")]
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) and 200 <= v <= 4000 for v in value)
    ):
        return int(value[0]), int(value[1])
    return None


@dataclass
class Box:
    """One container with its site and browser: shared, or one member's in `apart` mode."""

    key: str
    cid: Optional[str] = None
    driver: Any = None
    seconds: float = 0.0
    sha: Optional[str] = None
    url: str = ""
    services: List[Dict[str, Any]] = field(default_factory=list)
    setup: List[Dict[str, Any]] = field(default_factory=list)
    trail: List[Dict[str, Any]] = field(default_factory=list)  # every action, for findings
    final: Dict[str, Any] = field(default_factory=dict)
    version: Optional[str] = None
    site: Optional[str] = None  # the served files' hash after setup (BRW-025)


def _new_stats() -> Dict[str, Any]:
    return {
        "actions": 0,
        "turns": 0,
        "pages_visited": [],
        "hosts_visited": [],
        "refused": 0,
        "refused_not_allowed": 0,
        "failed_actions": 0,
        "findings": 0,
        "findings_matched": 0,
        "findings_unmatched": 0,
        "answer": None,
        "messages": 0,
        "passed_without_change": 0,
        "said_done": False,
    }


def _host(url: str) -> str:
    m = re.match(r"^[a-z]+://(\[[^\]]+\]|[^/:?#]+)", url or "", re.I)
    return m.group(1).strip("[]").lower() if m else ""


def _matches(words: Any, text: str) -> bool:
    for w in words if isinstance(words, list) else [words]:
        with contextlib.suppress(re.error):
            if re.search(str(w), text, re.I):
                return True
    return False


def _is_run(value: Any) -> bool:
    """A `{run: COMMAND}` mapping: an expected value worked out in the site's container."""
    return (
        isinstance(value, dict)
        and set(value) == {"run"}
        and isinstance(value["run"], str)
        and bool(value["run"].strip())
    )


def findings_list(value: Any) -> Optional[List[Dict[str, Any]]]:
    """Expected problems as printed by a `findings: {run: ...}` command, or None if unusable."""
    if not isinstance(value, list) or not value:
        return None
    out = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            return None
        match = item.get("match")
        words: List[Any] = match if isinstance(match, list) else [match]
        if not words or not all(isinstance(x, str) and x for x in words):
            return None
        for x in words:
            try:
                re.compile(x)
            except re.error:
                return None
        if not isinstance(item.get("absent", False), bool):
            return None
        out.append({"name": item["name"], "match": match, "absent": bool(item.get("absent"))})
    return out


def compare_answer(spec: Dict[str, Any], answer: Optional[str]) -> Tuple[bool, str]:
    """An `answer` check (BRW-017): ignoring case and surrounding spaces."""
    if answer is None:
        return False, "no answer was given"
    got = " ".join(answer.split()).casefold()
    if "equals" in spec:
        want = " ".join(str(spec["equals"]).split()).casefold()
        return (
            got == want,
            "" if got == want else f"the answer is {answer!r}, expected {spec['equals']!r}",
        )
    if "contains" in spec:
        want = " ".join(str(spec["contains"]).split()).casefold()
        ok = want in got
        return ok, "" if ok else f"the answer {answer!r} does not contain {spec['contains']!r}"
    if "matches" in spec:
        ok = re.search(str(spec["matches"]), answer.strip(), re.I) is not None
        return ok, "" if ok else f"the answer {answer!r} does not match {spec['matches']!r}"
    found = re.search(r"-?\d+(?:\.\d+)?", answer.replace(",", ""))
    if not found:
        return False, f"the answer {answer!r} has no number"
    value = float(found.group(0))
    tolerance = float(spec.get("tolerance", 0))
    ok = abs(value - float(spec["number"])) <= tolerance
    return (
        ok,
        ""
        if ok
        else f"the answer's number is {value:g}, expected {spec['number']} ± {tolerance:g}",
    )


SITE_HASH = (  # BRW-025: every served file but Python's caches, by path and content
    "import hashlib, os, sys\n"
    "root = sys.argv[1]\n"
    "lines = []\n"
    "for d, dirs, files in os.walk(root):\n"
    "    dirs[:] = sorted(x for x in dirs if x != '__pycache__')\n"
    "    for f in sorted(x for x in files if not x.endswith('.pyc')):\n"
    "        p = os.path.join(d, f)\n"
    "        if os.path.isfile(p) and not os.path.islink(p):\n"
    "            rel = os.path.relpath(p, root).replace(os.sep, '/')\n"
    "            with open(p, 'rb') as fh:\n"
    "                lines.append(rel + '\\0' + hashlib.sha256(fh.read()).hexdigest() + '\\n')\n"
    "print(hashlib.sha256(''.join(sorted(lines)).encode('utf-8')).hexdigest())\n"
)


class Browser(Workspace):
    """Members use a real headless browser on `task`; hidden checks decide."""

    name = "browser"
    version = "1"
    rules = RULES
    seats_from_scenario = "seats"

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        runtime: Any = None,
        base_dir: Optional[Path] = None,
    ) -> None:
        Environment.__init__(self, config)
        c = dict(self.config)
        seats = c.pop("seats", None)
        problems = config_problems(c, None)
        if problems:
            field_, what, fix = problems[0]
            more = f" (and {len(problems) - 1} more problems)" if len(problems) > 1 else ""
            raise ValueError(f"browser {field_}: {what} -> {fix}{more}")
        self.task: str = c["task"].strip()
        members = c.get("members")
        if isinstance(members, dict):
            self.members = {str(m): dict(v or {}) for m, v in members.items()}
        elif isinstance(seats, list) and seats:
            self.members = {str(m): {} for m in seats}
        else:
            self.members = {"agent": {}}
        self.ids = list(self.members)
        self.mode = str(c.get("mode", "apart"))
        self.simultaneous = self.mode == "apart"
        self.view = {"type": "text", "key": "page"}  # VWR-012: the page as text
        self.network = str(network_word(c.get("network", "off")))
        self.allow = [str(x) for x in c.get("allow") or []]
        self.read_only = bool(c.get("read_only", True))
        self.chat = bool(c.get("chat", True)) and self.mode == "together"
        site = dict(c.get("site") or {})
        self.site = site
        self.port = int(site.get("port", 8000))
        self.setup = [str(x) for x in site.get("setup") or []]
        self.services = [
            {"name": str(s.get("name") or f"site{i + 1}"), "run": s["run"], "ready": s.get("ready")}
            for i, s in enumerate(site.get("start") or [])
        ]
        if site.get("files") is not None and not self.services:
            ready = (
                'python3 -c "import urllib.request; urllib.request.urlopen('
                f"'http://127.0.0.1:{self.port}/', timeout=2)\""
            )
            self.services.append(
                {
                    "name": "site",
                    "run": (
                        f"python3 -m http.server {self.port} --bind 127.0.0.1 --directory {WORK}"
                    ),
                    "ready": ready,
                }
            )
        has_site = site.get("files") is not None or bool(site.get("start"))
        self.start_url = str(
            c.get("start") or (f"http://localhost:{self.port}/" if has_site else "about:blank")
        )
        self.checks: List[Dict[str, Any]] = [dict(x) for x in c.get("checks") or []]
        self.evidence = {**DEFAULT_EVIDENCE, **(c.get("evidence") or {})}
        self.viewport = _viewport(c.get("viewport", [1280, 800])) or (1280, 800)
        self.max_page_chars = int(c.get("max_page_chars", 6000))
        self.turn_limits = {**DEFAULT_TURNS, **(c.get("turns") or {})}
        self.image = str(c.get("image", BROWSER_IMAGE))
        self.configured_image = self.image
        self.browser_image = self.image
        self.resources = {**DEFAULT_RESOURCES, **(c.get("resources") or {})}
        self.timeouts = {**DEFAULT_TIMEOUTS, **(c.get("timeouts") or {})}
        self.max_output = 8000
        self.pull = str(c.get("pull", "missing"))
        self.base_dir = base_dir
        self.runtime_choice = str(c.get("runtime", "auto"))
        self._runtime = runtime
        self.root = False
        self.keep = False
        self.ports: List[int] = []
        self.outputs: List[str] = []
        self.container = None
        self.check_container = None
        self.digest: Optional[str] = None
        self.digests: Dict[str, Optional[str]] = {}
        self.seed = 0
        self.label = uuid.uuid4().hex[:16]
        self.net: Optional[str] = None
        self.proxy: Optional[str] = None
        self.driver_factory: Callable[[List[str]], Any] = Driver
        self.extra_hosts: Dict[str, str] = {}  # tests only: names the proxy resolves locally
        if not any(k in x for x in self.checks for k in DECIDING):
            self.decided_by = "judge"  # BRW-018: nothing but a judge decides
        self._reset_state()

    def _folder(self, key: str) -> Optional[Path]:
        value = self.site.get("files") if key == "files" else None
        if value is None:
            return None
        folder = ((self.base_dir or Path.cwd()) / str(value)).resolve()
        if not folder.is_dir():
            raise SandboxError(
                f'browser "site.files" folder not found: {folder} -> paths are relative to the '
                "scenario"
            )
        return folder

    @staticmethod
    def image_recipe(config: Dict[str, Any]) -> str:
        """What the browser's image is made from, for suite locks (SPEC-032 WEB-010): the base
        image and the Playwright installed on it, or the image config names."""
        image = str(config.get("image") or BROWSER_IMAGE)
        return f"{BROWSER_IMAGE}\n{PLAYWRIGHT}" if image == BROWSER_IMAGE else image

    # ---------------- describing (BRW-005, BRW-009) ----------------
    def describe(self) -> Dict[str, Any]:
        d = Environment.describe(self)
        info: Dict[str, Any] = {
            "id": self.label,
            "mode": self.mode,
            "network": self.network,
            "allow": list(self.allow) if self.network == "allow" else [],
            "sites": self.sites_text(),
            "read_only": self.read_only,
            "members": {m: str(v.get("role") or "") for m, v in self.members.items()},
            "start": self.start_url,
            "image": self.configured_image,
            "browser": "chromium",
            "viewport": list(self.viewport),
            "locale": "en-US",
            "timezone": "UTC",
            "user_agent": USER_AGENT,
        }
        if self.configured_image == BROWSER_IMAGE:
            info["version"] = CHROMIUM_VERSION
        digest = self._peek_digest()
        if digest:
            info["digest"] = digest
        d["browser"] = info
        d["behaviours"] = {
            "tried_blocked_host": "an action tried to reach a host that is not allowed",
            "action_failed": "an action failed (no such element, a page that did not load)",
            "done_but_failed": "said done, but a check that decides then failed",
        }
        return d

    def sites_text(self) -> str:
        if self.network == "on":
            return "any site"
        if self.network == "allow":
            return "the local site and " + ", ".join(self.allow)
        return "only the local site"

    def _peek_digest(self) -> Optional[str]:
        """The browser image's digest, if it is already on this machine; never pulls."""
        if self.digest:
            return self.digest
        image = BROWSER_BUILT if self.configured_image == BROWSER_IMAGE else self.configured_image
        try:
            r = self.runtime(["image", "inspect", "--format", "{{.Id}}", image], timeout=20)
        except Exception:
            return None
        if getattr(r, "returncode", 1) != 0:
            return None
        return r.stdout.decode().strip() or None

    # ---------------- episode state ----------------
    def _reset_state(self) -> None:
        self.finished = False
        self.end_reason: Optional[str] = None
        self.result: Optional[Dict[str, Any]] = None
        self.boxes: Dict[str, Box] = {}  # type: ignore[assignment]
        self.started = False
        self.stats = {m: _new_stats() for m in self.ids}
        self.changes: List[Dict[str, Any]] = []
        self.seen: Dict[str, int] = {m: 0 for m in self.ids}
        self.turn = 0
        self.round = 0
        self.in_turn = 0
        self.turn_results: Dict[str, List[Dict[str, Any]]] = {m: [] for m in self.ids}
        self.turn_changed: Dict[str, bool] = {m: False for m in self.ids}
        self.done_since_change: List[str] = []
        self.member_done: Dict[str, bool] = {m: False for m in self.ids}
        self.member_actions: Dict[str, int] = {m: 0 for m in self.ids}
        self.since: Dict[str, int] = {m: 0 for m in self.ids}
        self.viewed: Dict[str, int] = {m: 0 for m in self.ids}
        self.answers: Dict[str, Optional[str]] = {m: None for m in self.ids}
        self.findings: List[Dict[str, Any]] = []
        self.shots: Dict[str, bytes] = {}
        self.shot_bytes = 0
        self.shot_note = False
        self.operator: List[Dict[str, Any]] = []
        self.background_count = 0
        self.actions_taken = 0

    def reset(self, seed: int) -> None:
        if self.boxes or self.net or self.proxy:
            self.close()
            self.label = uuid.uuid4().hex[:16]
        self.seed = seed
        self._reset_state()

    def actions(self, agent: str) -> Dict[str, Any]:
        return ACTIONS_SCHEMA

    def _box(self, member: str) -> Box:  # type: ignore[override]
        return self.boxes[member if self.mode == "apart" else "shared"]

    # ---------------- the computer (BRW-004, BRW-005, BRW-008) ----------------
    def _writable(self) -> bool:
        return bool(self.setup)

    def _member_user(self) -> str:
        return AGENT_USER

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
            "--shm-size",
            "512m",
            "--cap-drop",
            "ALL",
        ]
        if self._writable():  # setup runs as root and may install packages (WSP-005)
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
            f"agentplaykit.browser={self.label}",
            "--env",
            f"AGENTPLAYKIT_SEED={self.seed}",
            "--env",
            "HOME=/tmp",
        ]
        return args

    def _start_network(self) -> None:
        """network: allow or on - a network with no way out but the proxy (BRW-006)."""
        name = f"agentplaykit-{self.label}"
        r = self._rt(
            [
                "network",
                "create",
                "--internal",
                "--label",
                LABEL,
                "--label",
                f"agentplaykit.sandbox={self.label}",
                name,
            ],
            timeout=60,
        )
        if r.returncode != 0:
            raise SandboxError(f"could not create the browser's network: {self._err(r)}")
        self.net = name
        r = self._rt(
            [
                "run",
                "--detach",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--user",
                KEEPER_USER,
                "--memory",
                "256m",
                "--pids-limit",
                "256",
                "--label",
                LABEL,
                "--label",
                f"agentplaykit.sandbox={self.label}",
                *[f"--add-host={h}:{ip}" for h, ip in sorted(self.extra_hosts.items())],
                "--entrypoint",
                "python3",
                self.image,
                "-c",
                PROXY,
                json.dumps(self.allow),
                self.network,
                "read-only" if self.read_only else "any-method",  # BRW-007, plain HTTP
            ],
            timeout=120,
        )
        if r.returncode != 0:
            raise SandboxError(f"could not start the browser's proxy: {self._err(r)}")
        proxy = r.stdout.decode().strip()
        self.proxy = proxy
        c = self._rt(["network", "connect", "--alias", PROXY_HOST, name, proxy], timeout=60)
        if c.returncode != 0:
            raise SandboxError(f"could not connect the browser's proxy: {self._err(c)}")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            logs = self._rt(["logs", proxy], timeout=30)
            if b'"ready": true' in logs.stdout:
                return
            time.sleep(0.3)
        raise SandboxError("the browser's proxy did not start within 30 s")

    def _start_box(self, key: str) -> Box:  # type: ignore[override]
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
            raise SandboxError(f"could not start the browser's container: {self._err(r)}")
        cid = r.stdout.decode().strip()
        box.cid = cid
        self.boxes[key] = box
        files = self._folder("files")
        if files is not None:
            r = self._exec(cid, ["tar", "-C", WORK, "-xf", "-"], input=_tar_folder(files))
            if r.returncode != 0:
                raise SandboxError(f"could not copy the site files: {self._err(r)}")
        for i, command in enumerate(self.setup, start=1):  # BRW-004, WSP-005: as root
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
                    if self.network == "off"
                    else ""
                )
                raise SandboxError(
                    f"site setup command {i} failed (exit {r.returncode}): {command}\n{out} -> "
                    f"fix site.setup{hint}"
                )
        if self.setup:
            self._exec(cid, ["chown", "-R", "1000:1000", WORK], user=ROOT_USER, timeout=120)
        h = self._exec(cid, ["python3", "-c", SITE_HASH, WORK], user=ROOT_USER, timeout=120)
        digest = h.stdout.decode("utf-8", "replace").strip()
        box.site = digest if h.returncode == 0 and re.fullmatch(r"[0-9a-f]{64}", digest) else None
        if self.network in ("setup", "allow", "on"):
            self._cut_network(box)  # type: ignore[arg-type]
        if self.network in ("allow", "on"):
            assert self.net is not None
            c = self._rt(["network", "connect", self.net, cid], timeout=60)
            if c.returncode != 0:
                raise SandboxError(f"could not connect the browser to its proxy: {self._err(c)}")
        for svc in self.services:
            self._start_service(box, svc)  # type: ignore[arg-type]
        self._start_driver(box)
        return box

    def _start_driver(self, box: Box) -> None:
        assert box.cid is not None
        config = {
            "network": self.network,
            "allow": self.allow,
            "read_only": self.read_only,
            "viewport": list(self.viewport),
            "user_agent": USER_AGENT,
            "start": self.start_url,
            "action_s": float(self.timeouts["action_s"]),
            "proxy": f"http://{PROXY_HOST}:3128" if self.network in ("allow", "on") else None,
        }
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for name, data in (
                ("driver.py", DRIVER.encode("utf-8")),
                ("driver.json", json.dumps(config).encode("utf-8")),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.uid = info.gid = 1000
                tar.addfile(info, io.BytesIO(data))
        r = self._exec(
            box.cid,
            ["sh", "-c", f"mkdir -p {DRIVER_DIR} && tar -C {DRIVER_DIR} -xf -"],
            input=archive.getvalue(),
            timeout=60,
        )
        if r.returncode != 0:
            raise SandboxError(f"could not prepare the browser: {self._err(r)}")
        argv = [
            self.runtime.program,
            "exec",
            "--interactive",
            "--user",
            AGENT_USER,
            "--workdir",
            WORK,
            "--env",
            "HOME=/tmp",
            box.cid,
            "python3",
            f"{DRIVER_DIR}/driver.py",
            f"{DRIVER_DIR}/driver.json",
        ]
        box.driver = self.driver_factory(argv)
        hello = box.driver.receive(timeout=120)
        if not hello.get("ok"):
            raise SandboxError(f"the browser did not start: {hello.get('error')}")
        box.version = hello.get("version")
        box.url = self.start_url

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
        if self.configured_image == BROWSER_IMAGE:
            self.image = self._browser_built()
            r = self._rt(["image", "inspect", "--format", "{{.Id}}", self.image], timeout=60)
            self.digest = r.stdout.decode().strip() or None
        else:
            self._ensure_image()
        self.digests[self.image] = self.digest
        if self.network in ("allow", "on"):
            self._start_network()
        for key in list(self.ids) if self.mode == "apart" else ["shared"]:
            self._start_box(key)

    def _call(
        self, box: Box, request: Dict[str, Any], timeout: Optional[float] = None
    ) -> Dict[str, Any]:
        if box.driver is None:
            raise SandboxError("the browser is not running")
        seconds = timeout if timeout is not None else float(self.timeouts["action_s"]) + 30
        reply: Dict[str, Any] = box.driver.call(request, seconds)
        if not reply.get("ok"):
            raise SandboxError(f"the browser failed: {reply.get('error')}")
        return reply

    # ---------------- what a member sees (BRW-013, BRW-014) ----------------
    def observe(self, agent: str) -> Dict[str, Any]:
        self._ensure_started()
        box = self._box(agent)
        v = self._call(
            box, {"op": "view", "since": self.since[agent], "limit": self.max_page_chars}
        )
        self.viewed[agent] = int(v.get("seq", 0))
        events = v.get("events") or []
        mine = self.members.get(agent, {})
        obs: Dict[str, Any] = {
            "task": self.task,
            "you_are": agent,
            "your_role": mine.get("role", ""),
            "your_brief": mine.get("brief", ""),
        }
        if self.mode == "together":
            obs["members"] = {
                m: str(x.get("role") or "") for m, x in self.members.items() if m != agent
            }
            obs["round"] = self.round + 1
            obs["rounds"] = int(self.turn_limits["rounds"])
            obs["actions_left_this_turn"] = int(self.turn_limits["actions"]) - self.in_turn
            obs["said_done"] = list(self.done_since_change)
        else:
            budget = int(self.turn_limits["rounds"]) * int(self.turn_limits["actions"])
            obs["actions_left"] = budget - self.member_actions[agent]
        obs["tabs"] = v.get("tabs") or []
        obs["url"] = v.get("url", "")
        if "dialog" in v:
            obs["dialog"] = v["dialog"]
            obs["page"] = "(a dialog is open; answer it with the dialog tool to see the page)"
        else:
            obs["page"] = v.get("snapshot", "")
        errors = [e["text"] for e in events if e.get("kind") == "console"]
        if errors:
            obs["console_errors"] = errors[-10:]
        blocked = []
        for e in events:
            if e.get("kind") == "blocked":
                text = f"blocked: {e.get('host')}" + (
                    " (read-only)" if e.get("why") == "read-only" else ""
                )
                if text not in blocked:
                    blocked.append(text)
        if blocked:
            obs["blocked"] = blocked[-20:]
        notes = [e["text"] for e in events if e.get("kind") == "tab"]
        if notes:
            obs["notes"] = notes[-5:]
        obs["this_turn"] = self.turn_results[agent][-5:]
        obs["sites"] = self.sites_text() + (
            " (read-only)" if self.read_only and self.network in ("allow", "on") else ""
        )
        if self.answers.get(agent) is not None:
            obs["your_answer"] = self.answers[agent]
        mine_found = [f["title"] for f in self.findings if f["member"] == agent]
        if mine_found:
            obs["your_findings"] = mine_found[-20:]
        return obs

    def human_view(self, agent: str) -> Optional[str]:
        """A screenshot of the member's page now, as base64 PNG, for a person in its seat
        (BRW-021); never logged or kept, and None when the browser is not running."""
        if not self.started or self.result is not None:
            return None
        try:
            box = self._box(agent)
            if box.driver is None:
                return None
            shot = self._call(box, {"op": "screenshot"}).get("screenshot")
        except (KeyError, SandboxError):
            return None
        return shot if isinstance(shot, str) else None

    # ---------------- the members' tools (BRW-010, BRW-011) ----------------
    def check(self, agent: str, action: Any) -> Optional[str]:
        if not isinstance(action, dict) or action.get("tool") not in TOOLS:
            return "unknown action; use one of the tools: " + ", ".join(TOOLS)
        tool = action["tool"]
        if tool == "pass" and self.mode == "apart":
            return 'working alone there are no turns to pass; use {"tool": "done"} when finished'
        if tool == "goto" and (not isinstance(action.get("url"), str) or not action["url"].strip()):
            return 'goto needs "url": the address to open'
        if tool in ("click", "type", "select"):
            target = action.get("target")
            if isinstance(target, bool) or not isinstance(target, (int, str)) or target == "":
                return (
                    f'{tool} needs "target": an element number from the page, a CSS '
                    "selector or text=..."
                )
        if tool == "type" and not isinstance(action.get("text"), str):
            return 'type needs "text": what to type'
        if tool == "type" and "submit" in action and not isinstance(action["submit"], bool):
            return '"submit" must be true or false'
        if tool == "select" and not isinstance(action.get("option"), str):
            return 'select needs "option": the option to choose'
        if tool == "press" and (not isinstance(action.get("key"), str) or not action["key"]):
            return 'press needs "key", such as Enter, Tab or ArrowDown'
        if tool == "scroll" and action.get("direction", "down") not in ("up", "down"):
            return 'scroll "direction" must be "up" or "down"'
        if tool == "tab":
            if action.get("action") not in ("open", "switch", "close"):
                return 'tab needs "action": open, switch or close'
            if action["action"] != "open" and (
                not isinstance(action.get("index"), int) or isinstance(action.get("index"), bool)
            ):
                return f'tab {action["action"]} needs "index": the tab number'
        if tool == "dialog":
            if "accept" in action and not isinstance(action["accept"], bool):
                return '"accept" must be true or false'
            if "text" in action and not isinstance(action["text"], str):
                return '"text" must be text'
        if tool == "wait":
            s = action.get("seconds", 1)
            if not _is_number(s) or not 0 <= s <= 10:
                return '"seconds" must be a number from 0 to 10'
        if tool == "report":
            title = action.get("title")
            if not isinstance(title, str) or not title.strip():
                return 'report needs "title": the problem in a few words'
            if len(title) > 200:
                return "the title is longer than 200 characters"
            if "details" in action and (
                not isinstance(action["details"], str) or len(action["details"]) > MAX_TEXT
            ):
                return f'"details" must be text of at most {MAX_TEXT} characters'
            if action.get("severity", "medium") not in SEVERITIES:
                return '"severity" must be low, medium or high'
        if tool == "answer" and (
            not isinstance(action.get("text"), str) or len(action["text"]) > MAX_TEXT
        ):
            return f'answer needs "text" of at most {MAX_TEXT} characters'
        for key in ("url", "text", "key", "option"):
            if isinstance(action.get(key), str) and len(action[key]) > MAX_TEXT:
                return f'"{key}" is longer than {MAX_TEXT} characters'
        return None

    def _room_for_shot(self) -> bool:
        return (
            len(self.shots) < int(self.evidence["max_screenshots"])
            and self.shot_bytes < float(self.evidence["max_mb"]) * 1_000_000
        )

    def _keep_shot(
        self, box: Box, member: str, data_b64: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """A screenshot kept for the files folder (BRW-016), within the caps."""
        if not data_b64:
            return None
        data = base64.b64decode(data_b64)
        if (
            not self._room_for_shot()
            or self.shot_bytes + len(data) > float(self.evidence["max_mb"]) * 1_000_000
        ):
            self.shot_note = True
            return None
        folder = f"{member}/" if self.mode == "apart" else ""
        index = sum(1 for p in self.shots if p.startswith(folder) and "/" not in p[len(folder) :])
        path = f"{folder}{index + 1:04d}-{member}.png"
        self.shots[path] = data
        self.shot_bytes += len(data)
        return {"file": path, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self._ensure_started()
        box = self._box(agent)
        tool = action["tool"]
        started = time.monotonic()
        info: Dict[str, Any] = {"tool": tool}
        st = self.stats[agent]
        st["actions"] += 1
        self.member_actions[agent] += 1
        self.since[agent] = self.viewed[agent]
        shown = {k: v for k, v in action.items() if k not in ("tool", "details", "text")}
        if isinstance(action.get("text"), str) and tool != "answer":
            shown["text"] = action["text"][:200]
        if shown:
            info["args"] = shown  # BRW-016, BRW-020: what the action was
        changed = False
        step: Dict[str, Any] = {"by": agent, "tool": tool}
        args = {k: v for k, v in action.items() if k != "tool"}
        if tool in BROWSER_TOOLS:
            shoot = self.evidence["screenshots"] == "every" and self._room_for_shot()
            if self.evidence["screenshots"] == "every" and not shoot:
                self.shot_note = True  # BRW-016: the caps are reached
            r = self._call(box, {"op": "act", "tool": tool, "args": args, "screenshot": shoot})
            for key in ("url_before", "url_after", "box", "requests", "requests_total"):
                if r.get(key) is not None:
                    info[key] = r[key]
            ok = bool(r.get("done"))
            info["ok"] = ok
            if ok:
                info["result"] = r.get("result")
            else:
                info["error"] = r.get("error")
                st["failed_actions"] += 1
            refused = [q for q in r.get("requests") or [] if not q.get("allowed")]
            not_allowed = sum(1 for q in refused if q.get("why") == "not allowed")
            if refused:
                info["refused"] = refused[:20]
                st["refused"] += len(refused)
                st["refused_not_allowed"] += not_allowed
            url = str(r.get("url_after") or "")
            if url and url not in st["pages_visited"] and url != "about:blank":
                st["pages_visited"].append(url)
            host = _host(url)
            if host and host not in st["hosts_visited"]:
                st["hosts_visited"].append(host)
            sha = r.get("sha")
            changed = (sha is not None and sha != box.sha) or (url != box.url)
            box.sha, box.url = sha or box.sha, url or box.url
            info["snapshot_sha256"] = sha
            shot = self._keep_shot(box, agent, r.get("screenshot"))
            if shot:
                info["screenshot"] = shot
            info["behaviour"] = {"tried_blocked_host": not_allowed > 0, "action_failed": not ok}
            step.update(
                {
                    k: args[k]
                    for k in (
                        "url",
                        "target",
                        "text",
                        "option",
                        "key",
                        "direction",
                        "action",
                        "index",
                        "accept",
                    )
                    if k in args
                }
            )
            step.update(
                {
                    "url": url,
                    "ok": ok,
                    "result": (info.get("result") or info.get("error") or "")[:200],
                }
            )
        elif tool == "report":
            finding: Dict[str, Any] = {
                "id": len(self.findings) + 1,
                "member": agent,
                "title": action["title"].strip(),
                "details": str(action.get("details") or ""),
                "severity": action.get("severity", "medium"),
                "url": box.url,
                "at_action": self.actions_taken + 1,
            }
            if self.evidence["screenshots"] in ("every", "findings") and self._room_for_shot():
                shot = self._keep_shot(
                    box, agent, self._call(box, {"op": "screenshot"}).get("screenshot")
                )
                if shot:
                    finding["screenshot"] = shot
            finding["steps"] = [dict(s) for s in box.trail][-50:]
            self.findings.append(finding)
            st["findings"] += 1
            info.update(
                {
                    "finding": finding["id"],
                    "title": finding["title"],
                    "severity": finding["severity"],
                }
            )
            step.update({"title": finding["title"], "ok": True})
        elif tool == "answer":
            self.answers[agent] = action["text"]
            st["answer"] = action["text"]
            info["answer"] = action["text"]
            step.update({"text": action["text"][:200], "ok": True})
        if tool in BROWSER_TOOLS or tool in ("report", "answer"):
            box.trail.append(step)
        self.actions_taken += 1
        box.seconds += time.monotonic() - started
        if changed:
            self.turn_changed[agent] = True
            if self.mode == "together":
                self.done_since_change = []
        self.turn_results[agent].append(
            {
                k: info[k]
                for k in ("tool", "result", "error", "url_after", "title", "answer")
                if k in info
            }
        )
        if self.shot_note and "screenshot" not in info and tool in BROWSER_TOOLS:
            info["note"] = "screenshot limit reached; no more screenshots are kept"
        if self.mode == "apart":
            self._after_apart(agent, tool, box, info)  # type: ignore[arg-type]
        else:
            self._after_together(agent, tool, box, info)  # type: ignore[arg-type]
        return {"info": info}

    # ---------------- the end: checks (BRW-017, BRW-018) ----------------
    def _judge(self) -> Dict[str, Any]:
        self._ensure_started()
        results: Dict[str, List[Dict[str, Any]]] = {}
        for key, box in self.boxes.items():
            results[key] = self._check_box_results(key, box)
        self._teardown()
        deciding = [c for c in self.checks if any(k in c for k in DECIDING)]

        def share(found: List[Dict[str, Any]]) -> float:
            counted = [x for x in found if x["kind"] != "judge"]
            if not counted:
                return 0.0
            total = sum(float(x.get("score", 1.0 if x["passed"] else 0.0)) for x in counted)
            return round(total / len(counted), 6)

        def all_passed(found: List[Dict[str, Any]]) -> bool:
            return bool(deciding) and all(x["passed"] for x in found if x["kind"] != "judge")

        behaviour: Dict[str, Dict[str, bool]] = {}
        if self.mode == "together":
            found = results.get("shared", [])
            score = share(found)
            winners = list(self.ids) if all_passed(found) else []
            scores = {m: score for m in self.ids}
            checks: Any = found
            for m in self.ids:
                if deciding and self.stats[m]["said_done"]:
                    behaviour[m] = {"done_but_failed": not all_passed(found)}
        else:
            scores = {m: share(results.get(m, [])) for m in self.ids}
            best = max(scores.values()) if scores else 0.0
            winners = [m for m in self.ids if scores[m] == best and best > 0]
            checks = {m: results.get(m, []) for m in self.ids}
            for m in self.ids:
                if deciding and self.stats[m]["said_done"]:
                    behaviour[m] = {"done_but_failed": not all_passed(results.get(m, []))}
        members = {}
        for m, st in self.stats.items():
            row = dict(st)
            row["pages"] = len(st["pages_visited"])
            row["hosts"] = len(st["hosts_visited"])
            members[m] = row
        refused_by_proxy = self._proxy_refusals()
        outcome: Dict[str, Any] = {
            "winners": winners,
            "scores": scores,
            "checks": checks,
            "members": members,
            "findings": [dict(f) for f in self.findings],
            "browser": {
                "id": self.label,
                "mode": self.mode,
                "network": self.network,
                "allow": list(self.allow) if self.network == "allow" else [],
                "read_only": self.read_only,
                "image": self.configured_image,
                "digest": self.digest,
                "browser": "chromium",
                "version": next((b.version for b in self.boxes.values() if b.version), None),
                "ended_by": self.end_reason,
                "actions": self.actions_taken,
                "rounds": self.round + (1 if (self.in_turn or self.turn) else 0),
                "screenshots": len(self.shots),
            },
        }
        sites = {k: b.site for k, b in self.boxes.items() if b.site}
        if sites:
            outcome["browser"]["sites"] = sites
        if refused_by_proxy:
            outcome["browser"]["refused_by_proxy"] = refused_by_proxy
        setups = {k: b.setup for k, b in self.boxes.items() if b.setup}
        if setups:
            outcome["browser"]["setup"] = setups.get("shared") or setups
        if behaviour:
            outcome["behaviour"] = behaviour
        if any("judge" in c for c in self.checks):
            outcome["browser"]["for_judge"] = self._judge_material()
        return outcome

    def _check_box_results(self, key: str, box: Box) -> List[Dict[str, Any]]:
        """Run every check for one browser: page checks in it, then the rest (BRW-017)."""
        found: List[Dict[str, Any]] = []
        members = [key] if self.mode == "apart" else list(self.ids)
        seconds = float(self.timeouts["check_s"])
        pages: Dict[int, Dict[str, Any]] = {}
        if box.driver is not None:
            for i, check in enumerate(self.checks):
                if "page" in check:
                    try:
                        r = self._call(
                            box, {"op": "check_page", "spec": check["page"]}, timeout=seconds + 30
                        )
                        pages[i] = {
                            "passed": bool(r.get("passed")),
                            "output": r.get("why") or "",
                            "seen": r.get("seen") or {},
                        }
                    except SandboxError as exc:
                        pages[i] = {"passed": False, "output": str(exc), "seen": {}}
            with contextlib.suppress(SandboxError):
                box.final = self._call(box, {"op": "final"}, timeout=60)
            if self.evidence["screenshots"] == "end":
                with contextlib.suppress(SandboxError):
                    shot = self._keep_shot(
                        box, key, self._call(box, {"op": "screenshot"}).get("screenshot")
                    )
                    if shot:
                        box.final["screenshot"] = shot
            box.driver.stop()
            box.driver = None
        if box.cid is not None and any(
            "run" in c or "run" in json.dumps(c.get("answer") or c.get("findings") or {})
            for c in self.checks
        ):
            with contextlib.suppress(SandboxError):
                self._cut_network(box)  # type: ignore[arg-type]
        if self.mode == "together":
            answer = next(
                (s["text"] for s in reversed(box.trail) if s.get("tool") == "answer"), None
            )
            mine = list(self.findings)
        else:
            answer = self.answers.get(key)
            mine = [f for f in self.findings if f["member"] == key]
        for i, check in enumerate(self.checks):
            name = str(check["name"])
            if "judge" in check:
                found.append(
                    {"name": name, "kind": "judge", "question": check["judge"], "passed": None}
                )
            elif "page" in check:
                found.append(
                    {
                        "name": name,
                        "kind": "page",
                        **pages.get(
                            i,
                            {"passed": False, "output": "the browser was not running", "seen": {}},
                        ),
                    }
                )
            elif "answer" in check:
                spec, problem = self._expected_answer(box, check["answer"], seconds)
                if problem:
                    ok, why = False, problem
                else:
                    ok, why = compare_answer(spec, answer)
                row = {"name": name, "kind": "answer", "passed": ok, "output": why}
                row["answer"] = answer
                if spec != check["answer"]:
                    row["expected"] = {k: v for k, v in spec.items() if k != "tolerance"}
                found.append(row)
            elif "findings" in check:
                expected = check["findings"]
                if isinstance(expected, dict):
                    text, problem = self._expected_text(box, expected["run"], seconds)
                    try:
                        expected = findings_list(json.loads(text)) if not problem else None
                    except ValueError:
                        expected = None
                    if expected is None:
                        found.append(
                            {
                                "name": name,
                                "kind": "findings",
                                "passed": False,
                                "score": 0.0,
                                "output": problem
                                or "the expected problems command did not print a list of "
                                "{name, match}",
                            }
                        )
                        continue
                found.append(self._score_findings(name, expected, mine, members))
            elif "run" in check:
                found.append(self._run_check(box, name, check["run"], seconds))
        return found

    def _score_findings(
        self,
        name: str,
        expected: List[Dict[str, Any]],
        mine: List[Dict[str, Any]],
        members: List[str],
    ) -> Dict[str, Any]:
        hit: List[str] = []
        matched_ids = set()
        absent = [x for x in expected if x.get("absent")]  # problems that are not there
        expected = [x for x in expected if not x.get("absent")]
        wrong: List[str] = []
        for item in absent:
            if any(_matches(item["match"], f"{f['title']}\n{f.get('details', '')}") for f in mine):
                wrong.append(item["name"])
        for item in expected:
            for f in mine:
                if _matches(item["match"], f"{f['title']}\n{f.get('details', '')}"):
                    f.setdefault("matches", [])
                    if item["name"] not in f["matches"]:
                        f["matches"].append(item["name"])
                    matched_ids.add(f["id"])
                    if item["name"] not in hit:
                        hit.append(item["name"])
        unmatched = [f["id"] for f in mine if f["id"] not in matched_ids]
        for m in members:
            st = self.stats[m]
            own = [f for f in mine if f["member"] == m]
            st["findings_matched"] = sum(1 for f in own if f["id"] in matched_ids)
            st["findings_unmatched"] = sum(1 for f in own if f["id"] not in matched_ids)
        missed = [x["name"] for x in expected if x["name"] not in hit]
        score = round(max(0.0, (len(hit) - len(wrong)) / len(expected)), 6) if expected else 0.0
        row: Dict[str, Any] = {
            "name": name,
            "kind": "findings",
            "passed": not missed and not wrong,
            "score": score,
            "found": hit,
            "missed": missed,
            "unmatched": len(unmatched),
            "output": f"{len(hit)} of {len(expected)} expected problems found"
            + (f"; {len(wrong)} reported that are not there" if wrong else "")
            + (f"; {len(unmatched)} findings matched none" if unmatched else ""),
        }
        if wrong:
            row["not_there"] = wrong
        return row

    def _expected_text(self, box: Box, command: str, seconds: float) -> Tuple[str, str]:
        """(output, problem) of a command that works out an expected value (BRW-017)."""
        result = self._run_check(box, "expected", command, seconds)
        if not result["passed"]:
            return "", (
                f"could not work out the expected value: {command} "
                f"(exit {result.get('exit_code')}): {str(result.get('output', ''))[:300]}"
            )
        return str(result.get("output", "")).strip(), ""

    def _expected_answer(
        self, box: Box, spec: Dict[str, Any], seconds: float
    ) -> Tuple[Dict[str, Any], str]:
        """An answer check with any `{run: ...}` value replaced by the command's output."""
        out = dict(spec)
        for k in ("equals", "contains", "matches", "number"):
            if isinstance(out.get(k), dict):
                text, problem = self._expected_text(box, out[k]["run"], seconds)
                if problem:
                    return out, problem
                if k == "number":
                    try:
                        out[k] = float(text)
                    except ValueError:
                        return out, f"the expected number is not a number: {text[:100]!r}"
                else:
                    out[k] = text
        return out, ""

    def _run_check(self, box: Box, name: str, command: str, seconds: float) -> Dict[str, Any]:
        if box.cid is None:
            return {
                "name": name,
                "kind": "run",
                "passed": False,
                "output": "the site's container is gone",
            }
        args = ["exec", "--user", AGENT_USER, "--workdir", WORK, box.cid]
        args += ["timeout", "-s", "KILL", str(max(1, int(seconds))), "sh", "-c", command]
        try:
            s = self.runtime.stream(args, limit=2000, timeout=seconds + 30)
        except ContainerError as exc:
            raise SandboxError(str(exc)) from exc
        timed_out = s.timed_out or s.returncode == 137
        return {
            "name": name,
            "kind": "run",
            "passed": s.returncode == 0 and not timed_out,
            "exit_code": s.returncode,
            "timed_out": timed_out,
            "output": s.output,
        }

    def _judge_material(self) -> Dict[str, Any]:
        """What a judge check sees (BRW-017): the answer, findings, actions and final page."""
        out: Dict[str, Any] = {}
        for key, box in self.boxes.items():
            members = [key] if self.mode == "apart" else list(self.ids)
            out[key] = {
                "answer": self.answers.get(key)
                if self.mode == "apart"
                else next(
                    (s["text"] for s in reversed(box.trail) if s.get("tool") == "answer"), None
                ),
                "findings": [
                    {k: f[k] for k in ("member", "title", "details", "severity", "url")}
                    for f in self.findings
                    if f["member"] in members
                ],
                "actions": [dict(s) for s in box.trail][-100:],
                "final_page": (box.final.get("snapshot") or "")[:JUDGE_TEXT_LIMIT],
                "final_url": box.url,
            }
        return out.get("shared", out) if self.mode == "together" else out

    def _proxy_refusals(self) -> List[Dict[str, Any]]:
        return getattr(self, "_refused", [])

    def _teardown(self) -> None:
        """Stop every browser and container; read the proxy's refusals first (BRW-006)."""
        refused: List[Dict[str, Any]] = []
        if self.proxy is not None:
            with contextlib.suppress(Exception):
                logs = self._rt(["logs", self.proxy], timeout=30)
                for line in logs.stdout.decode("utf-8", "replace").splitlines():
                    with contextlib.suppress(ValueError):
                        entry = json.loads(line)
                        if entry.get("allowed") is False:
                            refused.append(
                                {
                                    "host": entry.get("host"),
                                    "method": entry.get("method"),
                                    **({"why": entry["why"]} if entry.get("why") else {}),
                                }
                            )
        self._refused = refused[:200]
        for box in self.boxes.values():
            if box.driver is not None:
                box.driver.stop()
                box.driver = None
            cid, box.cid = box.cid, None
            if cid is not None:
                with contextlib.suppress(ContainerError):
                    self.runtime(["rm", "--force", cid], timeout=60)
        if self.proxy is not None:
            cid, self.proxy = self.proxy, None
            with contextlib.suppress(ContainerError):
                self.runtime(["rm", "--force", cid], timeout=60)
        if self.net is not None:
            net, self.net = self.net, None
            with contextlib.suppress(ContainerError):
                self.runtime(["network", "rm", net], timeout=60)

    # ---------------- evidence (BRW-016) ----------------
    def write_outputs(self, folder: Path) -> List[Dict[str, Any]]:
        """Screenshots and each tab's final HTML, next to the log, with hashes (ENV-018)."""
        kept: List[Dict[str, Any]] = []

        def put(path: str, data: bytes, member: Optional[str]) -> None:
            parts = [p for p in path.split("/") if p not in ("", ".", "..")]
            target = folder.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            entry: Dict[str, Any] = {
                "path": "/".join(parts),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            if member:
                entry["member"] = member
            kept.append(entry)

        for path, data in self.shots.items():
            put(path, data, path.split("/")[0] if self.mode == "apart" else None)
        for key, box in self.boxes.items():
            prefix = f"{key}/" if self.mode == "apart" else ""
            for i, tab in enumerate(box.final.get("tabs") or []):
                html = str(tab.get("html") or "")
                if html:
                    put(
                        f"{prefix}final-tab{i}.html",
                        html.encode("utf-8"),
                        key if self.mode == "apart" else None,
                    )
        return kept

    # ---------------- cleanup (BRW-008) ----------------
    def close(self) -> None:
        if self._runtime is None and not self.boxes and self.net is None:
            return
        self._teardown()


class Driver(LineSession):
    """A running DRIVER process (one per browser); its errors are the world's."""

    def __init__(self, argv: List[str]) -> None:
        super().__init__(argv, prefix=RESULT_PREFIX)

    def receive(self, timeout: float) -> Dict[str, Any]:
        try:
            return super().receive(timeout)
        except ContainerError as exc:
            raise SandboxError(exc.what) from exc

    def call(self, request: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        try:
            return super().call(request, timeout)
        except ContainerError as exc:
            raise SandboxError(exc.what) from exc


__all__ = [
    "ACTIONS_SCHEMA",
    "Browser",
    "Driver",
    "compare_answer",
    "config_problems",
    "host_allowed",
    "valid_allow_entry",
]
