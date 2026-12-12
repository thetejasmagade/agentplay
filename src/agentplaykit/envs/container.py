# SPDX-License-Identifier: MIT
"""A thin driver for the Docker or Podman command-line program (SPEC-014 SBX-016, ADR-0009).

Every call is an argument list run without a shell on the host. No container SDK is needed.
"""

from __future__ import annotations

import contextlib
import json
import queue
import shutil
import subprocess
import threading
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

LABEL = "agentplaykit=sandbox"
WORLD_LABEL = "agentplaykit=world"  # world-server containers (SPEC-034)


class ContainerError(RuntimeError):
    """A container-runtime problem, with the fix to show the user."""

    def __init__(self, what: str, fix: str) -> None:
        super().__init__(f"{what} -> {fix}")
        self.what, self.fix = what, fix


class Result(NamedTuple):
    returncode: int
    stdout: bytes
    stderr: bytes


class Streamed(NamedTuple):
    returncode: int
    output: str
    total_chars: int
    cut: bool
    timed_out: bool


def cut_text(text: str, limit: int) -> Tuple[str, bool]:
    """Keep the start and the end of long output, with a marker in between (SBX-004)."""
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    dropped = len(text) - head - tail
    return f"{text[:head]}\n[... {dropped} characters cut ...]\n{text[-tail:]}", True


class Runtime:
    """Runs `<program> <args...>` for one container runtime."""

    def __init__(self, program: str) -> None:
        self.program = program

    @property
    def name(self) -> str:
        return self.program.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]

    def __call__(
        self,
        args: Sequence[str],
        *,
        input: Optional[bytes] = None,  # noqa: A002 - mirrors subprocess
        timeout: Optional[float] = 120,
    ) -> Result:
        try:
            done = subprocess.run(
                [self.program, *args],
                input=input,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ContainerError(
                f"{self.name} {args[0]} did not answer within {timeout:.0f} s",
                f"check that {self.name} is running and not overloaded",
            ) from exc
        except OSError as exc:
            raise ContainerError(f"cannot run {self.program}: {exc}", install_fix()) from exc
        return Result(done.returncode, done.stdout, done.stderr)

    def stream(self, args: Sequence[str], *, limit: int, timeout: float) -> Streamed:
        """Run and collect combined output, keeping at most about `limit` characters in memory.

        A reader thread drains the output, so a silent command cannot block the timeout.
        """
        try:
            proc = subprocess.Popen(
                [self.program, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            raise ContainerError(f"cannot run {self.program}: {exc}", install_fix()) from exc
        keep = max(1, limit) * 4  # bytes; the text is cut to `limit` characters afterwards
        head = bytearray()
        tail = bytearray()
        total = [0]

        def drain() -> None:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    return
                total[0] += len(chunk)
                if len(head) < keep:
                    take = keep - len(head)
                    head.extend(chunk[:take])
                    chunk = chunk[take:]
                if chunk:
                    tail.extend(chunk)
                    if len(tail) > keep:
                        del tail[: len(tail) - keep]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        reader.join(timeout=5)
        lost = len(head) + len(tail) < total[0]
        if lost:
            text = head.decode("utf-8", "replace") + "\n[...]\n" + tail.decode("utf-8", "replace")
        else:
            text = (bytes(head) + bytes(tail)).decode("utf-8", "replace")
        out, cut = cut_text(text, limit)
        return Streamed(proc.returncode, out, total[0], cut or lost, timed_out)

    def running(self) -> Tuple[bool, str]:
        """(True, version) when the runtime answers and runs Linux containers, else (False, why)."""
        fmt = (
            "{{.Version.Version}} {{.Host.OS}}"
            if self.name.startswith("podman")
            else "{{.ServerVersion}} {{.OSType}}"
        )
        try:
            r = self(["info", "--format", fmt], timeout=20)
        except ContainerError as exc:
            return False, exc.what
        if r.returncode != 0:
            message = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
            return False, message[0] if message else f"{self.name} info failed"
        parts = r.stdout.decode("utf-8", "replace").split()
        version = parts[0] if parts else "unknown version"
        if len(parts) > 1 and parts[1].lower() != "linux":
            return False, f"it runs {parts[1]} containers; sandbox worlds need Linux containers"
        return True, version

    def leftovers(self) -> List[str]:
        """Sandbox containers, and world-server containers (SPEC-034 HTW-012)."""
        ids: List[str] = []
        for label in (LABEL, WORLD_LABEL):
            r = self(["ps", "-aq", "--filter", f"label={label}"], timeout=30)
            if r.returncode == 0:
                ids += [i for i in r.stdout.decode().split() if i not in ids]
        return ids

    def prune(self) -> List[str]:
        """Remove every container AgentPlay labelled, and nothing else (SBX-018)."""
        ids = self.leftovers()
        for cid in ids:
            self(["rm", "-f", cid], timeout=60)
        r = self(["network", "ls", "-q", "--filter", f"label={WORLD_LABEL}"], timeout=30)
        for nid in r.stdout.decode().split() if r.returncode == 0 else []:
            self(["network", "rm", nid], timeout=60)
        return ids


class LineSession:
    """A long-running command spoken to in JSON lines: one request in, one reply out.

    Only lines that start with `prefix` are replies; anything else the program prints is
    ignored. Used for the browser world's driver (SPEC-031), which runs inside a container
    through `<runtime> exec --interactive`.
    """

    def __init__(self, argv: List[str], prefix: str) -> None:
        self.prefix = prefix.encode("utf-8")
        try:
            self.proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
        except OSError as exc:
            raise ContainerError(f"cannot run {argv[0]}: {exc}", install_fix()) from exc
        self.lines: queue.Queue[Optional[bytes]] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            if line.startswith(self.prefix):
                self.lines.put(line[len(self.prefix) :])
        self.lines.put(None)

    def receive(self, timeout: float) -> Dict[str, Any]:
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise ContainerError(
                f"the program did not answer within {timeout:.0f} s", "see the run log"
            ) from None
        if line is None:
            raise ContainerError("the program stopped (it may have run out of memory)", "")
        reply: Dict[str, Any] = json.loads(line.decode("utf-8", "replace"))
        return reply

    def call(self, request: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            raise ContainerError(
                "the program stopped (it may have run out of memory)", ""
            ) from None
        return self.receive(timeout)

    def stop(self) -> None:
        with contextlib.suppress(Exception):  # stopping must not fail
            self.call({"op": "quit"}, timeout=10)
        with contextlib.suppress(Exception):
            self.proc.kill()
            self.proc.wait(timeout=10)


def install_fix() -> str:
    return (
        "install Docker (https://docs.docker.com/get-docker/) or Podman and start it; "
        "only sandbox worlds need it"
    )


def find_runtime(choice: str = "auto") -> Runtime:
    """The runtime to use: `docker`, `podman`, or with `auto` the first one installed."""
    names = ["docker", "podman"] if choice == "auto" else [choice]
    if choice not in ("auto", "docker", "podman"):
        raise ContainerError(f'unknown runtime "{choice}"', 'use "docker", "podman" or "auto"')
    for name in names:
        path = shutil.which(name)
        if path:
            return Runtime(path)
    raise ContainerError(
        "no container runtime found (looked for " + " and ".join(names) + ")", install_fix()
    )


__all__ = [
    "LABEL",
    "ContainerError",
    "LineSession",
    "Result",
    "Runtime",
    "Streamed",
    "cut_text",
    "find_runtime",
]
