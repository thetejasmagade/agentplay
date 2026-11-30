# SPDX-License-Identifier: MIT
"""Any local program as an agent, speaking JSON lines (ADP-004, ADP-015).

The program is started once per episode and kept running. Each turn AgentPlay writes one
Request as a line of JSON to its stdin and reads one Reply line from its stdout. The
environment variables AGENTPLAYKIT_SEED and AGENTPLAYKIT_AGENT_ID are set. Config:

    command (required)   a list such as ["python", "my_agent.py"] (no shell is used);
                         "python" means the interpreter running AgentPlay
    timeout_s            seconds to wait for each reply (default 60)
    cwd                  working directory for the program
    pass_env             environment variables to pass through (default: none beyond the
                         minimal set; API keys are never passed unless listed here)
"""

from __future__ import annotations

import json
import queue
import shlex
import subprocess
import sys
import threading
from collections import deque
from typing import IO, Any, Deque, Dict, List, Optional

from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.proc import check_pass_env, minimal_env
from agentplaykit.core import Agent, AgentError, ProviderError


class CommandAgent(Agent):
    kind = "command"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        command = self.config.get("command")
        if isinstance(command, str):
            command = shlex.split(command)
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(x, str) for x in command)
        ):
            raise ConfigError(
                'the command adapter needs "command" in its config',
                'add "command: [python, my_agent.py]" under the agent\'s config',
            )
        if command[0] == "python":  # the interpreter running AgentPlay; "python" may not exist
            command = [sys.executable, *command[1:]]
        self.command: List[str] = command
        self.timeout = float(self.config.get("timeout_s", 60))
        self.cwd = self.config.get("cwd")
        self.pass_env = check_pass_env(self.config.get("pass_env"))
        self.process: Optional[subprocess.Popen] = None  # type: ignore[type-arg]
        self.seed = 0
        self.agent_id = ""

    def reset(self, seed: int, agent_id: str) -> None:
        self.close()
        self.seed, self.agent_id = seed, agent_id

    def _start(self) -> None:
        env = minimal_env(  # SEC-010: no API keys unless listed in pass_env
            self.pass_env, AGENTPLAYKIT_SEED=str(self.seed), AGENTPLAYKIT_AGENT_ID=self.agent_id
        )
        try:
            proc = subprocess.Popen(  # noqa: S603 (no shell; the user chose the program)
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=env,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            raise ProviderError(
                f"cannot start agent program {self.command[0]!r}: {exc}", retryable=False
            ) from exc
        self.lines: queue.Queue[Optional[str]] = queue.Queue()
        self.stderr_tail: Deque[str] = deque(maxlen=20)
        self._out = threading.Thread(target=self._pump, args=(proc.stdout,), daemon=True)
        self._err = threading.Thread(target=self._drain, args=(proc.stderr,), daemon=True)
        self._out.start()
        self._err.start()
        self.process = proc

    def _pump(self, stream: IO[str]) -> None:
        for line in stream:
            if line.strip():
                self.lines.put(line)
        self.lines.put(None)

    def _drain(self, stream: IO[str]) -> None:
        for line in stream:
            self.stderr_tail.append(line.rstrip())

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self.process is None or self.process.poll() is not None:
            self._start()
        proc = self.process
        assert proc is not None and proc.stdin is not None
        try:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
        except OSError:
            pass  # the process died; reading below reports it
        try:
            line = self.lines.get(timeout=self.timeout)
        except queue.Empty:
            self.close()
            raise AgentError(f"no reply within {self.timeout:g} s from {self.command[0]}") from None
        if line is None:
            code = proc.wait(timeout=5)
            self._err.join(timeout=2)
            self.process = None
            tail = " | ".join(self.stderr_tail)
            raise AgentError(
                f"agent program exited with code {code}" + (f"; stderr: {tail}" if tail else "")
            )
        try:
            reply = json.loads(line)
        except ValueError as exc:
            raise AgentError(
                f"agent program printed a line that is not JSON: {line.strip()[:200]!r}"
            ) from exc
        if not isinstance(reply, dict):
            raise AgentError("agent program must print one JSON object per line")
        return reply

    def close(self) -> None:
        proc, self.process = self.process, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=1)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)
