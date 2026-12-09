# SPDX-License-Identifier: MIT
"""Model containers: `serve:` on chat agents (SPEC-033).

AgentPlay starts the model server (Ollama, vLLM, llama.cpp, or a custom image) in a Docker or
Podman container, waits until the model is ready, and points the agent at it.

Layout of one served model:

    agentplaykit-model-<key>        the engine; on the default network only while it downloads,
                                    and on its own internal network (alias "model")
    agentplaykit-model-<key>-relay  a small TCP relay that publishes 127.0.0.1:<port> and reaches
                                    the engine over the internal network (SRV-006, SRV-014)
    agentplaykit-model-<key>        the internal network (no route to the internet)

Containers are shared by serving key (SRV-008): a process first looks for a running container
with the key's label, and starts one only if there is none. It removes only what it started,
when it ends (SRV-009), unless `keep: true` (SRV-010).
"""

from __future__ import annotations

import atexit
import difflib
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from agentplaykit.agents.config import ConfigError

LABEL = "agentplaykit=model"
KEY_LABEL = "agentplaykit.serve.key"
ROLE_LABEL = "agentplaykit.serve.role"
ENGINE_LABEL = "agentplaykit.serve.engine"
MODEL_LABEL = "agentplaykit.serve.model"
KEEP_LABEL = "agentplaykit.serve.keep"
RELAY_IMAGE = "alpine/socat:1.8.1.1"
DEFAULT_CACHE = "agentplaykit-models"
LOG_LIMIT = 1_000_000  # SRV-018: bytes of container log kept on failure
RELAY_PORT = 8080


