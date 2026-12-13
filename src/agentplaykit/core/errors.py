# SPDX-License-Identifier: MIT
"""Error records and the catalog of error codes (SPEC-023).

Every problem shown to a user is one record: a stable `code`, `what` happened in one plain
sentence, `where` when known, the `fix`, and a `docs` link to the Troubleshooting page. The
terminal, the log, the replay page, reports and experiments all show the same records.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

DOCS = "https://agentplay.itejas.dev/troubleshooting/"
MAX_WHAT = 300  # ERR-003


class Code(NamedTuple):
    kind: str  # config, environment, serving, provider, agent, human, world, evaluator, limit,
    #            run, internal
    title: str  # a short description, used as the Troubleshooting heading
    fix: str  # the default fix


CATALOG: Dict[str, Code] = {
    # config: problems found before a run starts
    "config.invalid": Code(
        "config", "A scenario, experiment or setting is not valid", "fix the field named"
    ),
    "config.missing_key": Code(
        "config",
        "An API key variable is not set",
        "set the environment variable that holds the key, in the same terminal",
    ),
    "config.missing_extra": Code(
        "config",
        "An optional extra is not installed",
        'install the extra the message names, such as pip install "agentplaykit[hf]"',
    ),
    # environment: this computer
    "environment.python": Code(
        "environment", "This Python is too old", "install Python 3.8 or newer"
    ),
    "environment.runtime_missing": Code(
        "environment",
        "No container runtime is available",
        "install Docker or Podman and start it; only sandbox worlds need it",
    ),
    "environment.not_writable": Code(
        "environment",
        "AgentPlay cannot write its files here",
        "run from a folder you can write to, or choose another one with --out",
    ),
    "environment.no_gpu": Code(
        "environment",
        "The container runtime cannot use a GPU",
        "install the NVIDIA Container Toolkit and restart the runtime, or set serve.gpus: none",
    ),
    # serving: a model container AgentPlay starts (SPEC-033)
    "serving.failed": Code(
        "serving",
        "A model container did not start or stopped",
        "read the server's log under serving/ next to the run log, or watch it start with "
        "agentplaykit model serve",
    ),
    "serving.out_of_memory": Code(
        "serving",
        "A model container ran out of memory",
        "serve a smaller model or quantisation, or give it more memory with serve.memory",
    ),
    # provider: the model service an agent calls
    "provider.auth": Code(
        "provider",
        "The model service rejected the API key",
        "check that the key variable holds a valid key for this service, with the access needed",
    ),
    "provider.model_not_found": Code(
        "provider",
        "The model does not exist, or is no longer available",
        "use a model id your key can use, copied from the service's model list",
    ),
    "provider.rate_limited": Code(
        "provider",
        "The model service is limiting how fast you can send requests",
        "wait a minute and try again, run fewer games at once, or raise the agent's retries",
    ),
    "provider.quota": Code(
        "provider",
        "Your quota or credits at the model service are used up",
        "add credits or wait for the quota to reset, or use another model",
    ),
    "provider.bad_request": Code(
        "provider",
        "The model service rejected the request",
        "check the agent's config (model id and options) against the service's documentation",
    ),
    "provider.no_structured_output": Code(
        "provider",
        "The model service cannot limit replies to the legal moves",
        'remove "constrain: true" from the agent\'s config, or update the server to a version '
        "that supports structured output",
    ),
    "provider.unavailable": Code(
        "provider",
        "The model service had an error on its side",
        "wait and run it again later; the service may be down or overloaded",
    ),
    "provider.unreachable": Code(
        "provider",
        "AgentPlay cannot reach the model service",
        "check the address (base_url), the network, and that a local server is running",
    ),
    "provider.timeout": Code(
        "provider",
        "The model service did not answer in time",
        "run it again, or raise the agent's timeout_s; large or local models can be slow",
    ),
    # agent: what an agent sent back
    "agent.format": Code(
        "agent",
        "The agent's reply could not be read",
        "set json_mode: true, add wrap: [format_hints], or use a larger model; the reply needs "
        'an "action"',
    ),
    "agent.crashed": Code(
        "agent",
        "The agent's code failed",
        "fix the agent's (or wrapper's) code; run agentplaykit test on its file",
    ),
    # world: the environment
    "world.rejected": Code(
        "world",
        "The world rejected a move",
        "add wrap: [format_hints] to the agent, set json_mode: true, or raise limits.max_illegal",
    ),
    "world.bug": Code(
        "world",
        "The world's code failed",
        "fix the world's code at the file and line shown; run agentplaykit test on its file",
    ),
    "world.unreachable": Code(  # SPEC-034
        "world",
        "AgentPlay cannot reach the world server",
        "start the world server (or check its url and start command), then try again",
    ),
    "world.protocol": Code(  # SPEC-034
        "world",
        "The world server's answer does not follow the protocol",
        "fix the server; agentplaykit test <url> checks every answer",
    ),
    # evaluator: checkers and judges
    "evaluator.invalid_result": Code(
        "evaluator",
        "An evaluator gave a result that is not valid",
        "for the judge: use a larger model or json_mode: true; for your own: return eval_result()",
    ),
    "evaluator.bug": Code(
        "evaluator",
        "An evaluator's code failed",
        "fix the evaluator's code; the run itself is not affected",
    ),
    # limit: a run reached one of its limits
    "limit.steps": Code("limit", "The run reached max_steps", "raise limits.max_steps"),
    "limit.time": Code("limit", "The run reached max_seconds", "raise limits.max_seconds"),
    "limit.cost": Code("limit", "The run reached max_cost_usd", "raise limits.max_cost_usd"),
    "limit.tokens": Code(
        "limit",
        "The run reached max_tokens",
        "set the agent's price so the cost limit applies, or raise limits.max_tokens",
    ),
    # human: a person playing (SPEC-027)
    "human.no_terminal": Code(
        "human",
        "A human player has no terminal to type moves in",
        "run it in a terminal, or add --live to play in the browser",
    ),
    "human.not_here": Code(
        "human",
        "A human player cannot be seated here",
        "use `agentplaykit play <scenario> --human` to play a game yourself",
    ),
    # run: how a run ended without an error
    "run.interrupted": Code("run", "The run was stopped", "run it again to play it to the end"),
    # internal: a bug in AgentPlay itself
    "internal.bug": Code(
        "internal",
        "AgentPlay hit an unexpected problem",
        "please report it at https://github.com/thetejasmagade/agentplay/issues with the "
        "command you ran; add --debug to see the details",
    ),
}


def clean(text: Any, limit: int = MAX_WHAT) -> str:
    """One plain line of at most `limit` characters (ERR-003)."""
    one = re.sub(r"\s+", " ", str(text)).strip()
    return one if len(one) <= limit else one[: limit - 3].rstrip() + "..."


def docs_link(code: str) -> str:
    return DOCS + "#" + code


def record(
    code: str,
    what: str,
    fix: Optional[str] = None,
    where: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """An error record (ERR-001). `fix` defaults to the code's catalog fix."""
    if code not in CATALOG:
        raise KeyError(f"unknown error code {code!r}")
    rec: Dict[str, Any] = {
        "code": code,
        "what": clean(what),
        "fix": clean(fix or CATALOG[code].fix, 400),
        "docs": docs_link(code),
    }
    if where:
        rec["where"] = dict(where)
    return rec


