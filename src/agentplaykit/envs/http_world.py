# SPDX-License-Identifier: MIT
"""The `http` world: a world that runs as its own server, in any language (SPEC-034).

AgentPlay is the client. To the runner this behaves like any other world (HTW-008); every call
becomes a JSON request to the world server (HTW-001), and each answer is checked against the
packaged protocol schema (HTW-003).

Config (HTW-007, HTW-011, HTW-012, HTW-015):

    url | start | image      where the server is, or how to start it (exactly one)
    port                     with image: the port inside the container
    config                   passed to the server unchanged when a session starts
    files                    paths (from the scenario's folder) recorded by SHA-256
    timeout_s                per request (default 30)
    max_response_kb          largest answer accepted (default 1024)
    ready_s                  how long to wait for a started server (default 30)
    allow_remote             allow a url that is not on this machine (default false)
    allow_insecure_http      allow plain http to another machine (default false)
    token_env                variable holding a token, sent as Authorization: Bearer
"""

from __future__ import annotations

import atexit
import contextlib
import difflib
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

from agentplaykit.core import Environment

PROTOCOL = 1
LABEL = "agentplaykit=world"
KEY_LABEL = "agentplaykit.world.key"
RELAY_IMAGE = "alpine/socat:1.8.1.1"
RELAY_PORT = 8080
SHARED_ENV = "AGENTPLAYKIT_WORLD_SERVERS"  # key -> url, inherited by experiment workers
PORT_ENV = "AGENTPLAY_PORT"
LOG_LIMIT = 1_000_000
FIELDS = (
    "url",
    "start",
    "image",
    "port",
    "config",
    "files",
    "timeout_s",
    "max_response_kb",
    "ready_s",
    "allow_remote",
    "allow_insecure_http",
    "token_env",
)
SEATS = "_agents"  # the scenario's agent IDs, filled in by the loader (seats_from_scenario)
_LOOPBACK = ("127.0.0.1", "::1", "localhost")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

Problem = Tuple[str, str, str]


class WorldServerError(Exception):
    """A world server could not be started, reached or understood (SPEC-023 codes)."""

    def __init__(self, what: str, code: str = "world.unreachable", fix: str = "") -> None:
        super().__init__(what)
        self.what, self.code, self.fix = what, code, fix


# --------------------------------------------------------------------------- config


