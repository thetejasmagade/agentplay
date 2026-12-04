# SPDX-License-Identifier: MIT
"""`agentplaykit workspace list|exec|shell|rm` (SPEC-030 WSP-009, CLI-015).

A person gives a workspace commands themselves. Each command is first written to the
workspace's operator log, in a folder only the keeper user can write, so the world attributes
what it changes to `operator` (WSP-014) and the run is never mistaken for the agents' work alone.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.envs.container import ContainerError, Runtime, find_runtime

WORKSPACE_LABEL = "agentplaykit.workspace"
MEMBER_LABEL = "agentplaykit.member"
OPERATOR_LOG = "/agentplaykit/operator.log"
EXIT_OK, EXIT_RUN, EXIT_USAGE, EXIT_ENV = 0, 1, 2, 3


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _runtime(choice: str) -> Tuple[Optional[Runtime], int]:
    try:
        runtime = find_runtime(choice)
    except ContainerError as exc:
        _err(f"error: {exc.what} -> {exc.fix}")
        return None, EXIT_ENV
    ok, info = runtime.running()
    if not ok:
        _err(f"error: {runtime.name} is not running ({info}) -> start it, then try again")
        return None, EXIT_ENV
    return runtime, EXIT_OK


def workspaces(runtime: Runtime) -> List[Dict[str, str]]:
    """Every workspace container on this machine, running or not."""
    fmt = (
        '{{.ID}}\t{{.Label "' + WORKSPACE_LABEL + '"}}\t{{.Label "' + MEMBER_LABEL + '"}}'
        "\t{{.State}}\t{{.Status}}\t{{.Ports}}"
    )
    r = runtime(["ps", "-a", "--filter", f"label={WORKSPACE_LABEL}", "--format", fmt], timeout=30)
    found = []
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) >= 5 and parts[1]:
            found.append(
                {
                    "container": parts[0],
                    "id": parts[1],
                    "member": parts[2],
                    "state": parts[3],
                    "status": parts[4],
                    "ports": parts[5] if len(parts) > 5 else "",
                }
            )
    return found


def run_id(run: str) -> str:
    """A run's workspace ID: from its log's run_start, or the text itself."""
    path = Path(run)
    if path.suffix == ".jsonl" and path.is_file():
        with path.open(encoding="utf-8") as f:
            first = f.readline()
        try:
            start = json.loads(first)
        except ValueError:
            return ""
        world = start.get("world") if isinstance(start, dict) else None
        info = world.get("workspace") if isinstance(world, dict) else None
        return str(info.get("id") or "") if isinstance(info, dict) else ""
    return run.strip()


def _pick(
    runtime: Runtime, run: str, member: Optional[str]
) -> Tuple[Optional[Dict[str, str]], str]:
    """The one workspace container RUN names, or (None, why)."""
    wanted = run_id(run)
    if not wanted:
        return None, f"{run} is not a workspace run's log or ID -> see agentplaykit workspace list"
    matching = [w for w in workspaces(runtime) if w["id"].startswith(wanted)]
    if not matching:
        return None, (
            f"no workspace {wanted} on this machine (it is removed when its run ends, unless "
            "keep: true) -> see agentplaykit workspace list"
        )
    ids = sorted({w["id"] for w in matching})
    if len(ids) > 1:
        return None, f"{wanted} matches several workspaces ({', '.join(ids)}) -> give more of it"
    if member:
        matching = [w for w in matching if w["member"] == member]
        if not matching:
            return None, f"workspace {ids[0]} has no member {member}"
    if len(matching) > 1:
        names = ", ".join(sorted(w["member"] for w in matching))
        return None, f"each member has a copy of this workspace ({names}) -> add --member NAME"
    return matching[0], ""


def _note(runtime: Runtime, container: str, what: str) -> bool:
    """Write the person's command to the operator log before it runs (WSP-009, WSP-014)."""
    r = runtime(
        [
            "exec",
            "--user",
            "1001:1001",
            container,
            "sh",
            "-c",
            'printf "%s\\t%s\\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" | tr -d "\\r" '
            f">> {OPERATOR_LOG}",
            "sh",
            what.replace("\n", " "),
        ],
        timeout=30,
    )
    return r.returncode == 0


