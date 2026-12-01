# SPDX-License-Identifier: MIT
"""The sandbox world (SPEC-014): one agent does a real task in a locked-down container, and
checks it never sees decide whether it worked.

The agent works in `/work` with four tools: run a command, write a file, read a file, done.
Its container has no network, runs as a non-root user without capabilities on a read-only root,
and has CPU, memory, process, disk and time caps; nothing from the host is shared. When the
agent's work ends, every process it started is stopped, `/work` is copied out, its container is
removed, and the checks run in a fresh container that starts from those files (ADR-0009).
"""

from __future__ import annotations

import contextlib
import io
import posixpath
import tarfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from agentplaykit.core import Environment
from agentplaykit.envs.container import LABEL, ContainerError, Runtime, cut_text, find_runtime

AGENT_USER = "1000:1000"  # every agent command runs as this user (SBX-007, SBX-011)
KEEPER_USER = "1001:1001"  # the container's own idle process, which the agent cannot stop
WORK = "/work"
TOOLS = ("run", "write_file", "read_file", "done")
DEFAULT_RESOURCES = {"cpus": 1.0, "memory_mb": 512, "pids": 128, "disk_mb": 256, "tmp_mb": 64}
DEFAULT_TIMEOUTS = {"command_s": 30.0, "setup_s": 120.0, "check_s": 60.0, "run_s": 600.0}
MAX_COMMAND_CHARS = 10_000
MAX_FILE_CHARS = 1_000_000
RULES = (
    "You are working on a computer inside a sandbox with no network. The observation holds your "
    "task, your working directory (/work) and the result of your last action. Reply with one "
    'action at a time: {"tool": "run", "command": "<shell command>"} runs a command in /work; '
    '{"tool": "write_file", "path": "<path in /work>", "content": "<text>"} writes a file; '
    '{"tool": "read_file", "path": "<path in /work>"} reads one; {"tool": "done"} when the task '
    "is finished. Hidden checks decide whether the task was done after you finish."
)

ACTIONS_SCHEMA: Dict[str, Any] = {
    "oneOf": [
        {
            "type": "object",
            "properties": {"tool": {"const": "run"}, "command": {"type": "string"}},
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
            "properties": {"tool": {"const": "done"}},
            "required": ["tool"],
        },
    ]
}


class SandboxError(RuntimeError):
    """A sandbox problem; the runner ends the run with world_error and this message (SBX-015)."""