def where_text(where: Optional[Dict[str, Any]]) -> str:
    if not where:
        return ""
    if "file" in where:
        line = f":{where['line']}" if where.get("line") else ""
        field = f":{where['field']}" if where.get("field") else ""
        return f"{where['file']}{line}{field}"
    parts = []
    if "agent" in where:
        parts.append(f"agent {where['agent']}")
    if "step" in where:
        parts.append(f"step {where['step']}")
    if "log" in where:
        parts.append(str(where["log"]))
    return ", ".join(parts)


def format_line(rec: Dict[str, Any], prefix: str = "error: ") -> str:
    """`error: <what> (<where>) -> <fix> [<code>]` (CLI-007)."""
    place = where_text(rec.get("where"))
    place = f" ({place})" if place else ""
    fix = f" -> {rec['fix']}" if rec.get("fix") else ""
    return f"{prefix}{rec['what']}{place}{fix} [{rec['code']}]"


_STATUS = re.compile(r"\b(\d{3}) from ")


def infer_code(event: Dict[str, Any]) -> str:
    """The code for an event written before SPEC-023, from its text (ERR-019)."""
    if isinstance(event.get("code"), str):
        return str(event["code"])
    kind = event.get("type")
    if kind == "step_result" and not event.get("ok", True):
        return "world.rejected"
    message = str(event.get("message") or event.get("error") or "")
    if kind == "agent_error":
        return (
            "agent.crashed" if message.startswith(("agent raised", "wrapper")) else "agent.format"
        )
    if kind == "provider_error" or (kind == "run_end" and event.get("reason") == "aborted"):
        match = _STATUS.search(message)
        if match:
            return status_code(int(match.group(1)), message)
        if "cannot reach" in message or "refused" in message:
            return "provider.unreachable"
        if "no response" in message:
            return "provider.timeout"
    if kind == "run_end" and event.get("reason") == "world_error":
        return "world.bug"
    return "unknown"