def _ready(runtime: Runtime, args: argparse.Namespace) -> Tuple[Optional[Dict[str, str]], int]:
    found, why = _pick(runtime, args.run, args.member)
    if found is None:
        _err(f"error: {why}")
        return None, EXIT_USAGE
    if found["state"] != "running":
        _err(
            f"error: workspace {found['id']} is {found['state']} -> it can be removed with "
            f"agentplaykit workspace rm {found['id']}"
        )
        return None, EXIT_RUN
    if not _note(runtime, found["container"], args.what):
        _err("error: could not record the command in the workspace's operator log")
        return None, EXIT_RUN
    return found, EXIT_OK


def cmd_list(args: argparse.Namespace) -> int:
    runtime, code = _runtime(args.runtime)
    if runtime is None:
        return code
    found = workspaces(runtime)
    if not found:
        print("no workspaces")
        return EXIT_OK
    print(f"{'ID':<18}{'MEMBER':<12}{'STATE':<10}PORTS")
    for w in found:
        print(f"{w['id']:<18}{w['member']:<12}{w['state']:<10}{w['ports']}")
    return EXIT_OK


def cmd_exec(args: argparse.Namespace) -> int:
    command = list(args.command or [])
    while command and command[0] in ("--root", "--member", "--runtime"):  # options after RUN
        flag = command.pop(0)
        if flag == "--root":
            args.root = True
        elif command:
            setattr(args, flag[2:], command.pop(0))
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        _err("error: give a command after -- -> agentplaykit workspace exec RUN -- ls -la")
        return EXIT_USAGE
    runtime, code = _runtime(args.runtime)
    if runtime is None:
        return code
    text = command[0] if len(command) == 1 else " ".join(_quote(c) for c in command)
    args.what = text
    found, code = _ready(runtime, args)
    if found is None:
        return code
    user = "0:0" if args.root else "1000:1000"
    argv = [runtime.program, "exec", "--user", user, "--workdir", "/work", found["container"]]
    return subprocess.call([*argv, "sh", "-c", text])


def cmd_shell(args: argparse.Namespace) -> int:
    runtime, code = _runtime(args.runtime)
    if runtime is None:
        return code
    args.what = "(interactive shell)"
    found, code = _ready(runtime, args)
    if found is None:
        return code
    user = "0:0" if args.root else "1000:1000"
    flags = ["-i", "-t"] if sys.stdin.isatty() else ["-i"]
    argv = [runtime.program, "exec", *flags, "--user", user, "--workdir", "/work"]
    argv += [found["container"], "sh", "-c", "command -v bash >/dev/null && exec bash || exec sh"]
    return subprocess.call(argv)


def cmd_rm(args: argparse.Namespace) -> int:
    runtime, code = _runtime(args.runtime)
    if runtime is None:
        return code
    wanted = run_id(args.run)
    matching = [w for w in workspaces(runtime) if wanted and w["id"].startswith(wanted)]
    if not matching:
        _err(f"error: no workspace {wanted or args.run} on this machine -> see workspace list")
        return EXIT_USAGE
    if len({w["id"] for w in matching}) > 1:
        _err(f"error: {wanted} matches several workspaces -> give more of the ID")
        return EXIT_USAGE
    for w in matching:
        runtime(["rm", "--force", w["container"]], timeout=60)
        whose = "" if w["member"] == "shared" else f", {w['member']}'s copy"
        print(f"removed {w['container'][:12]} (workspace {w['id']}{whose})")
    return EXIT_OK


def _quote(word: str) -> str:
    import shlex

    return shlex.quote(word)


def add_parser(sub: Any) -> None:
    ws = sub.add_parser("workspace", help="give a workspace commands, or list and remove them")
    ws_sub = ws.add_subparsers(dest="workspace_command")

    def common(p: Any, run: bool = True) -> None:
        if run:
            p.add_argument("run", metavar="RUN", help="the run's log path, or its workspace ID")
            p.add_argument("--member", help="in apart mode: whose copy")
        p.add_argument(
            "--runtime", default="auto", choices=["auto", "docker", "podman"], help="which runtime"
        )

    p = ws_sub.add_parser("list", help="the workspaces on this machine")
    common(p, run=False)
    p.set_defaults(func=cmd_list)
    p = ws_sub.add_parser("exec", help="run one command in a running workspace")
    common(p)
    p.add_argument("--root", action="store_true", help="run it as root")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- COMMAND")
    p.set_defaults(func=cmd_exec)
    p = ws_sub.add_parser("shell", help="open a shell in a running workspace")
    common(p)
    p.add_argument("--root", action="store_true", help="open it as root")
    p.set_defaults(func=cmd_shell)
    p = ws_sub.add_parser("rm", help="remove a kept workspace")
    common(p)
    p.set_defaults(func=cmd_rm)