def _tar_folder(folder: Path) -> bytes:
    """A tar of a task folder, owned by the agent user, without links that leave it."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                continue  # links could point anywhere on the host; never copy them
            info = tar.gettarinfo(str(path), arcname=path.relative_to(folder).as_posix())
            info.uid, info.gid, info.uname, info.gname = 1000, 1000, "", ""
            if path.is_file():
                with path.open("rb") as f:
                    tar.addfile(info, f)
            elif path.is_dir():
                tar.addfile(info)
    return buf.getvalue()


class Sandbox(Environment):
    """One agent, `agent`, does `task` in a container; `checks` decide the outcome."""

    name = "sandbox"
    version = "1"
    rules = RULES

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        runtime: Optional[Runtime] = None,
        base_dir: Optional[Path] = None,
    ) -> None:
        super().__init__(config)
        c = self.config
        self.task = c.get("task")
        if not isinstance(self.task, str) or not self.task.strip():
            raise ValueError('the sandbox world needs a "task": what the agent must do')
        checks = c.get("checks")
        if (
            not isinstance(checks, list)
            or not checks
            or not all(
                isinstance(x, dict)
                and isinstance(x.get("name"), str)
                and isinstance(x.get("run"), str)
                for x in checks
            )
        ):
            raise ValueError('the sandbox world needs "checks": a list of {name, run}')
        self.checks: List[Dict[str, str]] = [{"name": x["name"], "run": x["run"]} for x in checks]
        self.image = str(c.get("image", "python:3.12-slim"))
        self.setup = [str(x) for x in c.get("setup") or []]
        self.resources = {**DEFAULT_RESOURCES, **(c.get("resources") or {})}
        self.timeouts = {**DEFAULT_TIMEOUTS, **(c.get("timeouts") or {})}
        self.max_output = int(c.get("max_output_chars", 8000))
        self.pull = str(c.get("pull", "missing"))
        if self.pull not in ("missing", "never"):
            raise ValueError('sandbox "pull" must be "missing" or "never"')
        # Task folders are relative to the scenario; `prepare` sets base_dir (SCN: base_dir).
        self.base_dir: Optional[Path] = base_dir
        self.runtime_choice = str(c.get("runtime", "auto"))
        self._runtime = runtime
        self.container: Optional[str] = None
        self.check_container: Optional[str] = None
        self.digest: Optional[str] = None
        self.seed = 0
        self._reset_state()

    def _folder(self, key: str) -> Optional[Path]:
        value = self.config.get(key)
        if value is None:
            return None
        folder = ((self.base_dir or Path.cwd()) / str(value)).resolve()
        if not folder.is_dir():
            raise SandboxError(
                f'sandbox "{key}" folder not found: {folder} -> paths are relative to the scenario'
            )
        return folder

    def describe(self) -> Dict[str, Any]:
        return {**super().describe(), "outcome_on_limit": True}  # RUN-022, SBX-003

    # ---------------- episode state ----------------
    def _reset_state(self) -> None:
        self.finished = False
        self.end_reason: Optional[str] = None
        self.last: Optional[Dict[str, Any]] = None
        self.actions_taken = 0
        self.sandbox_time = 0.0
        self.result: Optional[Dict[str, Any]] = None
        self.label = uuid.uuid4().hex[:16]

    def reset(self, seed: int) -> None:
        self.close()
        self.seed = seed
        self._reset_state()

    def agents(self) -> List[str]:
        return ["agent"]

    def done(self) -> bool:
        return self.finished

    def to_act(self) -> List[str]:
        return [] if self.finished else ["agent"]

    def observe(self, agent: str) -> Dict[str, Any]:
        self._ensure_started()
        return {
            "task": self.task,
            "cwd": WORK,
            "last": self.last,
            "actions_taken": self.actions_taken,
            "sandbox": {"image": self.image, "digest": self.digest, "network": "none"},
        }

    def actions(self, agent: str) -> Dict[str, Any]:
        return ACTIONS_SCHEMA

    # ---------------- container plumbing ----------------
    @property
    def runtime(self) -> Runtime:
        if self._runtime is None:
            try:
                self._runtime = find_runtime(self.runtime_choice)
            except ContainerError as exc:
                raise SandboxError(str(exc)) from exc
        return self._runtime

    def _rt(self, args: List[str], **kw: Any) -> Any:
        try:
            return self.runtime(args, **kw)
        except ContainerError as exc:
            raise SandboxError(str(exc)) from exc

    def _isolation(self) -> List[str]:
        """The lock-down flags for every container (SBX-006 to SBX-009)."""
        r = self.resources
        mem = f"{int(r['memory_mb'])}m"
        return [
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            f"{WORK}:rw,size={int(r['disk_mb'])}m,uid=1000,gid=1000,mode=0755",
            "--tmpfs",
            f"/tmp:rw,size={int(r['tmp_mb'])}m,mode=1777",
            "--cap-drop",
            "ALL",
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
            "--env",
            f"AGENTPLAYKIT_SEED={self.seed}",
        ]

    def _start_container(self, extra_tmpfs: Optional[List[str]] = None) -> str:
        args = ["run", "--detach", *self._isolation(), *(extra_tmpfs or [])]
        args += [
            "--entrypoint",
            "sh",
            self.image,
            "-c",
            "trap 'exit 0' TERM; while :; do sleep 3600 & wait; done",
        ]
        r = self._rt(args, timeout=120)
        if r.returncode != 0:
            raise SandboxError(f"could not start the sandbox: {self._err(r)}")
        cid: str = r.stdout.decode().strip()
        return cid

    @staticmethod
    def _err(r: Any) -> str:
        text = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        return text.splitlines()[-1] if text else f"exit code {r.returncode}"

    def _ensure_image(self) -> None:
        fmt = "{{if .RepoDigests}}{{index .RepoDigests 0}}{{else}}{{.Id}}{{end}}"
        r = self._rt(["image", "inspect", "--format", fmt, self.image], timeout=60)
        if r.returncode != 0:
            if self.pull == "never":
                raise SandboxError(
                    f'image "{self.image}" is not on this machine and pull is "never" -> '
                    f"run `{self.runtime.name} pull {self.image}`"
                )
            pulled = self._rt(["pull", self.image], timeout=900)
            if pulled.returncode != 0:
                raise SandboxError(
                    f'could not pull image "{self.image}": {self._err(pulled)} -> check the name, '
                    "or pull it yourself while online"
                )
            r = self._rt(["image", "inspect", "--format", fmt, self.image], timeout=60)
        self.digest = r.stdout.decode().strip() or None

    def _exec(
        self,
        container: str,
        argv: List[str],
        *,
        user: str = AGENT_USER,
        input: Optional[bytes] = None,  # noqa: A002
        timeout: float = 60,
    ) -> Any:
        flags = ["exec", "--user", user, "--workdir", WORK]
        if input is not None:
            flags.append("--interactive")
        return self._rt([*flags, container, *argv], input=input, timeout=timeout)

    def _ensure_started(self) -> None:
        if self.container is not None or self.result is not None:
            return
        ok, why = self.runtime.running()
        if not ok:
            raise SandboxError(
                f"{self.runtime.name} is not running ({why}) -> start Docker Desktop or the "
                f"{self.runtime.name} service"
            )
        self._ensure_image()
        self.container = self._start_container()
        files = self._folder("files")
        if files is not None:
            r = self._exec(
                self.container, ["tar", "-C", WORK, "-xf", "-"], input=_tar_folder(files)
            )
            if r.returncode != 0:
                raise SandboxError(f"could not copy the task files: {self._err(r)}")
        for i, command in enumerate(self.setup, start=1):
            s = self.timeouts["setup_s"]
            r = self._exec(
                self.container,
                ["timeout", "-s", "KILL", str(int(s)), "sh", "-c", command],
                timeout=s + 30,
            )
            if r.returncode != 0:
                out, _ = cut_text((r.stdout + r.stderr).decode("utf-8", "replace"), 2000)
                raise SandboxError(
                    f"setup command {i} failed (exit {r.returncode}): {command}\n{out} -> fix the "
                    "setup commands; remember the sandbox has no network"
                )

    # ---------------- the agent's tools ----------------
    def _resolve(self, path: Any) -> str:
        """The absolute path for an agent path, or ValueError if it leaves /work (SBX-005)."""
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise ValueError("path must be a non-empty string")
        full = posixpath.normpath(posixpath.join(WORK, path))
        if not full.startswith(WORK + "/"):
            raise ValueError(f"path {path!r} is outside {WORK}; use a path inside {WORK}")
        assert self.container is not None
        r = self._exec(self.container, ["realpath", "-m", "--", full], timeout=30)
        real = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode != 0 or not real.startswith(WORK + "/"):
            raise ValueError(f"path {path!r} leads outside {WORK} (through a link); not allowed")
        return full

    def check(self, agent: str, action: Any) -> Optional[str]:
        if not isinstance(action, dict) or action.get("tool") not in TOOLS:
            return (
                "unknown action; use one of the tools: "
                '{"tool": "run", "command": ...}, {"tool": "write_file", "path": ..., '
                '"content": ...}, {"tool": "read_file", "path": ...}, {"tool": "done"}'
            )
        tool = action["tool"]
        if tool == "run":
            command = action.get("command")
            if not isinstance(command, str) or not command.strip():
                return 'run needs "command": a non-empty shell command'
            if len(command) > MAX_COMMAND_CHARS:
                return f"command is longer than {MAX_COMMAND_CHARS} characters"
        if tool == "write_file":
            content = action.get("content")
            if not isinstance(content, str):
                return 'write_file needs "content": the text to write'
            if len(content) > MAX_FILE_CHARS:
                return f"content is longer than {MAX_FILE_CHARS} characters"
        if tool in ("write_file", "read_file"):
            self._ensure_started()
            try:
                self._resolve(action.get("path"))
            except ValueError as exc:
                return str(exc)
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        self._ensure_started()
        assert self.container is not None
        tool = action["tool"]
        started = time.monotonic()
        info: Dict[str, Any] = {"tool": tool}
        if tool == "done":
            self.finished, self.end_reason = True, "done"
        elif tool == "run":
            info.update(self._run(action["command"]))
        elif tool == "write_file":
            path = self._resolve(action["path"])
            r = self._exec(
                self.container,
                ["sh", "-c", 'mkdir -p -- "$(dirname -- "$1")" && cat > "$1"', "sh", path],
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
        elif tool == "read_file":
            path = self._resolve(action["path"])
            s = self._stream(["cat", "--", path], self.timeouts["command_s"])
            info.update({"path": path, "exit_code": s.returncode, "output": s.output, "cut": s.cut})
        self.actions_taken += 1
        self.sandbox_time += time.monotonic() - started
        self.last = {k: v for k, v in info.items()}
        if not self.finished and self.sandbox_time >= float(self.timeouts["run_s"]):
            self.finished, self.end_reason = True, "sandbox_time_limit"
            info["note"] = f"sandbox time limit of {self.timeouts['run_s']} s reached"
        return {"info": info}

    def _stream(self, argv: List[str], seconds: float) -> Any:
        assert self.container is not None
        args = ["exec", "--user", AGENT_USER, "--workdir", WORK, self.container]
        args += ["timeout", "-s", "KILL", str(max(1, int(seconds))), *argv]
        try:
            return self.runtime.stream(args, limit=self.max_output, timeout=seconds + 30)
        except ContainerError as exc:
            raise SandboxError(str(exc)) from exc

    def _run(self, command: str) -> Dict[str, Any]:
        seconds = float(self.timeouts["command_s"])
        began = time.monotonic()
        s = self._stream(["sh", "-c", command], seconds)
        timed_out = s.timed_out or (s.returncode == 137 and time.monotonic() - began >= seconds)
        return {
            "command": command,
            "exit_code": s.returncode,
            "timed_out": timed_out,
            "output": s.output,
            "cut": s.cut,
        }

    # ---------------- the end: checks (SBX-011, SBX-012) ----------------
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

    def _stop_agent(self) -> bytes:
        """Stop every agent process, check none is left, then copy out /work."""
        assert self.container is not None
        count = (
            "n=0; for s in /proc/[0-9]*/status; do "
            "grep -q '^Uid:[[:space:]]*1000[[:space:]]' \"$s\" 2>/dev/null && n=$((n+1)); "
            "done; echo $n"
        )
        for _ in range(20):
            self._exec(self.container, ["sh", "-c", "kill -9 -1 2>/dev/null; true"], timeout=30)
            left = self._exec(self.container, ["sh", "-c", count], user=KEEPER_USER, timeout=30)
            if left.returncode == 0 and left.stdout.decode().strip() == "0":
                break
        else:
            raise SandboxError("could not stop the agent's processes before checking")
        r = self._exec(self.container, ["tar", "-C", WORK, "-cf", "-", "."], timeout=300)
        if r.returncode != 0:
            raise SandboxError(f"could not copy out {WORK}: {self._err(r)}")
        archive: bytes = r.stdout
        return archive

    def _judge(self) -> Dict[str, Any]:
        self._ensure_started()
        archive = self._stop_agent()
        self._remove("container")
        extra = ["--tmpfs", "/check:rw,size=64m,uid=1000,gid=1000,mode=0755"]
        self.check_container = self._start_container(extra)
        r = self._exec(
            self.check_container, ["tar", "-C", WORK, "-xf", "-"], input=archive, timeout=300
        )
        if r.returncode != 0:
            raise SandboxError(f"could not prepare the checks: {self._err(r)}")
        check_files = self._folder("check_files")
        if check_files is not None:
            r = self._exec(
                self.check_container,
                ["tar", "-C", "/check", "-xf", "-"],
                input=_tar_folder(check_files),
                timeout=120,
            )
            if r.returncode != 0:
                raise SandboxError(f"could not copy the check files: {self._err(r)}")
        results = []
        seconds = float(self.timeouts["check_s"])
        for check in self.checks:
            args = ["exec", "--user", AGENT_USER, "--workdir", WORK, self.check_container]
            args += ["timeout", "-s", "KILL", str(max(1, int(seconds))), "sh", "-c", check["run"]]
            try:
                s = self.runtime.stream(
                    args, limit=min(self.max_output, 2000), timeout=seconds + 30
                )
            except ContainerError as exc:
                raise SandboxError(str(exc)) from exc
            timed_out = s.timed_out or s.returncode == 137
            results.append(
                {
                    "name": check["name"],
                    "passed": s.returncode == 0 and not timed_out,
                    "exit_code": s.returncode,
                    "timed_out": timed_out,
                    "output": s.output,
                }
            )
        self._remove("check_container")
        passed = sum(1 for x in results if x["passed"])
        return {
            "winners": ["agent"] if passed == len(results) else [],
            "scores": {"agent": round(passed / len(results), 6)},
            "checks": results,
            "sandbox": {
                "image": self.image,
                "digest": self.digest,
                "ended_by": self.end_reason,
                "actions": self.actions_taken,
            },
        }

    # ---------------- cleanup (SBX-010) ----------------
    def _remove(self, attr: str) -> None:
        cid = getattr(self, attr)
        if cid is not None:
            setattr(self, attr, None)
            with contextlib.suppress(ContainerError):
                self.runtime(["rm", "--force", cid], timeout=60)

    def close(self) -> None:
        if self._runtime is None and self.container is None and self.check_container is None:
            return
        self._remove("container")
        self._remove("check_container")


__all__ = ["ACTIONS_SCHEMA", "Sandbox", "SandboxError"]
