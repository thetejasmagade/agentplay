# SPDX-License-Identifier: MIT
"""Serve any Python world over the HTTP world protocol (SPEC-034 HTW-001, HTW-019).

`agentplaykit world serve MODULE:Class` uses this, and so do the tests: playing a world through
its own server must give the same run as playing it directly (HTW-008).

Standard library only. One server holds many sessions; each session is one episode of a fresh
world built from the session's config.
"""

from __future__ import annotations

import json
import socketserver
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from agentplaykit.core import Environment

PROTOCOL = 1

Factory = Callable[[Dict[str, Any]], Environment]


class _Session:
    def __init__(self, world: Environment) -> None:
        self.world = world
        self.turn = 0
        self.lock = threading.Lock()
        self.forfeit: Optional[Dict[str, Any]] = None

    def state(self) -> Dict[str, Any]:
        w = self.world
        if self.forfeit is not None:
            return {"turn": self.turn, "done": True, "to_act": [], "outcome": self.forfeit}
        done = bool(w.done())
        return {
            "turn": self.turn,
            "done": done,
            "to_act": [] if done else list(w.to_act()),
            "outcome": w.outcome() if done else None,
        }


class WorldServer:
    """The sessions of one served world, and the answers to each request."""

    def __init__(
        self,
        factory: Factory,
        *,
        name: str,
        version: str,
        base_config: Optional[Dict[str, Any]] = None,
        max_sessions: Optional[int] = None,
    ) -> None:
        self.factory = factory
        self.name, self.version = name, version
        self.base_config = dict(base_config or {})
        self.max_sessions = max_sessions
        self.sessions: Dict[str, _Session] = {}
        self.lock = threading.Lock()

    def handshake(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"protocol": PROTOCOL, "name": self.name, "version": self.version}
        if self.max_sessions:
            out["max_sessions"] = self.max_sessions
        return out

    def handle(self, method: str, path: str, body: Any) -> Tuple[int, Dict[str, Any]]:
        url = urlparse(path)
        parts = [p for p in url.path.split("/") if p]
        if method == "GET" and parts == ["agentplay"]:
            return 200, self.handshake()
        if method == "POST" and parts == ["sessions"]:
            return self.create(body if isinstance(body, dict) else {})
        if len(parts) >= 2 and parts[0] == "sessions":
            session = self.sessions.get(parts[1])
            if session is None:
                return 404, {"error": f"no session {parts[1]}"}
            rest = parts[2:]
            if method == "DELETE" and not rest:
                with self.lock:
                    self.sessions.pop(parts[1], None)
                return 200, {}
            if method == "GET" and rest == ["observe"]:
                agent = (parse_qs(url.query).get("agent") or [""])[0]
                with session.lock:
                    if agent not in session.world.agents():
                        return 400, {"error": f"no agent {agent!r}"}
                    return 200, {
                        "turn": session.turn,
                        "observation": session.world.observe(agent),
                        "actions": session.world.actions(agent),
                    }
            if method == "POST" and rest == ["step"]:
                return self.step(session, body if isinstance(body, dict) else {})
            if method == "POST" and rest == ["forfeit"]:
                agent = str((body or {}).get("agent", ""))
                with session.lock:
                    session.forfeit = session.world.forfeit(agent)
                    session.turn += 1
                    return 200, {"outcome": session.forfeit}
        return 404, {"error": f"unknown request {method} {url.path}"}

    def create(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        with self.lock:
            if self.max_sessions and len(self.sessions) >= self.max_sessions:
                return 503, {"error": f"at most {self.max_sessions} sessions at once"}
        config = {**self.base_config, **dict(body.get("config") or {})}
        try:
            world = self.factory(config)
            seats = body.get("agents")
            if seats and getattr(type(world), "seats_from_scenario", False):
                world = self.factory({"players": list(seats), **config})
            world.reset(int(body.get("seed", 0)))
        except Exception as exc:  # a bad config: the client reports it
            return 400, {"error": f"cannot start the world: {exc}"}
        session = _Session(world)
        sid = uuid.uuid4().hex[:12]
        with self.lock:
            self.sessions[sid] = session
        return 200, {
            "session": sid,
            "describe": world.describe(),
            "agents": list(world.agents()),
            "state": session.state(),
        }

    def step(self, session: _Session, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        with session.lock:
            if body.get("turn") != session.turn:  # HTW-004: a stale or repeated step
                result = {
                    "ok": False,
                    "error": f"stale step: turn is {session.turn}, not {body.get('turn')}",
                    "done": session.state()["done"],
                    "rewards": {},
                    "info": {},
                }
                return 200, {"result": result, "state": session.state()}
            result = session.world.step(str(body.get("agent", "")), body.get("action"))
            if result.get("ok"):
                session.turn += 1
            return 200, {"result": result, "state": session.state()}


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        """Skip http.server's reverse DNS lookup of the host, which can stall for a long time."""
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host.decode() if isinstance(host, bytes) else str(host)
        self.server_port = int(port)


def make_server(
    world: WorldServer, host: str = "127.0.0.1", port: int = 0, quiet: bool = True
) -> ThreadingHTTPServer:
    """An HTTP server for `world`; call serve_forever() on it, or start it in a thread."""

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, method: str) -> None:
            body: Any = None
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except ValueError:
                    self._send(400, {"error": "the body is not JSON"})
                    return
            try:
                status, answer = world.handle(method, self.path, body)
            except Exception as exc:  # a bug in the served world
                status, answer = 500, {"error": f"{type(exc).__name__}: {exc}"}
            self._send(status, answer)

        def _send(self, status: int, answer: Dict[str, Any]) -> None:
            data = json.dumps(answer).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._answer("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._answer("POST")

        def do_DELETE(self) -> None:  # noqa: N802
            self._answer("DELETE")

        def log_message(self, *args: Any) -> None:
            if not quiet:
                super().log_message(*args)

    server = _Server((host, port), Handler)
    return server


def serve_class(
    cls: Any,
    *,
    config: Optional[Dict[str, Any]] = None,
    host: str = "127.0.0.1",
    port: int = 0,
    max_sessions: Optional[int] = None,
    quiet: bool = True,
) -> ThreadingHTTPServer:
    """A server for a world class; the session config is merged over `config`."""
    probe = cls(dict(config or {}))
    world = WorldServer(
        lambda c: cls(c),
        name=str(getattr(probe, "name", cls.__name__)),
        version=str(getattr(probe, "version", "0")),
        base_config=config,
        max_sessions=max_sessions,
    )
    return make_server(world, host, port, quiet)


def start_in_thread(server: ThreadingHTTPServer) -> str:
    """Serve in a background thread; returns the server's URL."""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    name = host.decode() if isinstance(host, bytes) else str(host)
    return f"http://{name}:{port}"


__all__ = ["PROTOCOL", "WorldServer", "make_server", "serve_class", "start_in_thread"]