def is_loopback(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in _LOOPBACK or host.startswith("127.")


def _pinned(image: str) -> bool:
    if "@sha256:" in image:
        return True
    last = image.rsplit("/", 1)[-1]
    return ":" in last and last.rsplit(":", 1)[1] not in ("", "latest")


def config_problems(config: Dict[str, Any], base_dir: Optional[Path] = None) -> List[Problem]:
    """Every problem in an `http` world's config, offline (HTW-007, HTW-015)."""
    problems: List[Problem] = []
    for name in config:
        if name not in FIELDS and name != SEATS:
            match = difflib.get_close_matches(str(name), FIELDS, 1, 0.6)
            fix = f'did you mean "{match[0]}"?' if match else "known fields: " + ", ".join(FIELDS)
            problems.append((str(name), f'unknown field "{name}"', fix))
    given = [k for k in ("url", "start", "image") if k in config]
    if len(given) != 1:
        problems.append(
            (
                "url",
                "the http world needs exactly one of url, start and image"
                + (f" (got {', '.join(given)})" if given else ""),
                "give url for a running server, start for a command, or image for a container",
            )
        )
    url = config.get("url")
    if "url" in config:
        parsed = urlparse(str(url))
        if (
            not isinstance(url, str)
            or parsed.scheme not in ("http", "https")
            or not parsed.hostname
        ):
            problems.append(("url", f'"{url}" is not an http(s) URL', "e.g. http://127.0.0.1:8765"))
        elif not is_loopback(url):
            if config.get("allow_remote") is not True:
                problems.append(
                    (
                        "url",
                        f"{parsed.hostname} is not this machine",
                        "a remote world needs allow_remote: true",
                    )
                )
            elif parsed.scheme == "http" and config.get("allow_insecure_http") is not True:
                problems.append(
                    (
                        "url",
                        f"plain http to {parsed.hostname} is not encrypted",
                        "use https, or set allow_insecure_http: true",
                    )
                )
    start = config.get("start")
    if "start" in config and (
        not isinstance(start, list)
        or not start
        or not all(isinstance(c, (str, int)) for c in start)
    ):
        problems.append(("start", "start must be a command list", "e.g. [node, server.js]"))
    image = config.get("image")
    if "image" in config:
        if not isinstance(image, str) or not _pinned(image):
            problems.append(
                (
                    "image",
                    f'image "{image}" does not name one version',
                    "add a version tag or digest",
                )
            )
        port = config.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            problems.append(
                ("port", "image needs the port inside the container", "e.g. port: 8080")
            )
    elif "port" in config:
        problems.append(("port", '"port" is only for image', "remove it"))
    if "config" in config and not isinstance(config["config"], dict):
        problems.append(("config", "config must be a mapping", "e.g. config: {size: 5}"))
    files = config.get("files", [])
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        problems.append(("files", "files must list paths", "e.g. files: [server.js]"))
    elif base_dir is not None:
        for f in files:
            if not (base_dir / f).is_file():
                problems.append(
                    ("files", f"{f} is not a file next to the scenario", "fix the path")
                )
    for name, default in (("timeout_s", 30), ("max_response_kb", 1024), ("ready_s", 30)):
        value = config.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            problems.append((name, f"{name} must be a number above 0", f"e.g. {default}"))
    for name in ("allow_remote", "allow_insecure_http"):
        if name in config and not isinstance(config[name], bool):
            problems.append((name, f"{name} must be true or false", f"{name}: true"))
    token = config.get("token_env")
    if token is not None and not (isinstance(token, str) and _ENV_NAME.match(token)):
        problems.append(("token_env", "token_env must name a variable", "e.g. WORLD_TOKEN"))
    return problems


def file_hashes(config: Dict[str, Any], base_dir: Optional[Path]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for f in config.get("files") or []:
        path = (base_dir or Path.cwd()) / f
        with contextlib.suppress(OSError):
            out[str(f)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


# --------------------------------------------------------------------------- started servers


SAY: Callable[[str], None] = lambda m: print(m, file=sys.stderr, flush=True)  # noqa: E731


class _Started:
    def __init__(self, key: str, url: str, kind: str) -> None:
        self.key, self.url, self.kind = key, url, kind
        self.proc: Optional[subprocess.Popen] = None  # type: ignore[type-arg]
        self.log_path: Optional[Path] = None
        self.runtime: Any = None
        self.digest: Optional[str] = None

    def alive(self) -> bool:
        if self.proc is not None:
            return self.proc.poll() is None
        if self.runtime is not None:
            r = self.runtime(
                ["inspect", "-f", "{{.State.Running}}", _names(self.key)[0]], timeout=30
            )
            return bool(r.returncode == 0 and r.stdout.decode().strip() == "true")
        return True

    def log_text(self) -> str:
        raw = b""
        if self.log_path is not None:
            with contextlib.suppress(OSError):
                raw = self.log_path.read_bytes()
        elif self.runtime is not None:
            with contextlib.suppress(Exception):
                r = self.runtime(["logs", _names(self.key)[0]], timeout=60)
                raw = (r.stdout or b"") + (r.stderr or b"")
        if len(raw) > LOG_LIMIT:
            half = LOG_LIMIT // 2 - 64
            raw = raw[:half] + b"\n[... log cut ...]\n" + raw[-half:]
        return raw.decode("utf-8", "replace")

    def save_log(self, folder: Path) -> Optional[Path]:
        """HTW-011: the server's output next to the run log, when it failed."""
        text = self.log_text()
        if not text:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "world-server.log"
        path.write_text(text, encoding="utf-8")
        return path

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            _kill_tree(self.proc)
        if self.runtime is not None:
            server, relay, network = _names(self.key)
            with contextlib.suppress(Exception):
                self.runtime(["rm", "-f", relay, server], timeout=120)
                self.runtime(["network", "rm", network], timeout=60)


_STARTED: Dict[str, _Started] = {}
_LOCK = threading.Lock()
_ATEXIT = [False]


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Stop a started server and the processes it started (HTW-011)."""
    if sys.platform == "win32":  # sys.platform, so type checkers see each branch's own API
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False
        )
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if sys.platform != "win32":
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
        proc.kill()
        proc.wait(timeout=5)


def stop_all() -> int:
    """Stop every server this process started (HTW-011, HTW-012)."""
    with _LOCK:
        started = list(_STARTED.values())
        _STARTED.clear()
    for s in started:
        with contextlib.suppress(Exception):
            s.stop()
    return len(started)


def _names(key: str) -> Tuple[str, str, str]:
    base = f"agentplaykit-world-{key}"
    return base, base + "-relay", base


def server_key(config: Dict[str, Any], base_dir: Optional[Path]) -> str:
    what = {
        "start": config.get("start"),
        "image": config.get("image"),
        "port": config.get("port"),
        "cwd": str((base_dir or Path.cwd()).resolve()),
    }
    text = json.dumps(what, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _shared() -> Dict[str, str]:
    try:
        value = json.loads(os.environ.get(SHARED_ENV, "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _command(start: List[Any]) -> List[str]:
    cmd = [str(c) for c in start]
    if cmd and cmd[0] in ("python", "python3"):  # the same Python, on every system
        cmd[0] = sys.executable
    return cmd


def _runtime() -> Any:
    from agentplaykit.envs.container import ContainerError, find_runtime

    try:
        runtime = find_runtime("auto")
    except ContainerError as exc:
        raise WorldServerError(
            f"a world image needs a container runtime: {exc.what}",
            "environment.runtime_missing",
            "install Docker or Podman and start it, or use start or url",
        ) from exc
    ok, why = runtime.running()
    if not ok:
        raise WorldServerError(
            f"a world image needs a container runtime, and {runtime.name} is not running ({why})",
            "environment.runtime_missing",
            f"start {runtime.name}, then try again",
        )
    return runtime


def _start_process(config: Dict[str, Any], base_dir: Optional[Path], key: str) -> _Started:
    port = _free_port()
    started = _Started(key, f"http://127.0.0.1:{port}", "start")
    log = Path(tempfile.mkstemp(prefix=f"agentplaykit-world-{key}-", suffix=".log")[1])
    started.log_path = log
    cmd = _command(config["start"])
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        with log.open("wb") as out:
            started.proc = subprocess.Popen(
                cmd,
                cwd=str(base_dir or Path.cwd()),
                env={**os.environ, PORT_ENV: str(port)},
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
    except OSError as exc:
        raise WorldServerError(
            f"cannot start the world server {' '.join(cmd)}: {exc}",
            "world.unreachable",
            "check the start command, and that its program is installed",
        ) from exc
    return started


def _start_container(config: Dict[str, Any], key: str) -> _Started:
    runtime = _runtime()
    server, relay, network = _names(key)
    image = str(config["image"])
    labels = ["--label", LABEL, "--label", f"{KEY_LABEL}={key}"]
    for img in (image, RELAY_IMAGE):
        if runtime(["image", "inspect", img], timeout=60).returncode != 0:
            SAY(f"world: pulling {img} (once)")
            r = runtime(["pull", img], timeout=1800)
            if r.returncode != 0:
                raise WorldServerError(
                    f"cannot pull {img}", "world.unreachable", "check the image name"
                )
    runtime(["rm", "-f", relay, server], timeout=60)
    runtime(["network", "rm", network], timeout=60)
    steps = [
        ["network", "create", "--internal", *labels, network],
        ["run", "-d", "--name", server, *labels, "--network", network, "--network-alias", "world",
         image],
    ]  # fmt: skip
    port = _free_port()
    steps += [
        ["run", "-d", "--name", relay, *labels, "-p", f"127.0.0.1:{port}:{RELAY_PORT}",
         RELAY_IMAGE, f"TCP-LISTEN:{RELAY_PORT},fork,reuseaddr", f"TCP:world:{config['port']}"],
        ["network", "connect", network, relay],
    ]  # fmt: skip
    started = _Started(key, f"http://127.0.0.1:{port}", "image")
    started.runtime = runtime
    for args in steps:
        r = runtime(args, timeout=300)
        if r.returncode != 0:
            started.stop()
            message = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
            raise WorldServerError(
                f"cannot start the world container: {message[-300:]}",
                "world.unreachable",
                f"check the image and that {runtime.name} is healthy",
            )
    r = runtime(["image", "inspect", "-f", "{{json .RepoDigests}}", image], timeout=30)
    with contextlib.suppress(ValueError):
        for d in json.loads(r.stdout.decode() or "[]") or []:
            if isinstance(d, str) and "@" in d:
                started.digest = d.split("@", 1)[1]
                break
    return started


def ensure_server(
    config: Dict[str, Any],
    base_dir: Optional[Path] = None,
    *,
    log_dir: Optional[Path] = None,
    say: Optional[Callable[[str], None]] = None,
) -> Tuple[str, Optional[_Started]]:
    """The world server's URL, starting it if the config says how (HTW-011..014)."""
    if "url" in config:
        return str(config["url"]).rstrip("/"), None
    say = say or SAY
    key = server_key(config, base_dir)
    with _LOCK:
        if key in _STARTED:
            return _STARTED[key].url, _STARTED[key]
        shared = _shared().get(key)
    if shared and _handshake_raw(shared, 5) is not None:  # started by the experiment's parent
        return shared, None
    started = (
        _start_container(config, key)
        if "image" in config
        else _start_process(config, base_dir, key)
    )
    if not _ATEXIT[0]:
        atexit.register(stop_all)
        _ATEXIT[0] = True
    what = " ".join(str(c) for c in config.get("start") or []) or str(config.get("image"))
    say(f"world: starting {what}")
    begin = time.monotonic()
    last = begin
    ready_s = float(config.get("ready_s", 30))
    while _handshake_raw(started.url, 2) is None:
        if not started.alive():
            if log_dir is not None:
                started.save_log(log_dir)
            started.stop()
            raise WorldServerError(
                f"the world server {what} stopped while starting",
                "world.unreachable",
                "read its output in world-server.log next to the run log, or run the command "
                "yourself to see the error",
            )
        now = time.monotonic()
        if now - begin > ready_s:
            if log_dir is not None:
                started.save_log(log_dir)
            started.stop()
            tail = started.log_text().strip()[-300:]
            raise WorldServerError(
                f"the world server {what} did not answer GET /agentplay within {ready_s:.0f} s"
                + (f"; its output ends: {tail}" if tail else "; it printed nothing"),
                "world.unreachable",
                f"check that it listens on the port in {PORT_ENV}, or raise ready_s",
            )
        if now - last >= 10:
            say(f"world: waiting for {what} ({now - begin:.0f} s)")
            last = now
        time.sleep(0.1)
    with _LOCK:
        _STARTED[key] = started
        shared_map = _shared()
        shared_map[key] = started.url
        os.environ[SHARED_ENV] = json.dumps(shared_map)  # HTW-013: workers inherit it
    say(f"world: ready on {started.url} after {time.monotonic() - begin:.1f} s")
    return started.url, started


# --------------------------------------------------------------------------- requests


_SCHEMA: Dict[str, Any] = {}


def _schema() -> Dict[str, Any]:
    if not _SCHEMA:
        from agentplaykit.core.log import load_schema

        _SCHEMA.update(load_schema("world-protocol.schema.json"))
    return _SCHEMA


def validate(kind: str, data: Any, request: str) -> None:
    """HTW-003: an answer must match its part of the protocol schema."""
    import jsonschema

    schema = {**_schema(), "$ref": f"#/$defs/{kind}"}
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.path)
    )
    if errors:
        e = errors[0]
        where = ".".join(str(p) for p in e.path) or "(the answer)"
        raise WorldServerError(
            f"the world server's answer to {request} does not follow the protocol: "
            f"{where}: {e.message[:200]}",
            "world.protocol",
            "fix the server; `agentplaykit test <url>` checks every answer",
        )


def _handshake_raw(url: str, timeout: float) -> Optional[Dict[str, Any]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "/agentplay", timeout=timeout) as r:
            data = json.loads(r.read(65536).decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


class Client:
    """Requests to one world server, with the caps of HTW-006 and the token of HTW-016."""

    def __init__(self, url: str, config: Dict[str, Any]) -> None:
        self.url = url.rstrip("/")
        self.timeout = float(config.get("timeout_s", 30))
        self.limit = int(float(config.get("max_response_kb", 1024)) * 1024)
        token_env = config.get("token_env")
        self.token = os.environ.get(token_env) if isinstance(token_env, str) else None
        handlers: List[Any] = [urllib.request.ProxyHandler({})] if is_loopback(self.url) else []
        self.opener = urllib.request.build_opener(*handlers)
        self.sent: List[Tuple[str, str, Any]] = []  # for tests: what was sent (HTW-016)

    def _redact(self, text: str) -> str:
        return text.replace(self.token, "[redacted]") if self.token else text

    def request(self, method: str, path: str, body: Any = None) -> Any:
        label = f"{method} {path.split('?')[0]}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        self.sent.append((method, path, body))
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                raw = response.read(self.limit + 1)
        except urllib.error.HTTPError as exc:
            text = exc.read(2000).decode("utf-8", "replace")
            with contextlib.suppress(ValueError, AttributeError):
                text = str(json.loads(text).get("error", text))
            raise WorldServerError(
                f"the world server answered {label} with HTTP {exc.code}: "
                f"{self._redact(text)[:300]}",
                "world.protocol",
                "fix the server; an illegal move must be answered with 200 and ok: false",
            ) from exc
        except (socket.timeout, TimeoutError) as exc:
            raise WorldServerError(
                f"the world server did not answer {label} within {self.timeout:.0f} s",
                "world.unreachable",
                "check that the server is running and not stuck, or raise timeout_s",
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise WorldServerError(
                    f"the world server did not answer {label} within {self.timeout:.0f} s",
                    "world.unreachable",
                    "check that the server is running and not stuck, or raise timeout_s",
                ) from exc
            raise WorldServerError(
                f"cannot reach the world server at {self.url} ({label}): {reason}",
                "world.unreachable",
                "start the world server, or check its url",
            ) from exc
        if len(raw) > self.limit:
            raise WorldServerError(
                f"the world server's answer to {label} is larger than {self.limit // 1024} KB",
                "world.protocol",
                "send smaller observations, or raise max_response_kb",
            )
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError) as exc:
            raise WorldServerError(
                f"the world server's answer to {label} is not UTF-8 JSON",
                "world.protocol",
                "answer every request with a JSON object",
            ) from exc

    def handshake(self) -> Dict[str, Any]:
        data = self.request("GET", "/agentplay")
        validate("handshake", data, "GET /agentplay")
        if data["protocol"] != PROTOCOL:  # HTW-002
            raise WorldServerError(
                f"the world server speaks protocol {data['protocol']}, and this AgentPlay "
                f"speaks protocol {PROTOCOL}",
                "world.protocol",
                "use a server for protocol 1, or an AgentPlay that speaks its version",
            )
        return dict(data)


# --------------------------------------------------------------------------- the world


class HttpWorld(Environment):
    """A world whose rules run in a world server (SPEC-034)."""

    name = "http"
    version = "1"
    seats_from_scenario = SEATS  # the scenario's agent IDs, sent when a session starts

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        problems = config_problems(self.config)
        if problems:
            fld, what, fix = problems[0]
            from agentplaykit.agents.config import ConfigError

            raise ConfigError(f"http world {fld}: {what}", fix)
        self.base_dir: Optional[Path] = None
        self.client: Optional[Client] = None
        self.started: Optional[_Started] = None
        self.server: Dict[str, Any] = {}
        self.session: Optional[str] = None
        self.seats: Optional[List[str]] = self.config.get(SEATS)
        self._describe: Optional[Dict[str, Any]] = None
        self._agents: List[str] = []
        self.state: Dict[str, Any] = {"turn": 0, "done": False, "to_act": [], "outcome": None}
        self._views: Dict[str, Dict[str, Any]] = {}
        self.log_dir: Optional[Path] = None

    # ---- the server ----
    def start_server(self, log_dir: Optional[Path] = None) -> Dict[str, Any]:
        """Start (or find) the server and shake hands; before the run's clock (HTW-014)."""
        if self.client is not None:
            return self.server
        self.log_dir = log_dir
        url, self.started = ensure_server(self.config, self.base_dir, log_dir=log_dir)
        client = Client(url, self.config)
        hello = client.handshake()
        self.client = client
        info: Dict[str, Any] = {
            "name": hello["name"],
            "version": hello["version"],
            "protocol": hello["protocol"],
        }
        if is_loopback(url):
            info["url"] = url
        else:
            info["host"] = urlparse(url).hostname
        if "start" in self.config:
            info["start"] = [str(c) for c in self.config["start"]]
        if "image" in self.config:
            info["image"] = self.config["image"]
            info["digest"] = self.started.digest if self.started is not None else None
        if "max_sessions" in hello:
            info["max_sessions"] = hello["max_sessions"]
        self.server = info
        return info

    def _client(self) -> Client:
        if self.client is None:
            self.start_server(self.log_dir)
        assert self.client is not None
        return self.client

    def _new_session(self, seed: int) -> Dict[str, Any]:
        body: Dict[str, Any] = {"seed": int(seed), "config": dict(self.config.get("config") or {})}
        if self.seats:
            body["agents"] = list(self.seats)
        data = self._client().request("POST", "/sessions", body)
        validate("session", data, "POST /sessions")
        return dict(data)

    def _delete(self) -> None:
        if self.session is not None and self.client is not None:
            sid, self.session = self.session, None
            with contextlib.suppress(Exception):  # HTW-010: never changes the result
                self.client.request("DELETE", f"/sessions/{quote(sid)}")

    def _set_state(self, state: Dict[str, Any]) -> None:
        if state.get("turn") != self.state.get("turn") or state.get("done") != self.state.get(
            "done"
        ):
            self._views.clear()
        self.state = dict(state)

    # ---- SPEC-001 ----
    def describe(self) -> Dict[str, Any]:
        if self._describe is None:
            data = self._new_session(0)  # the description, before the runner's reset
            with contextlib.suppress(Exception):
                self._client().request("DELETE", f"/sessions/{quote(data['session'])}")
            self._describe = dict(data["describe"])
        out = {k: v for k, v in self._describe.items() if k not in ("kind", "files", "server")}
        out.setdefault("version", "0")
        out["version"] = str(out["version"])
        out.update(
            {
                "kind": "http",
                "files": file_hashes(self.config, self.base_dir),
                "server": self.server,
            }
        )
        return out

    def reset(self, seed: int) -> None:
        self._delete()
        data = self._new_session(seed)
        self.session = str(data["session"])
        self._describe = dict(data["describe"])
        self._agents = [str(a) for a in data["agents"]]
        self._views.clear()
        self.state = {"turn": -1}
        self._set_state(data["state"])

    def agents(self) -> List[str]:
        return list(self._agents)

    def done(self) -> bool:
        return bool(self.state.get("done"))

    def to_act(self) -> List[str]:
        return [] if self.done() else list(self.state.get("to_act") or [])

    def _view(self, agent: str) -> Dict[str, Any]:
        """HTW-008: one request per agent and turn, for observation and actions together."""
        if agent not in self._views:
            if self.session is None:
                raise WorldServerError("no session: reset first", "world.protocol")
            path = f"/sessions/{quote(self.session)}/observe?agent={quote(agent)}"
            data = self._client().request("GET", path)
            validate("observe", data, f"GET /sessions/{{s}}/observe?agent={agent}")
            self._views[agent] = data
        return self._views[agent]

    def observe(self, agent: str) -> Dict[str, Any]:
        return dict(self._view(agent)["observation"])

    def actions(self, agent: str) -> Any:
        return self._view(agent)["actions"]

    def check(self, agent: str, action: Any) -> Optional[str]:  # pragma: no cover - not used
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:  # pragma: no cover
        return None

    def step(self, agent: str, action: Any) -> Dict[str, Any]:
        if self.done():
            return {"ok": False, "error": "the episode is over", "done": True, "rewards": {},
                    "info": {}}  # fmt: skip
        if self.session is None:
            raise WorldServerError("no session: reset first", "world.protocol")
        body = {"agent": agent, "action": action, "turn": self.state.get("turn", 0)}
        data = self._client().request("POST", f"/sessions/{quote(self.session)}/step", body)
        validate("step", data, "POST /sessions/{s}/step")
        self._set_state(data["state"])
        return dict(data["result"])

    def outcome(self) -> Dict[str, Any]:
        out = self.state.get("outcome")
        if not isinstance(out, dict):
            raise WorldServerError(
                "the world server ended the game without an outcome",
                "world.protocol",
                "set state.outcome to {winners, scores} once done is true",
            )
        return dict(out)

    def forfeit(self, agent: str) -> Dict[str, Any]:
        if self.session is None:
            return super().forfeit(agent)
        path = f"/sessions/{quote(self.session)}/forfeit"
        data = self._client().request("POST", path, {"agent": agent})
        validate("forfeit", data, "POST /sessions/{s}/forfeit")
        return dict(data["outcome"])

    def close(self) -> None:
        """HTW-010: end the session; keep the server's output if it failed (HTW-011)."""
        self._delete()
        if self.started is not None and self.log_dir is not None and not self.started.alive():
            self.started.save_log(self.log_dir)


__all__ = [
    "FIELDS",
    "HttpWorld",
    "PROTOCOL",
    "WorldServerError",
    "config_problems",
    "ensure_server",
    "stop_all",
    "validate",
]