QUOTA_WORDS = ("quota", "credit", "billing", "insufficient", "balance", "exceeded your current")
GONE_WORDS = (
    "not found",
    "does not exist",
    "no longer available",
    "not supported",
    "unknown model",
    "invalid model",
    "decommissioned",
)


def status_code(status: int, message: str = "") -> str:
    """The provider code for an HTTP status and the provider's message (ERR-006)."""
    text = message.lower()
    if status in (401, 403):
        return "provider.auth"
    if status == 404 or (
        status in (400, 422) and "model" in text and any(w in text for w in GONE_WORDS)
    ):
        return "provider.model_not_found"
    if status == 402 or (status == 429 and any(w in text for w in QUOTA_WORDS)):
        return "provider.quota"
    if status == 429:
        return "provider.rate_limited"
    if status in (400, 409, 413, 422):
        return "provider.bad_request"
    if status >= 500:
        return "provider.unavailable"
    return "provider.bad_request"


def run_problem(end: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The error record of a run from its `run_end` event, or None when nothing went wrong.

    Uses `explanation` when the log has one, and infers it for older logs (ERR-019)."""
    if not isinstance(end, dict) or end.get("type", "run_end") != "run_end":
        return None
    explanation = end.get("explanation")
    if isinstance(explanation, dict):
        return explanation if isinstance(explanation.get("code"), str) else None
    reason = end.get("reason")
    if reason not in ("forfeit", "aborted", "world_error"):
        return None
    code = "world.rejected" if reason == "forfeit" else infer_code({**end, "type": "run_end"})
    if code == "unknown":
        return {"code": "unknown", "what": clean(end.get("error") or reason), "fix": ""}
    return record(code, str(end.get("error") or reason))


def group_errors(items: Iterable[Tuple[Dict[str, Any], str]]) -> List[Dict[str, Any]]:
    """Error records grouped by code: count, an example, the fix and where it first happened,
    most common first (ERR-015). `items` are (record, where) pairs, such as a log path."""
    groups: Dict[str, Dict[str, Any]] = {}
    for rec, where in items:
        code = rec.get("code") if isinstance(rec, dict) else None
        if not isinstance(code, str):
            continue
        group = groups.setdefault(
            code,
            {
                "code": code,
                "count": 0,
                "what": str(rec.get("what", "")),
                "fix": str(rec.get("fix") or (CATALOG[code].fix if code in CATALOG else "")),
                "first": where,
            },
        )
        group["count"] += 1
    return sorted(groups.values(), key=lambda g: (-g["count"], g["code"]))


__all__ = [
    "CATALOG",
    "DOCS",
    "Code",
    "clean",
    "docs_link",
    "format_line",
    "group_errors",
    "infer_code",
    "record",
    "run_problem",
    "status_code",
    "where_text",
]
