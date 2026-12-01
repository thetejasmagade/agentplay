# SPDX-License-Identifier: MIT
"""Live mode (SPEC-012 VWR-019..026): a temporary local server that streams a growing run log
to the run page with server-sent events.

It listens only on 127.0.0.1, needs a random token in every path, rejects foreign `Host`
headers, answers only GET for the page and its stream, and stops once the run has ended.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator, List, Optional, Sequence, Tuple, Union

from agentplaykit.viewer import build_live_page

PathLike = Union[str, Path]
KEEPALIVE_S = 15.0


class _Disconnected(Exception):  # noqa: N818 (internal signal, not an error)
    pass


def follow_lines(path: Path, stop: threading.Event, poll: float) -> Iterator[Optional[str]]:
    """Yield complete lines of a file that may not exist yet and is still being written.

    Yields None while nothing new has arrived, so the caller can send keepalives.
    """
    while not path.exists():
        if stop.is_set():
            return
        time.sleep(poll)
        yield None
    # Read in binary from an explicit position, seeking before every read: a buffered reader
    # that has reached the end of a file can keep reporting the end on some platforms even
    # after more is written (seen on macOS), which froze a live page mid-run.
    buffer = b""
    position = 0
    with path.open("rb") as f:
        while not stop.is_set():
            f.seek(position)
            chunk = f.read(65536)
            if not chunk:
                time.sleep(poll)
                yield None
                continue
            position += len(chunk)
            buffer += chunk
            *lines, buffer = buffer.split(b"\n")  # keep a partial last line for later
            for raw in lines:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    yield line


def _is_finished(log: Path) -> bool:
    """True when the log's last complete line is a run_end event."""
    try:
        lines = log.read_text(encoding="utf-8").split("\n")
    except OSError:
        return False
    for line in reversed(lines):
        if line.strip():
            try:
                event = json.loads(line)
            except ValueError:
                return False
            return isinstance(event, dict) and event.get("type") == "run_end"
    return False


class LiveServer:
    """Serve the live run page for `logs`, in order, then the optional `summary`."""

    def __init__(
        self,
        logs: Sequence[PathLike],
        *,
        summary: Optional[PathLike] = None,
        grace: float = 30.0,
        poll: float = 0.05,
    ) -> None:
        self.logs: List[Path] = [Path(p) for p in logs]
        self.summary = Path(summary) if summary else None
        self.grace = grace
        self.poll = poll
        self.token = secrets.token_urlsafe(24)  # 192 bits (VWR-024)
        self._done = threading.Event()
        self._stopping = threading.Event()
        self._server: Optional[ThreadingHTTPServer] = None
        self._threads: List[threading.Thread] = []
        self._lock = threading.Lock()
        self._streams = 0  # pages connected right now
        self.url = ""

    # ---- lifecycle ----
    @property
    def address(self) -> Tuple[str, int]:
        assert self._server is not None, "start() the server first"
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    def start(self) -> str:
        """Start serving in the background; returns the page URL."""
        handler = self._handler()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.address[1]}/{self.token}/"
        for target in (self._server.serve_forever, self._watch_grace):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)
        return self.url

    def only(self, count: int) -> None:
        """Follow only the first `count` logs: the rest will never be written (RPT-005)."""
        self.logs = self.logs[: max(0, count)]

    def wait_until_done(self, timeout: Optional[float] = None) -> bool:
        """Block until the run has been delivered (or the grace period passed) (VWR-025)."""
        return self._done.wait(timeout)

    def stop(self) -> None:
        self._stopping.set()
        self._done.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def __enter__(self) -> LiveServer:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ---- the end of a run ----
    def _all_finished(self) -> bool:
        return all(_is_finished(p) for p in self.logs) and (
            self.summary is None or self.summary.exists()
        )

    def _watch_grace(self) -> None:
        """After the run ended, stop once no page has been connected for `grace` seconds
        (VWR-025). A connected page gets the whole run, however slowly it reads; its stream
        sets `_done` when it has sent `end`. A page that stalls cannot keep the server running:
        after 10 x `grace` it stops anyway."""
        finished_at: Optional[float] = None
        idle_since: Optional[float] = None
        while not self._done.is_set() and not self._stopping.is_set():
            now = time.monotonic()
            if finished_at is None and self._all_finished():
                finished_at = now
            if finished_at is not None:
                if self._streams > 0:
                    idle_since = None
                    late = now - finished_at >= self.grace * 10
                else:
                    idle_since = now if idle_since is None else idle_since
                    late = now - idle_since >= self.grace
                if late:
                    self._done.set()
                    return
            time.sleep(min(self.poll * 4, 0.25))

    # ---- HTTP ----
    def _handler(self) -> type:
        live = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "agentplaykit-live"
            sys_version = ""

            def log_message(self, *args: Any) -> None:  # keep the terminal quiet
                pass

            def _send(
                self, status: int, body: bytes = b"", ctype: str = "text/plain; charset=utf-8"
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self._common_headers()
                self.end_headers()
                if self.command != "HEAD" and body:
                    self.wfile.write(body)

            def _common_headers(self) -> None:
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")

            def _host_ok(self) -> bool:
                port = live.address[1]
                return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

            def do_GET(self) -> None:  # noqa: N802
                if not self._host_ok():  # DNS rebinding and other sites (VWR-024)
                    self._send(403, b"forbidden")
                    return
                base = f"/{live.token}/"
                if self.path == base:
                    self._send(200, build_live_page().encode("utf-8"), "text/html; charset=utf-8")
                elif self.path == base + "events":
                    self._stream()
                else:
                    self._send(404, b"not found")

            def _refuse(self) -> None:
                self._send(405, b"method not allowed")

            do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse  # noqa: N815

            def _emit(self, text: str) -> None:
                try:
                    self.wfile.write(text.encode("utf-8"))
                    self.wfile.flush()
                except OSError as exc:
                    raise _Disconnected from exc

            def _stream(self) -> None:
                with live._lock:
                    live._streams += 1  # a page is connected (VWR-025)
                try:
                    self._send_stream()
                finally:
                    with live._lock:
                        live._streams -= 1

            def _send_stream(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self._common_headers()
                self.end_headers()
                try:
                    self._emit(": agentplaykit live\n\n")
                    index = 0
                    while index < len(live.logs):
                        log = live.logs[index]
                        info = {"index": index, "count": len(live.logs), "log": log.name}
                        self._emit(f"event: run\ndata: {json.dumps(info)}\n\n")
                        last = time.monotonic()
                        for line in follow_lines(log, live._stopping, live.poll):
                            if line is None:  # idle: a comment line also detects a closed page
                                if index >= len(live.logs):  # this run was skipped
                                    break
                                if time.monotonic() - last > KEEPALIVE_S:
                                    self._emit(": keepalive\n\n")
                                    last = time.monotonic()
                                continue
                            try:
                                event = json.loads(line)
                            except ValueError:
                                continue
                            self._emit(f"data: {json.dumps(event, ensure_ascii=False)}\n\n")
                            last = time.monotonic()
                            if isinstance(event, dict) and event.get("type") == "run_end":
                                break
                        index += 1
                    if live.summary is not None:
                        while not live.summary.exists() and not live._stopping.is_set():
                            time.sleep(live.poll)
                        if live.summary.exists():
                            summary = json.loads(live.summary.read_text(encoding="utf-8"))
                            payload = json.dumps(summary, ensure_ascii=False)
                            self._emit(f"event: summary\ndata: {payload}\n\n")
                    self._emit("event: end\ndata: {}\n\n")
                    live._done.set()  # the page has the whole run (VWR-025)
                except _Disconnected:
                    return

        return Handler