class ServingError(Exception):
    """A model container could not be started or used (SPEC-033), with a SPEC-023 code."""

    def __init__(self, message: str, *, code: str = "serving.failed", fix: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.fix = fix


# The chat agents that take `serve` (SRV-001): the generic adapter and every preset over it.
CHAT_AGENTS = (
    "chat_api",
    "openai",
    "openrouter",
    "groq",
    "deepseek",
    "gemini",
    "mistral",
    "together",
    "huggingface",
    "claude",
    "ollama",
)


@dataclass(frozen=True)
class Engine:
    """A model server AgentPlay knows how to start (SRV-002, SRV-003)."""

    image: str
    port: int
    cache_path: str
    ready: str  # the HTTP path polled until ready
    needs_gpu: bool = False
    env: Tuple[Tuple[str, str], ...] = ()


ENGINES: Dict[str, Engine] = {
    "ollama": Engine("ollama/ollama:0.40.18", 11434, "/root/.ollama", "/api/version"),
    "vllm": Engine(
        "vllm/vllm-openai:v0.34.0",
        8000,
        "/root/.cache/huggingface",
        "/v1/models",
        needs_gpu=True,
    ),
    "llamacpp": Engine(
        "ghcr.io/ggml-org/llama.cpp:server-b12375",
        8080,
        "/root/.cache/llama.cpp",
        "/v1/models",
        env=(("LLAMA_CACHE", "/root/.cache/llama.cpp"),),
    ),
}
ENGINE_NAMES = ("ollama", "vllm", "llamacpp", "custom")
FIELDS = (
    "engine",
    "model",
    "image",
    "command",
    "port",
    "ready",
    "ready_s",
    "gpus",
    "memory",
    "network",
    "env_from",
    "cache",
    "keep",
)
_MEMORY = re.compile(r"^\d+(\.\d+)?[bkmgBKMG]?$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VOLUME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def pinned(image: str) -> bool:
    """An image names one version: a digest, or a tag other than `latest` (SRV-003)."""
    if "@sha256:" in image:
        return True
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return False
    return last.rsplit(":", 1)[1] not in ("", "latest")


# --------------------------------------------------------------------------- the serve block


@dataclass(frozen=True)
class ServeSpec:
    """A checked `serve` mapping (SRV-002..004, SRV-011..015)."""

    engine: str
    model: str  # what the engine loads
    name: str  # what the agent sends (the agent's `model`)
    image: str
    command: Tuple[str, ...] = ()
    port: int = 0
    ready: str = ""
    ready_s: float = 600.0
    gpus: Any = "auto"  # "auto" | "all" | "none" | tuple of ints
    memory: Optional[str] = None
    network: str = "auto"  # "auto" (cut after ready) | "on" | "off"
    env_from: Tuple[str, ...] = ()
    cache: str = DEFAULT_CACHE
    keep: bool = False

    @property
    def key(self) -> str:
        """The serving key: everything that decides what the container serves (SRV-008)."""
        what = {
            "engine": self.engine,
            "image": self.image,
            "model": self.model,
            "name": self.name,
            "command": list(self.command),
            "port": self.port,
            "gpus": list(self.gpus) if isinstance(self.gpus, tuple) else self.gpus,
            "memory": self.memory,
            "network": self.network,
            "cache": self.cache,
        }
        text = json.dumps(what, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]

    @property
    def engine_port(self) -> int:
        return self.port if self.engine == "custom" else ENGINES[self.engine].port

    @property
    def ready_path(self) -> str:
        return self.ready if self.engine == "custom" else ENGINES[self.engine].ready


Problem = Tuple[str, str, str]  # (field under serve, what, fix)


def _closest(word: str, known: Sequence[str]) -> str:
    match = difflib.get_close_matches(word, list(known), 1, 0.6)
    return f'did you mean "{match[0]}"?' if match else f"known fields: {', '.join(known)}"


def serve_problems(raw: Any, agent_model: Any) -> List[Problem]:
    """Every problem in a `serve` mapping, without starting anything (SRV-002..004)."""
    problems: List[Problem] = []
    if not isinstance(raw, dict):
        return [("", "serve must be a mapping", "write serve: {engine: ollama}")]
    for name in raw:
        if name not in FIELDS:
            problems.append((str(name), f'unknown field "{name}"', _closest(str(name), FIELDS)))
    engine = raw.get("engine")
    if engine not in ENGINE_NAMES:
        match = difflib.get_close_matches(str(engine), ENGINE_NAMES, 1, 0.6)
        problems.append(
            (
                "engine",
                f'unknown engine "{engine}"' if engine is not None else "serve needs an engine",
                (f'did you mean "{match[0]}"? ' if match else "")
                + "use one of: "
                + ", ".join(ENGINE_NAMES),
            )
        )
    model = raw.get("model", agent_model)
    if not isinstance(model, str) or not model.strip():
        problems.append(("model", "no model to serve", "set the agent's model, or serve.model"))
    image = raw.get("image")
    if image is not None and (not isinstance(image, str) or not pinned(image)):
        problems.append(
            (
                "image",
                f'image "{image}" does not name one version',
                "add a version tag other than latest, or a digest (name@sha256:...)",
            )
        )
    if engine == "custom":
        if image is None:
            problems.append(("image", "engine custom needs an image", "add image: name:tag"))
        command = raw.get("command")
        if not isinstance(command, list) or not all(isinstance(c, (str, int)) for c in command):
            problems.append(
                ("command", "engine custom needs a command list", 'e.g. [serve, --port, "9000"]')
            )
        port = raw.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            problems.append(
                ("port", "engine custom needs the port inside the container", "e.g. 9000")
            )
        ready = raw.get("ready")
        if not isinstance(ready, str) or not ready.startswith("/"):
            problems.append(
                (
                    "ready",
                    "engine custom needs a ready path",
                    "a path that answers 200, e.g. /health",
                )
            )
    else:
        for name in ("command", "port", "ready"):
            if name in raw:
                problems.append(
                    (
                        name,
                        f'"{name}" is only for engine custom',
                        "remove it, or use engine: custom",
                    )
                )
    ready_s = raw.get("ready_s", 600)
    if isinstance(ready_s, bool) or not isinstance(ready_s, (int, float)) or ready_s <= 0:
        problems.append(("ready_s", "ready_s must be a number of seconds above 0", "e.g. 900"))
    gpus = raw.get("gpus", "auto")
    if isinstance(gpus, list):
        if not gpus or not all(
            isinstance(g, int) and not isinstance(g, bool) and g >= 0 for g in gpus
        ):
            problems.append(("gpus", "gpus must list device numbers", "e.g. gpus: [0, 1]"))
    elif gpus not in ("auto", "all", "none"):
        problems.append(("gpus", f'unknown gpus "{gpus}"', "use auto, all, none, or [0, 1]"))
    if engine == "vllm" and gpus == "none":
        problems.append(
            ("gpus", "vLLM needs a GPU", "use engine: ollama or llamacpp to serve on the CPU")
        )
    memory = raw.get("memory")
    if memory is not None and not (isinstance(memory, str) and _MEMORY.match(memory)):
        problems.append(("memory", f'memory "{memory}" is not a size', "e.g. 16g or 512m"))
    network = raw.get("network", "auto")
    if network is True:
        network = "on"
    if network is False:
        network = "off"
    if network not in ("auto", "on", "off"):
        problems.append(
            ("network", f'unknown network "{network}"', "use on or off, or leave it out")
        )
    env_from = raw.get("env_from", [])
    if not isinstance(env_from, list) or not all(
        isinstance(n, str) and _ENV_NAME.match(n) for n in env_from
    ):
        problems.append(
            ("env_from", "env_from must list variable names", "e.g. env_from: [HF_TOKEN]")
        )
    cache = raw.get("cache", DEFAULT_CACHE)
    if not isinstance(cache, str) or not _VOLUME.match(cache):
        problems.append(("cache", f'cache "{cache}" is not a volume name', "e.g. my-models"))
    keep = raw.get("keep", False)
    if not isinstance(keep, bool):
        problems.append(("keep", "keep must be true or false", "keep: true"))
    return problems


def parse_serve(raw: Any, agent_model: Any) -> ServeSpec:
    """The checked spec, or a config error naming the first problem."""
    problems = serve_problems(raw, agent_model)
    if problems:
        fld, what, fix = problems[0]
        raise ConfigError(f"serve{'.' + fld if fld else ''}: {what}", fix)
    engine = str(raw["engine"])
    gpus = raw.get("gpus", "auto")
    network = raw.get("network", "auto")
    network = (
        {True: "on", False: "off"}.get(network, network) if isinstance(network, bool) else network
    )
    return ServeSpec(
        engine=engine,
        model=str(raw.get("model", agent_model)),
        name=str(agent_model if agent_model is not None else raw.get("model")),
        image=str(raw.get("image") or ENGINES[engine].image),
        command=tuple(str(c) for c in raw.get("command") or ()),
        port=int(raw.get("port") or 0),
        ready=str(raw.get("ready") or ""),
        ready_s=float(raw.get("ready_s", 600)),
        gpus=tuple(gpus) if isinstance(gpus, list) else gpus,
        memory=raw.get("memory"),
        network=str(network),
        env_from=tuple(raw.get("env_from") or ()),
        cache=str(raw.get("cache", DEFAULT_CACHE)),
        keep=bool(raw.get("keep", False)),
    )


def config_problems(use: str, config: Dict[str, Any]) -> List[Problem]:
    """What `check` reports for an agent's `serve` (SRV-001): fields under `config`."""
    if "serve" not in config:
        return []
    if use not in CHAT_AGENTS:
        return [
            (
                "serve",
                f'agent "{use}" does not take "serve"',
                "use chat_api or one of its presets (" + ", ".join(CHAT_AGENTS[1:]) + ")",
            )
        ]
    problems: List[Problem] = []
    if "base_url" in config:
        problems.append(
            (
                "serve",
                'give "serve" or "base_url", not both: serve sets the agent\'s base_url',
                "remove base_url to let AgentPlay start the server, or remove serve",
            )
        )
    for fld, what, fix in serve_problems(config["serve"], config.get("model")):
        problems.append((f"serve.{fld}" if fld else "serve", what, fix))
    return problems


# --------------------------------------------------------------------------- talking to engines


class Http:
    """The engine's HTTP API, straight to 127.0.0.1 (no proxy). Tests swap in a fake."""

    def get(self, url: str, timeout: float = 5) -> Tuple[int, bytes]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read()
        except (urllib.error.URLError, OSError, ValueError):
            return 0, b""

    def post_lines(
        self, url: str, body: Dict[str, Any], timeout: float = 60
    ) -> Iterator[Dict[str, Any]]:
        """POST JSON and read a stream of JSON lines (Ollama's pull progress)."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                for line in response:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(item, dict):
                        yield item
        except urllib.error.HTTPError as exc:
            yield {"error": exc.read().decode("utf-8", "replace")[:300] or f"HTTP {exc.code}"}
        except (urllib.error.URLError, OSError) as exc:
            yield {"error": str(exc)}


HTTP: Http = Http()
CLOCK: Callable[[], float] = time.monotonic
SLEEP: Callable[[float], None] = time.sleep
RUNTIME: Optional[Callable[[], Any]] = None  # tests: a factory for a fake runtime
PLATFORM: str = sys.platform


def _runtime() -> Any:
    from agentplaykit.envs.container import ContainerError, find_runtime

    if RUNTIME is not None:
        return RUNTIME()
    try:
        runtime = find_runtime("auto")
    except ContainerError as exc:
        raise ServingError(
            f"serve needs a container runtime: {exc.what}",
            code="environment.runtime_missing",
            fix="install Docker or Podman and start it, or remove serve and set base_url "
            "to a server you start yourself",
        ) from exc
    return runtime


def _check_running(runtime: Any) -> None:
    """SRV-005: the runtime answers, before anything is started."""
    ok, why = runtime.running()
    if not ok:
        raise ServingError(
            f"serve needs a container runtime, and {runtime.name} is not running ({why})",
            code="environment.runtime_missing",
            fix=f"start {runtime.name} (for example open Docker Desktop, or "
            f"`sudo systemctl start {runtime.name}`), then try again",
        )


def _text(result: Any) -> str:
    return (result.stdout or b"").decode("utf-8", "replace").strip()


def _err(result: Any) -> str:
    raw = (result.stderr or result.stdout or b"").decode("utf-8", "replace").strip()
    return raw.splitlines()[-1] if raw else "no message"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# --------------------------------------------------------------------------- GPUs


def gpu_support(runtime: Any) -> bool:
    """Whether the runtime can pass NVIDIA GPUs through (SRV-012)."""
    if runtime.name.startswith("podman"):
        return any(Path(p).exists() for p in ("/etc/cdi/nvidia.yaml", "/var/run/cdi/nvidia.yaml"))
    try:
        r = runtime(["info", "--format", "{{json .Runtimes}}"], timeout=20)
    except Exception:
        return False
    return r.returncode == 0 and "nvidia" in _text(r).lower()


def gpu_names() -> List[str]:
    """The host's NVIDIA GPU models, best effort (model names only, SRV-016)."""
    import shutil
    import subprocess

    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    try:
        done = subprocess.run(
            [smi, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [n.strip() for n in done.stdout.decode("utf-8", "replace").splitlines() if n.strip()]


def gpu_args(
    spec: ServeSpec, runtime: Any, say: Callable[[str], None], who: str
) -> Tuple[List[str], List[str]]:
    """Runtime flags for the GPUs asked for, and the GPU names used (SRV-012)."""
    gpus = spec.gpus
    if gpus == "none":
        return [], []
    supported = gpu_support(runtime)
    if gpus == "auto":
        if PLATFORM == "darwin":
            say(
                f"{who}: containers on macOS cannot use the Mac's GPU, so the model runs on the "
                "CPU; for speed, install Ollama natively and use base_url instead"
            )
        if not supported:
            if spec.engine == "vllm":
                raise ServingError(
                    f"vLLM needs a GPU, and {runtime.name} cannot pass one through",
                    code="environment.no_gpu",
                    fix="install the NVIDIA Container Toolkit and restart "
                    f"{runtime.name}, or serve with engine: ollama or llamacpp on the CPU",
                )
            say(f"{who}: no GPU the container can use; serving on the CPU")
            return [], []
        names = gpu_names()
        say(f"{who}: using all GPUs ({', '.join(names) or 'NVIDIA'})")
        gpus = "all"
    if not supported:
        raise ServingError(
            f"serve.gpus asks for GPUs, and {runtime.name} cannot pass them through",
            code="environment.no_gpu",
            fix="install the NVIDIA Container Toolkit and restart "
            f"{runtime.name}, or set gpus: none to serve on the CPU",
        )
    names = gpu_names()
    podman = runtime.name.startswith("podman")
    if gpus == "all":
        flag = ["--device", "nvidia.com/gpu=all"] if podman else ["--gpus", "all"]
        return flag, names
    ids = [int(g) for g in gpus]
    used = [names[i] for i in ids if i < len(names)]
    if podman:
        flags: List[str] = []
        for i in ids:
            flags += ["--device", f"nvidia.com/gpu={i}"]
        return flags, used
    return ["--gpus", '"device=' + ",".join(str(i) for i in ids) + '"'], used


# --------------------------------------------------------------------------- the server


@dataclass
class Server:
    """One running model container, as this process sees it."""

    spec: ServeSpec
    runtime: Any
    name: str
    port: int
    owned: bool
    info: Dict[str, Any] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def root(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def state(self) -> Tuple[bool, bool, int]:
        """(running, killed for lack of memory, exit code) of the engine container."""
        r = self.runtime(
            [
                "inspect",
                "-f",
                "{{.State.Running}} {{.State.OOMKilled}} {{.State.ExitCode}}",
                self.name,
            ],
            timeout=30,
        )
        parts = _text(r).split()
        if r.returncode != 0 or len(parts) < 3:
            return False, False, -1
        try:
            code = int(parts[2])
        except ValueError:
            code = -1
        return parts[0] == "true", parts[1] == "true", code

    def log_text(self) -> str:
        """The engine's own log, at most LOG_LIMIT bytes with start and end kept (SRV-018)."""
        try:
            r = self.runtime(["logs", self.name], timeout=60)
        except Exception:
            return ""
        raw = (r.stdout or b"") + (r.stderr or b"")
        if len(raw) > LOG_LIMIT:
            half = LOG_LIMIT // 2 - 64
            raw = raw[:half] + b"\n[... log cut ...]\n" + raw[-half:]
        return raw.decode("utf-8", "replace")

    def save_log(self, folder: Path) -> Optional[Path]:
        """Write the engine log to `<folder>/<engine>.log` (SRV-018)."""
        text = self.log_text()
        if not text:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.spec.engine}.log"
        path.write_text(text, encoding="utf-8")
        return path

    def failed(self) -> bool:
        running, _, _ = self.state()
        return not running


_SERVERS: Dict[str, Server] = {}
_LOCK = threading.Lock()
_CLEANUP = [False]


def _names(key: str) -> Tuple[str, str, str]:
    base = f"agentplaykit-model-{key}"
    return base, base + "-relay", base


def _labels(spec: ServeSpec, role: str) -> List[str]:
    out = [
        "--label",
        LABEL,
        "--label",
        f"{KEY_LABEL}={spec.key}",
        "--label",
        f"{ROLE_LABEL}={role}",
        "--label",
        f"{ENGINE_LABEL}={spec.engine}",
        "--label",
        f"{MODEL_LABEL}={spec.model}",
        "--label",
        f"{KEEP_LABEL}={'1' if spec.keep else '0'}",
    ]
    return out


def _find_running(runtime: Any, key: str) -> Optional[int]:
    """The published port of a running relay for this serving key (SRV-008, SRV-010)."""
    r = runtime(
        [
            "ps",
            "--filter",
            f"label={KEY_LABEL}={key}",
            "--filter",
            f"label={ROLE_LABEL}=relay",
            "--format",
            "{{.Names}}",
        ],
        timeout=30,
    )
    names = _text(r).split()
    if r.returncode != 0 or not names:
        return None
    r = runtime(["port", names[0], str(RELAY_PORT)], timeout=30)
    match = re.search(r":(\d+)\s*$", _text(r).splitlines()[0] if _text(r) else "")
    return int(match.group(1)) if match else None


def _remove(runtime: Any, key: str) -> None:
    """Remove this key's containers and network, and nothing else."""
    engine, relay, network = _names(key)
    runtime(["rm", "-f", relay, engine], timeout=120)
    runtime(["network", "rm", network], timeout=60)


def _fail(server: Server, what: str, fix: str, code: str = "serving.failed") -> ServingError:
    return ServingError(what, code=code, fix=fix)


def _model_listed(body: bytes, name: str) -> bool:
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return False
    items = data.get("data") or data.get("models") or [] if isinstance(data, dict) else []
    ids = set()
    for item in items:
        if isinstance(item, dict):
            for k in ("id", "name", "model"):
                if isinstance(item.get(k), str):
                    ids.add(item[k])
    return name in ids or f"{name}:latest" in ids


def _size(n: Any) -> str:
    try:
        value = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value:.0f} B"
        value /= 1000
    return "?"


def _check_alive(server: Server, who: str) -> None:
    running, oom, code = server.state()
    if running:
        return
    if oom or code == 137:
        raise _fail(
            server,
            f"{who}: the {server.spec.engine} server was stopped for lack of memory"
            + (f" (serve.memory {server.spec.memory})" if server.spec.memory else ""),
            "serve a smaller model (or a smaller quantisation), or give it more memory "
            "with serve.memory",
            "serving.out_of_memory",
        )
    raise _fail(
        server,
        f"{who}: the {server.spec.engine} server stopped while starting (exit code {code})",
        "read its log (kept next to the run log under serving/), or run "
        "`agentplaykit model serve` to watch it start",
    )


def _wait_ready(server: Server, who: str, say: Callable[[str], None]) -> None:
    """SRV-007: poll the engine until it serves the model, printing progress every 10 s."""
    spec = server.spec
    start = CLOCK()
    last = start
    deadline = start + spec.ready_s

    def tick(message: str, force: bool = False) -> None:
        nonlocal last
        now = CLOCK()
        if force or now - last >= 10:
            say(f"{who}: {message} ({now - start:.0f} s)")
            last = now

    def timed_out() -> ServingError:
        return _fail(
            server,
            f"{who}: the {spec.engine} server was not ready after {spec.ready_s:.0f} s",
            "raise serve.ready_s (a first download can be large), or check the model name",
        )

    # 1. the server answers
    while True:
        status, body = HTTP.get(server.root + spec.ready_path)
        if status == 200 and (
            spec.engine not in ("vllm", "llamacpp") or _model_listed(body, spec.name)
        ):
            break
        _check_alive(server, who)
        if CLOCK() > deadline:
            raise timed_out()
        tick(f"waiting for {spec.engine} to load {spec.model}")
        SLEEP(1)
    if spec.engine != "ollama":
        return
    # 2. Ollama: pull the model (the owner) or wait until it is there (a sharer)
    if not server.owned:
        while True:
            status, body = HTTP.get(server.root + "/api/tags")
            if status == 200 and _model_listed(body, spec.name):
                return
            _check_alive(server, who)
            if CLOCK() > deadline:
                raise timed_out()
            tick(f"waiting for {spec.model} to download")
            SLEEP(1)
    if spec.network == "off":
        status, body = HTTP.get(server.root + "/api/tags")
        if not (status == 200 and _model_listed(body, spec.model)):
            raise _fail(
                server,
                f"{who}: {spec.model} is not in the model cache, and network: off "
                "cannot download it",
                "run once without network: off to download it, then turn it off",
            )
    else:
        say(f"{who}: downloading {spec.model} (once; it is cached for next time)")
        shown = False  # the first progress line is printed at once
        for item in HTTP.post_lines(
            server.root + "/api/pull", {"model": spec.model, "stream": True}, timeout=spec.ready_s
        ):
            if item.get("error"):
                raise _fail(
                    server,
                    f"{who}: Ollama could not download {spec.model}: {item['error']}",
                    "check the model name at https://ollama.com/library",
                )
            if "total" in item and "completed" in item:
                done, total = _size(item["completed"]), _size(item["total"])
                tick(f"downloading {spec.model}  {done} of {total}", force=not shown)
                shown = True
            elif item.get("status"):
                tick(str(item["status"]))
            if CLOCK() > deadline:
                raise timed_out()
    if spec.model != spec.name:  # the agent sends another name: copy the model to it
        for item in HTTP.post_lines(
            server.root + "/api/copy", {"source": spec.model, "destination": spec.name}
        ):
            if item.get("error"):
                raise _fail(
                    server,
                    f"{who}: Ollama could not name {spec.model} {spec.name}",
                    "check both names",
                )


def cache_path(spec: ServeSpec) -> str:
    """Where the model cache volume is mounted (SRV-011); custom engines get /models-cache."""
    return "/models-cache" if spec.engine == "custom" else ENGINES[spec.engine].cache_path


def _engine_args(spec: ServeSpec) -> List[str]:
    if spec.engine == "vllm":
        return [
            "--model",
            spec.model,
            "--served-model-name",
            spec.name,
            "--host",
            "0.0.0.0",
            "--port",
            str(spec.engine_port),
        ]
    if spec.engine == "llamacpp":
        return [
            "-hf",
            spec.model,
            "--alias",
            spec.name,
            "--host",
            "0.0.0.0",
            "--port",
            str(spec.engine_port),
        ]
    return list(spec.command)


def _digest(runtime: Any, image: str) -> Optional[str]:
    r = runtime(["image", "inspect", "-f", "{{json .RepoDigests}}", image], timeout=30)
    try:
        digests = json.loads(_text(r)) if r.returncode == 0 else []
    except ValueError:
        digests = []
    for d in digests or []:
        if isinstance(d, str) and "@" in d:
            return d.split("@", 1)[1]
    return None


def _revision(server: Server) -> Optional[str]:
    if server.spec.engine != "ollama":
        return None
    status, body = HTTP.get(server.root + "/api/tags")
    if status != 200:
        return None
    try:
        models = json.loads(body.decode("utf-8", "replace")).get("models") or []
    except (ValueError, AttributeError):
        return None
    for m in models:
        if isinstance(m, dict) and m.get("name") in (
            server.spec.model,
            f"{server.spec.model}:latest",
        ):
            digest = m.get("digest")
            return str(digest) if digest else None
    return None


def _start(spec: ServeSpec, runtime: Any, who: str, say: Callable[[str], None]) -> Server:
    engine_name, relay_name, network = _names(spec.key)
    gflags, used = gpu_args(spec, runtime, say, who)
    image = spec.image
    say(f"{who}: starting {spec.engine} ({image}) with {spec.model}")
    if runtime(["image", "inspect", image], timeout=60).returncode != 0:
        say(f"{who}: pulling {image} (once)")
        r = runtime(["pull", image], timeout=3600)
        if r.returncode != 0:
            raise ServingError(
                f"{who}: cannot pull {image}: {_err(r)}",
                code="serving.failed",
                fix="check the image name and your connection",
            )
    if runtime(["image", "inspect", RELAY_IMAGE], timeout=60).returncode != 0:
        runtime(["pull", RELAY_IMAGE], timeout=600)
    # stale containers of the same key that are not running (an earlier crash): remove them
    _remove(runtime, spec.key)
    r = runtime(
        [
            "network",
            "create",
            "--internal",
            "--label",
            LABEL,
            "--label",
            f"{KEY_LABEL}={spec.key}",
            network,
        ],
        timeout=60,
    )
    if r.returncode != 0:
        raise ServingError(
            f"{who}: cannot create the model's network: {_err(r)}",
            code="serving.failed",
            fix=f"check that {runtime.name} is healthy",
        )
    args = ["run", "-d", "--name", engine_name, *_labels(spec, "server")]
    args += ["--network", network, "--network-alias", "model"]
    args += [
        "-v",
        f"{spec.cache}:{cache_path(spec)}",
    ]
    if spec.memory:
        args += ["--memory", spec.memory]
    args += gflags
    for k, v in ENGINES[spec.engine].env if spec.engine != "custom" else ():
        args += ["-e", f"{k}={v}"]
    for name in spec.env_from:  # SRV-015: by name; the runtime reads the value from our env
        if name in os.environ:
            args += ["-e", name]
    args += [image, *_engine_args(spec)]
    r = runtime(args, timeout=300)
    if r.returncode != 0:
        _remove(runtime, spec.key)
        if "Conflict" in _err(r) or "already in use" in _err(r):
            raise _RacedError()
        raise ServingError(
            f"{who}: cannot start the {spec.engine} container: {_redact(_err(r), spec)}",
            code="environment.no_gpu" if "gpu" in _err(r).lower() else "serving.failed",
            fix="check the image and the serve settings, or run with gpus: none",
        )
    if spec.network != "off":  # the default network, for the download (SRV-014)
        default = "podman" if runtime.name.startswith("podman") else "bridge"
        runtime(["network", "connect", default, engine_name], timeout=60)
    port = free_port()
    r = runtime(
        [
            "run",
            "-d",
            "--name",
            relay_name,
            *_labels(spec, "relay"),
            "-p",
            f"127.0.0.1:{port}:{RELAY_PORT}",
            RELAY_IMAGE,
            f"TCP-LISTEN:{RELAY_PORT},fork,reuseaddr",
            f"TCP:model:{spec.engine_port}",
        ],
        timeout=120,
    )
    if r.returncode == 0:
        r = runtime(["network", "connect", network, relay_name], timeout=60)
    server = Server(spec, runtime, engine_name, port, owned=True)
    if r.returncode != 0:
        _remove(runtime, spec.key)
        raise ServingError(
            f"{who}: cannot publish the model's port: {_err(r)}",
            code="serving.failed",
            fix="try again; another program may have taken the port",
        )
    server.info["gpus"] = used
    return server


class _RacedError(Exception):
    """Another process started the same serving key first."""


def _redact(text: str, spec: ServeSpec) -> str:
    for name in spec.env_from:  # SRV-015
        value = os.environ.get(name)
        if value:
            text = text.replace(value, "[redacted]")
    return text


def ensure(
    spec: ServeSpec,
    *,
    who: str = "model",
    say: Optional[Callable[[str], None]] = None,
    log_dir: Optional[Path] = None,
) -> Server:
    """The ready server for `spec`, started if needed (SRV-005..010)."""
    say = say or _say
    with _LOCK:
        server = _SERVERS.get(spec.key)
        if server is not None:
            return server
        runtime = _runtime()
        _check_running(runtime)
        start = CLOCK()
        port = _find_running(runtime, spec.key)
        if port is not None:
            server = Server(spec, runtime, _names(spec.key)[0], port, owned=False)
            say(f"{who}: using the running {spec.engine} container on {server.base_url}")
        else:
            try:
                server = _start(spec, runtime, who, say)
            except _RacedError:
                port = _find_running(runtime, spec.key)
                if port is None:
                    raise ServingError(
                        f"{who}: another process is starting the same model container",
                        code="serving.failed",
                        fix="wait until it is ready, then try again",
                    ) from None
                server = Server(spec, runtime, _names(spec.key)[0], port, owned=False)
            _register_cleanup()
            if server.owned:
                _SERVERS[spec.key] = server  # removed at exit even if waiting fails
        try:
            _wait_ready(server, who, say)
        except ServingError:
            if log_dir is not None:
                server.save_log(log_dir)
            if server.owned:
                _SERVERS.pop(spec.key, None)
                if not spec.keep:
                    _remove(runtime, spec.key)
            raise
        if server.owned and spec.network == "auto":  # SRV-014: no internet during the run
            default = "podman" if runtime.name.startswith("podman") else "bridge"
            runtime(["network", "disconnect", default, server.name], timeout=60)
        seconds = round(CLOCK() - start, 1)
        server.info = {
            "engine": spec.engine,
            "image": spec.image,
            "digest": _digest(runtime, spec.image),
            "model": spec.model,
            "revision": _revision(server),
            "gpus": server.info.get("gpus", []),
            "key": spec.key,
            "start_s": seconds if server.owned else None,  # SRV-017: once per container
        }
        if server.owned:
            say(
                f"{who}: ready on {server.base_url} after {seconds:.0f} s"
                + (" (kept running: keep is true)" if spec.keep else "")
            )
        _SERVERS[spec.key] = server
        return server


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _register_cleanup() -> None:
    if not _CLEANUP[0]:
        atexit.register(cleanup)
        _CLEANUP[0] = True


def cleanup(say: Optional[Callable[[str], None]] = None) -> int:
    """Remove the containers this process started, unless kept (SRV-009, SRV-010)."""
    removed = 0
    with _LOCK:
        for key, server in list(_SERVERS.items()):
            if server.owned and not server.spec.keep:
                try:
                    _remove(server.runtime, key)
                    removed += 1
                except Exception:  # the runtime went away; `model prune` cleans up later
                    pass
            _SERVERS.pop(key, None)
    if removed:
        (say or _say)(f"removed {removed} model container{'s' if removed != 1 else ''}")
    return removed


def prestart(
    configs: Iterable[Tuple[str, Dict[str, Any]]],
    *,
    say: Optional[Callable[[str], None]] = None,
    log_dir: Optional[Path] = None,
) -> List[Server]:
    """Start every served model named in (label, agent config) pairs before any run (SRV-007)."""
    servers = []
    for label, config in configs:
        if isinstance(config, dict) and "serve" in config:
            spec = parse_serve(config["serve"], config.get("model"))
            servers.append(ensure(spec, who=f"model {label}", say=say, log_dir=log_dir))
    return servers


# --------------------------------------------------------------------------- model ps|stop|prune


def listing(runtime: Any) -> List[Dict[str, Any]]:
    """Running model containers (SRV-010): engine, model, port, key, kept or not."""
    fmt = '{{.Names}}\t{{.Label "' + KEY_LABEL + '"}}\t{{.Label "' + ROLE_LABEL + '"}}\t'
    fmt += '{{.Label "' + ENGINE_LABEL + '"}}\t{{.Label "' + MODEL_LABEL + '"}}\t'
    fmt += '{{.Label "' + KEEP_LABEL + '"}}\t{{.Status}}'
    r = runtime(["ps", "-a", "--filter", f"label={LABEL}", "--format", fmt], timeout=30)
    rows: Dict[str, Dict[str, Any]] = {}
    for line in _text(r).splitlines():
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        _, key, role, engine, model, keep, status = parts[:7]
        row = rows.setdefault(
            key,
            {
                "key": key,
                "engine": engine,
                "model": model,
                "kept": keep == "1",
                "port": "",
                "status": "",
            },
        )
        if role == "server":
            row["status"] = status
        if role == "relay":
            port = _find_running(runtime, key)
            row["port"] = str(port) if port else ""
    return list(rows.values())


def stop(runtime: Any, key: Optional[str] = None) -> List[str]:
    """Stop and remove one model container by key (or a prefix), or all of them."""
    keys = [row["key"] for row in listing(runtime)]
    chosen = keys if key is None else [k for k in keys if k.startswith(key)]
    for k in chosen:
        _remove(runtime, k)
    return chosen


def prune(runtime: Any) -> List[str]:
    """Remove every model container and network AgentPlay labelled, and nothing else (SRV-009)."""
    r = runtime(["ps", "-aq", "--filter", f"label={LABEL}"], timeout=30)
    ids = _text(r).split() if r.returncode == 0 else []
    for cid in ids:
        runtime(["rm", "-f", cid], timeout=60)
    r = runtime(["network", "ls", "-q", "--filter", f"label={LABEL}"], timeout=30)
    for nid in _text(r).split() if r.returncode == 0 else []:
        runtime(["network", "rm", nid], timeout=60)
    return ids


def cache_size(runtime: Any, volume: str = DEFAULT_CACHE) -> Optional[int]:
    """Bytes used by the model cache volume, or None when it does not exist (SRV-011)."""
    if runtime(["volume", "inspect", volume], timeout=30).returncode != 0:
        return None
    r = runtime(["system", "df", "-v", "--format", "{{json .Volumes}}"], timeout=120)
    try:
        volumes = json.loads(_text(r)) if r.returncode == 0 else []
    except ValueError:
        volumes = []
    for v in volumes or []:
        if isinstance(v, dict) and v.get("Name") == volume:
            return _parse_size(str(v.get("Size", "")))
    return 0


def _parse_size(text: str) -> int:
    match = re.match(r"^\s*([\d.]+)\s*([kKmMgGtT]?)i?[bB]?\s*$", text)
    if not match:
        return 0
    scale = {"": 1, "k": 10**3, "m": 10**6, "g": 10**9, "t": 10**12}[match.group(2).lower()]
    return int(float(match.group(1)) * scale)


def remove_cache(runtime: Any, volume: str = DEFAULT_CACHE) -> bool:
    r = runtime(["volume", "rm", volume], timeout=120)
    return bool(r.returncode == 0)


def human_size(n: Optional[int]) -> str:
    return _size(n or 0)


__all__ = [
    "CHAT_AGENTS",
    "ENGINES",
    "LABEL",
    "Server",
    "ServeSpec",
    "ServingError",
    "cleanup",
    "config_problems",
    "ensure",
    "listing",
    "parse_serve",
    "pinned",
    "prestart",
    "prune",
    "serve_problems",
    "stop",
]
