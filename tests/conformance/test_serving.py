# SPDX-License-Identifier: MIT
"""SPEC-033: model containers (`serve:` on chat agents).

Most tests use a fake container runtime that answers like the Docker CLI and, when the relay
"starts", launches the fake engine (tests/fixtures/fake_engine.py) on the published port, so
the agent talks real HTTP to it. Tests marked `docker` start real containers.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
import yaml

from agentplaykit.agents import serving
from agentplaykit.agents.chat_api import ChatApiAgent
from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.providers import OllamaAgent
from agentplaykit.cli.main import main
from agentplaykit.core.log import validate_log
from agentplaykit.envs import container
from agentplaykit.envs.container import Result, find_runtime
from agentplaykit.scenario import check_scenario, load_scenario_text, run_scenario

ROOT = Path(__file__).resolve().parents[2]
FAKE_ENGINE = ROOT / "tests" / "fixtures" / "fake_engine.py"
ENGINE_CODE = FAKE_ENGINE.read_text(encoding="utf-8")


def _docker_ready() -> bool:
    try:
        return bool(find_runtime("auto").running()[0])
    except Exception:
        return False


DOCKER = _docker_ready()
docker = pytest.mark.skipif(not DOCKER, reason="needs a running Docker or Podman")


# --------------------------------------------------------------------------- the fakes


def ok(text: str = "") -> Result:
    return Result(0, text.encode("utf-8"), b"")


class FakeRuntime:
    """Answers the Docker CLI calls serving.py makes, and remembers them."""

    def __init__(
        self,
        *,
        up: bool = True,
        gpus: bool = False,
        engine_runs: bool = True,
        oom: bool = False,
        log: bytes = b"engine starting\n",
    ) -> None:
        self.name = "docker"
        self.up, self.gpus, self.engine_runs, self.oom, self.log = up, gpus, engine_runs, oom, log
        self.calls: List[List[str]] = []
        self.containers: Dict[str, Dict[str, Any]] = {}
        self.networks: Dict[str, Dict[str, str]] = {}
        self.volumes: Dict[str, int] = {"agentplaykit-models": 4_700_000_000}
        self.engines: List[subprocess.Popen] = []  # type: ignore[type-arg]

    def running(self) -> Tuple[bool, str]:
        return (True, "27.0.0") if self.up else (False, "Cannot connect to the Docker daemon")

    def leftovers(self) -> List[str]:  # sandbox containers (SPEC-014): none here
        return []

    def runs(self, role: str = "server") -> List[List[str]]:
        return [c for c in self.calls if c[0] == "run" and f"agentplaykit.serve.role={role}" in c]

    def kill(self, name: str) -> None:
        box = self.containers.pop(name, None)
        if box and box.get("proc") is not None:
            box["proc"].terminate()
            box["proc"].wait(timeout=10)

    def close(self) -> None:
        for name in list(self.containers):
            self.kill(name)

    def __call__(self, args: List[str], *, input: Any = None, timeout: Any = None) -> Result:  # noqa: A002
        a = list(args)
        self.calls.append(a)
        cmd = a[0]
        if cmd == "info":
            return ok('{"runc":{}' + (',"nvidia":{}' if self.gpus else "") + "}")
        if cmd == "image":
            return ok('["example/image@sha256:abc123"]') if "-f" in a else ok("[]")
        if cmd == "pull":
            return ok()
        if cmd == "rm":
            for name in a[2:]:
                self.kill(name)
            return ok()
        if cmd == "network":
            sub = a[1]
            if sub == "create":
                labels = dict(v.split("=", 1) for v in a[a.index("--label") + 1 :: 2] if "=" in v)
                self.networks[a[-1]] = labels
            elif sub == "rm":
                self.networks.pop(a[-1], None)
            elif sub in ("connect", "disconnect"):
                box = self.containers.get(a[-1])
                if box is not None:
                    nets = box["networks"]
                    if sub == "connect":
                        nets.add(a[-2])
                    else:
                        nets.discard(a[-2])
            elif sub == "ls":
                return ok("\n".join(self.networks))
            return ok()
        if cmd == "run":
            name = a[a.index("--name") + 1]
            labels: Dict[str, str] = {}
            for i, v in enumerate(a):
                if v == "--label":
                    key, _, value = a[i + 1].partition("=")
                    labels[key] = value
            box: Dict[str, Any] = {
                "labels": labels,
                "args": a,
                "running": True,
                "networks": {a[a.index("--network") + 1]} if "--network" in a else {"bridge"},
                "proc": None,
            }
            if name in self.containers:
                return Result(125, b"", b"Conflict. The container name is already in use")
            self.containers[name] = box
            if labels.get(serving.ROLE_LABEL) == "relay":
                port = a[a.index("-p") + 1].split(":")[1]
                box["port"] = port
                engine = self.containers.get(name[: -len("-relay")])
                if engine is not None and engine["running"]:
                    model = engine["labels"].get(serving.MODEL_LABEL, "fake")
                    box["proc"] = subprocess.Popen(
                        [sys.executable, str(FAKE_ENGINE), port, model],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            elif not self.engine_runs:
                box["running"] = False
            return ok(name)
        if cmd == "ps":
            show_all = "-a" in a or "-aq" in a
            filters = [a[i + 1] for i, v in enumerate(a) if v == "--filter"]
            names = []
            for name, box in self.containers.items():
                if not show_all and not box["running"]:
                    continue
                good = True
                for f in filters:
                    key, _, value = f.partition("=")[2].partition("=")
                    if box["labels"].get(key) != value:
                        good = False
                if good:
                    names.append(name)
            fmt = a[a.index("--format") + 1] if "--format" in a else ""
            if "\t" in fmt:
                lines = []
                for name in names:
                    lab = self.containers[name]["labels"]
                    lines.append(
                        "\t".join(
                            [
                                name,
                                lab.get(serving.KEY_LABEL, ""),
                                lab.get(serving.ROLE_LABEL, ""),
                                lab.get(serving.ENGINE_LABEL, ""),
                                lab.get(serving.MODEL_LABEL, ""),
                                lab.get(serving.KEEP_LABEL, ""),
                                "Up 5 seconds",
                            ]
                        )
                    )
                return ok("\n".join(lines))
            return ok("\n".join(names))
        if cmd == "port":
            box = self.containers.get(a[1])
            return ok(f"127.0.0.1:{box['port']}") if box else Result(1, b"", b"no such container")
        if cmd == "inspect":
            box = self.containers.get(a[-1])
            if box is None:
                return Result(1, b"", b"no such container")
            if self.oom:
                return ok("false true 137")
            return ok(f"{'true' if box['running'] else 'false'} false {0 if box['running'] else 1}")
        if cmd == "logs":
            return Result(0, self.log, b"")
        if cmd == "volume":
            if a[1] == "inspect":
                return ok("{}") if a[-1] in self.volumes else Result(1, b"", b"no such volume")
            if a[1] == "rm":
                self.volumes.pop(a[-1], None)
                return ok()
        if cmd == "system":
            vols = [{"Name": k, "Size": f"{v / 1e9:.1f}GB"} for k, v in self.volumes.items()]
            return ok(json.dumps(vols))
        return Result(1, b"", f"fake runtime: unknown command {a}".encode())


class FakeHttp:
    """An engine's HTTP API without a server: ready after `wait` polls; Ollama's pull."""

    def __init__(self, *, wait: int = 0, models: Optional[List[str]] = None) -> None:
        self.wait = wait
        self.models = models if models is not None else []
        self.gets: List[str] = []
        self.posts: List[Tuple[str, Dict[str, Any]]] = []

    def get(self, url: str, timeout: float = 5) -> Tuple[int, bytes]:
        self.gets.append(url)
        if self.wait > 0:
            self.wait -= 1
            return 0, b""
        if url.endswith("/api/tags"):
            return 200, json.dumps(
                {"models": [{"name": m, "digest": "d1g3st"} for m in self.models]}
            ).encode()
        if url.endswith("/v1/models"):
            return 200, json.dumps({"data": [{"id": m} for m in self.models]}).encode()
        return 200, b"{}"

    def post_lines(
        self, url: str, body: Dict[str, Any], timeout: float = 60
    ) -> Iterator[Dict[str, Any]]:
        self.posts.append((url, body))
        if url.endswith("/api/pull"):
            yield {"status": "pulling manifest"}
            yield {"status": "downloading", "total": 4_700_000_000, "completed": 1_200_000_000}
            yield {"status": "success"}
            self.models.append(str(body["model"]))
        else:
            yield {"status": "success"}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRuntime]:
    runtime = FakeRuntime()
    monkeypatch.setattr(serving, "RUNTIME", lambda: runtime)
    monkeypatch.setattr(container, "find_runtime", lambda choice="auto": runtime)  # the CLI's
    monkeypatch.setattr(serving, "SLEEP", lambda s: time.sleep(0.05))
    monkeypatch.setattr(serving, "PLATFORM", "linux")
    serving._SERVERS.clear()
    yield runtime
    serving.cleanup(say=lambda m: None)
    runtime.close()


def custom(**extra: Any) -> Dict[str, Any]:
    serve = {
        "engine": "custom",
        "image": "python:3.12-slim",
        "command": ["python3", "-c", ENGINE_CODE, "9000", "fake"],
        "port": 9000,
        "ready": "/health",
        "gpus": "none",
    }
    serve.update(extra)
    return serve


def scenario(serve: Dict[str, Any], *, tmp: Path, use: str = "chat_api", **cfg: Any) -> str:
    doc = {
        "agentplay": 1,
        "name": "served",
        "world": {"use": "tic-tac-toe"},
        "log": {"path": str(tmp / "served.jsonl")},
        "agents": [
            {"id": "x", "use": use, "config": {"model": "fake", "serve": serve, **cfg}},
            {"id": "o", "use": "scripted/random"},
        ],
    }
    return yaml.safe_dump(doc, sort_keys=False)


def events(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def quiet(_: str) -> None:
    pass


# --------------------------------------------------------------------------- SRV-001..004


def test_SRV_001_chat_agents_take_serve_and_not_with_base_url(tmp_path: Path) -> None:
    agent = ChatApiAgent({"model": "fake", "serve": {"engine": "ollama"}})
    assert agent.serve_spec is not None and agent.local and agent.key is None
    preset = OllamaAgent({"model": "qwen2.5:3b", "serve": {"engine": "ollama"}})
    assert preset.serve_spec is not None and preset.serve_spec.model == "qwen2.5:3b"
    with pytest.raises(ConfigError, match='"serve" or "base_url", not both'):
        ChatApiAgent({"model": "m", "base_url": "http://x/v1", "serve": {"engine": "ollama"}})
    both = tmp_path / "both.yaml"
    both.write_text(scenario({"engine": "ollama"}, tmp=tmp_path, base_url="http://h/v1"))
    problems = [str(p) for p in check_scenario(both)]
    assert any(
        "not both" in p and "base_url" in p and "agents[0].config.serve" in p for p in problems
    )
    bot = tmp_path / "bot.yaml"
    bot.write_text(scenario({"engine": "ollama"}, tmp=tmp_path, use="scripted/random"))
    problems = [str(p) for p in check_scenario(bot)]
    assert any('does not take "serve"' in p and "chat_api" in p for p in problems)


def test_SRV_002_engines_model_and_unknown_fields() -> None:
    for engine in ("ollama", "vllm", "llamacpp"):
        spec = serving.parse_serve({"engine": engine, "gpus": "all"}, "m")
        assert spec.engine == engine and spec.model == "m" and spec.name == "m"
    spec = serving.parse_serve({"engine": "vllm", "model": "Qwen/Qwen2.5-1.5B-Instruct"}, "qwen")
    assert spec.model == "Qwen/Qwen2.5-1.5B-Instruct" and spec.name == "qwen"
    assert "--served-model-name" in serving._engine_args(spec)
    problems = serving.serve_problems({"engine": "olama"}, "m")
    assert problems[0][0] == "engine" and 'did you mean "ollama"' in problems[0][2]
    problems = serving.serve_problems({"engine": "ollama", "gpu": "all"}, "m")
    assert ("gpu", 'unknown field "gpu"', 'did you mean "gpus"?') in problems


def test_SRV_003_default_images_are_pinned_and_latest_is_refused() -> None:
    for engine in serving.ENGINES.values():
        assert serving.pinned(engine.image) and ":latest" not in engine.image
    assert serving.pinned(serving.RELAY_IMAGE)
    assert serving.parse_serve({"engine": "ollama"}, "m").image == serving.ENGINES["ollama"].image
    for bad in ("ollama/ollama", "ollama/ollama:latest", "localhost:5000/ollama"):
        problems = serving.serve_problems({"engine": "ollama", "image": bad}, "m")
        assert problems and problems[0][0] == "image" and "one version" in problems[0][1]
    for good in ("ollama/ollama:0.40.18", "ollama/ollama@sha256:" + "0" * 64):
        assert not serving.serve_problems({"engine": "ollama", "image": good}, "m")


def test_SRV_004_custom_engine_fields(fake: FakeRuntime) -> None:
    fields = {p[0] for p in serving.serve_problems({"engine": "custom"}, "m")}
    assert {"image", "command", "port", "ready"} <= fields
    assert serving.serve_problems({"engine": "ollama", "port": 1}, "m")[0][0] == "port"
    spec = serving.parse_serve(custom(), "fake")
    server = serving.ensure(spec, say=quiet)
    run = fake.runs()[0]
    assert run[-5:] == ["python3", "-c", ENGINE_CODE, "9000", "fake"]
    relay = fake.runs("relay")[0]
    assert relay[-1] == "TCP:model:9000"
    agent = ChatApiAgent({"model": "fake", "serve": custom()})
    agent.attach(server)
    reply = agent.act({"observation": {}, "actions": [4, 5], "agent_id": "x", "step": 0})
    assert reply["action"] == 4  # the fake engine speaks the OpenAI-compatible API


# --------------------------------------------------------------------------- SRV-005..010


def test_SRV_005_no_runtime_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    down = FakeRuntime(up=False)
    monkeypatch.setattr(serving, "RUNTIME", lambda: down)
    serving._SERVERS.clear()
    path = tmp_path / "s.yaml"
    path.write_text(scenario(custom(), tmp=tmp_path))
    code = main(["play", str(path)])
    err = capsys.readouterr().err
    assert code == 3 and "[environment.runtime_missing]" in err and "start docker" in err
    assert not down.runs() and not (tmp_path / "served.jsonl").exists()

    monkeypatch.setattr(serving, "RUNTIME", None)
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(serving.ServingError) as info:
        serving.ensure(serving.parse_serve({"engine": "ollama"}, "m"), say=quiet)
    assert info.value.code == "environment.runtime_missing"
    assert "docker and podman" in str(info.value) and "Docker or Podman" in info.value.fix


def test_SRV_006_localhost_only_no_host_mounts_labels(fake: FakeRuntime) -> None:
    spec = serving.parse_serve(custom(), "fake")
    server = serving.ensure(spec, say=quiet)
    assert server.base_url.startswith("http://127.0.0.1:")
    relay = fake.runs("relay")[0]
    publish = relay[relay.index("-p") + 1]
    assert re.fullmatch(r"127\.0\.0\.1:\d+:8080", publish)
    engine = fake.runs()[0]
    assert "-p" not in engine
    for run in (engine, relay):
        assert "--privileged" not in run
        assert "agentplaykit=model" in run and f"agentplaykit.serve.key={spec.key}" in run
        mounts = [run[i + 1] for i, v in enumerate(run) if v in ("-v", "--volume", "--mount")]
        assert all(not m.split(":")[0].startswith(("/", ".", "~")) for m in mounts)


def test_SRV_007_waits_until_ready_with_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = FakeRuntime()
    clock = Clock()
    http = FakeHttp(wait=35, models=["qwen"])
    monkeypatch.setattr(serving, "RUNTIME", lambda: runtime)
    monkeypatch.setattr(serving, "HTTP", http)
    monkeypatch.setattr(serving, "CLOCK", clock)
    monkeypatch.setattr(serving, "SLEEP", clock.sleep)
    serving._SERVERS.clear()
    said: List[Tuple[float, str]] = []
    spec = serving.parse_serve(
        {"engine": "llamacpp", "model": "Qwen/Q-GGUF:Q4_K_M", "gpus": "none"}, "qwen"
    )
    serving.ensure(spec, say=lambda m: said.append((clock.now, m)))
    waits = [t for t, m in said if "waiting for llamacpp" in m]
    assert len(waits) >= 3 and all(b - a <= 10 for a, b in zip(waits, waits[1:]))
    assert said[-1][1].startswith("model: ready on http://127.0.0.1:")
    serving.cleanup(say=quiet)
    # Ollama: the server answers, then the model is pulled with download progress
    http = FakeHttp(models=[])
    monkeypatch.setattr(serving, "HTTP", http)
    messages: List[str] = []
    serving.ensure(
        serving.parse_serve({"engine": "ollama", "gpus": "none"}, "qwen2.5:3b"), say=messages.append
    )
    assert http.posts[0] == (http.posts[0][0], {"model": "qwen2.5:3b", "stream": True})
    assert any("1.2 GB of 4.7 GB" in m for m in messages)
    serving.cleanup(say=quiet)
    # not ready in time: a clear error, and the container is removed
    monkeypatch.setattr(serving, "HTTP", FakeHttp(wait=10**6))
    with pytest.raises(serving.ServingError) as info:
        serving.ensure(
            serving.parse_serve({"engine": "ollama", "gpus": "none", "ready_s": 30}, "m"), say=quiet
        )
    assert info.value.code == "serving.failed" and "ready_s" in info.value.fix
    assert not runtime.containers


def test_SRV_007_wait_does_not_count_toward_the_time_limit(
    fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slow = serving.Http()
    real_get = slow.get

    def get(url: str, timeout: float = 5) -> Tuple[int, bytes]:
        time.sleep(0.4)
        return real_get(url, timeout)

    monkeypatch.setattr(slow, "get", get)
    monkeypatch.setattr(serving, "HTTP", slow)
    text = scenario(custom(), tmp=tmp_path).replace(
        "agents:", "limits: {max_seconds: 1}\nagents:", 1
    )
    result = run_scenario(load_scenario_text(text))
    start, end = events(result.log_path)[0], events(result.log_path)[-1]
    assert start["agents"][0]["serving"]["start_s"] >= 0.4  # it waited ...
    assert end["reason"] == "finished"  # ... and the run did not hit max_seconds


def test_SRV_008_one_container_per_serving_key(fake: FakeRuntime, tmp_path: Path) -> None:
    doc = yaml.safe_load(scenario(custom(), tmp=tmp_path))
    doc["agents"][1] = {
        "id": "o",
        "use": "chat_api",
        "config": {"model": "fake", "serve": custom()},
    }
    text = yaml.safe_dump(doc)
    for _ in range(3):  # play --runs: one process, many runs
        run_scenario(load_scenario_text(text))
    assert len(fake.runs()) == 1
    other = serving.parse_serve(custom(memory="1g"), "fake")
    serving.ensure(other, say=quiet)
    assert len(fake.runs()) == 2
    # another process (a worker) finds the running container by its key and does not own it
    serving._SERVERS.clear()
    shared = serving.ensure(serving.parse_serve(custom(), "fake"), say=quiet)
    assert not shared.owned and len(fake.runs()) == 2
    serving._SERVERS.clear()
    assert serving.cleanup(say=quiet) == 0 and len(fake.containers) == 4


def test_SRV_009_removes_what_it_started(
    fake: FakeRuntime, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    said: List[str] = []
    serving.ensure(serving.parse_serve(custom(), "fake"), say=quiet)
    assert serving.cleanup(say=said.append) == 1 and not fake.containers and not fake.networks
    assert said == ["removed 1 model container"]
    # failure while starting: removed at once
    fake.engine_runs = False
    with pytest.raises(serving.ServingError):
        serving.ensure(serving.parse_serve(custom(), "fake"), say=quiet)
    assert not fake.containers
    fake.engine_runs = True
    # interrupted (Ctrl+C) mid-run: the process's exit cleanup still removes it
    agent = ChatApiAgent({"model": "fake", "serve": custom()})
    agent.attach(serving.ensure(agent.serve_spec, say=quiet))  # type: ignore[arg-type]
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        pass
    assert serving._CLEANUP[0]  # registered with atexit
    serving.cleanup(say=quiet)
    assert not fake.containers
    # a container it did not start is never removed; doctor and prune find leftovers
    fake.containers["agentplaykit-model-feedbeef0000"] = {
        "labels": {"agentplaykit": "model", serving.KEY_LABEL: "feedbeef0000",
                   serving.ROLE_LABEL: "server", serving.KEEP_LABEL: "0"},
        "running": True, "networks": set(), "proc": None,
    }  # fmt: skip
    fake.containers["someone-else"] = {
        "labels": {},
        "running": True,
        "networks": set(),
        "proc": None,
    }
    serving.cleanup(say=quiet)
    assert "agentplaykit-model-feedbeef0000" in fake.containers
    assert main(["doctor"]) in (0, 1)
    assert "1 leftover model container(s) -> agentplaykit model prune" in capsys.readouterr().out
    assert main(["model", "prune"]) == 0
    assert list(fake.containers) == ["someone-else"]


def test_SRV_009_ctrl_c_removes_the_container(tmp_path: Path) -> None:
    """A real process: `model serve` stopped with Ctrl+C removes its container."""
    if os.name == "nt":
        pytest.skip("SIGINT to a child process is POSIX-only")
    script = tmp_path / "run.py"
    script.write_text(
        "import sys, json\n"
        f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "from test_serving import FakeRuntime\n"
        "from agentplaykit.agents import serving\n"
        "rt = FakeRuntime()\n"
        "serving.RUNTIME = lambda: rt\n"
        "import atexit\n"
        "atexit.register(lambda: print('LEFT', json.dumps(sorted(rt.containers)), flush=True))\n"
        "atexit.register(rt.close)\n"
        "from agentplaykit.cli.main import main\n"
        "sys.exit(main(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    agent = json.dumps({"use": "chat_api", "config": {"model": "fake", "serve": custom()}})
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.Popen(
        [sys.executable, str(script), "model", "serve", agent],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=str(ROOT / "tests"),
    )
    assert proc.stdout is not None
    lines = []
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        line = proc.stdout.readline().decode()
        lines.append(line)
        if line.startswith("serving until Ctrl+C"):
            break
    proc.send_signal(signal.SIGINT)
    out = proc.communicate(timeout=60)[0].decode()
    assert "removed 1 model container" in out and "LEFT []" in out, "".join(lines) + out


def test_SRV_010_keep_reuse_ps_stop(fake: FakeRuntime, capsys: pytest.CaptureFixture[str]) -> None:
    spec = serving.parse_serve(custom(keep=True), "fake")
    first = serving.ensure(spec, say=quiet)
    assert serving.cleanup(say=quiet) == 0 and len(fake.containers) == 2  # kept
    again = serving.ensure(spec, say=quiet)  # a later process reuses it
    assert not again.owned and again.port == first.port and len(fake.runs()) == 1
    assert main(["model", "ps"]) == 0
    out = capsys.readouterr().out
    assert (
        spec.key in out and "custom" in out and f"127.0.0.1:{first.port}/v1" in out and "yes" in out
    )
    assert main(["model", "stop"]) == 2
    assert main(["model", "stop", spec.key[:6]]) == 0
    assert f"stopped {spec.key}" in capsys.readouterr().out and not fake.containers
    serving.ensure(serving.parse_serve(custom(keep=True), "fake"), say=quiet)
    assert main(["model", "stop", "--all"]) == 0 and not fake.containers


# --------------------------------------------------------------------------- SRV-011..015


def test_SRV_011_cache_volume_and_prune_cache(
    fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(serving, "HTTP", FakeHttp())
    serving.ensure(serving.parse_serve({"engine": "ollama", "gpus": "none"}, "m"), say=quiet)
    assert "agentplaykit-models:/root/.ollama" in fake.runs()[0]
    serving.ensure(
        serving.parse_serve({"engine": "llamacpp", "gpus": "none", "cache": "mine"}, "m"), say=quiet
    )
    assert "mine:/root/.cache/llama.cpp" in fake.runs()[1]
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert main(["model", "prune", "--cache"]) == 0
    assert "kept the model cache" in capsys.readouterr().out and fake.volumes
    assert main(["model", "prune", "--cache"]) == 0
    out = capsys.readouterr().out
    assert "removed the model cache agentplaykit-models, freeing 4.7 GB" in out
    assert not fake.volumes


def test_SRV_012_gpus(fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(serving, "HTTP", FakeHttp(models=["m"]))
    said: List[str] = []
    serving.ensure(serving.parse_serve({"engine": "llamacpp"}, "m"), say=said.append)
    assert "--gpus" not in fake.runs()[0] and any("on the CPU" in m for m in said)
    serving.cleanup(say=quiet)
    fake.gpus = True
    monkeypatch.setattr(serving, "gpu_names", lambda: ["NVIDIA L4", "NVIDIA L4"])
    said.clear()
    serving.ensure(serving.parse_serve({"engine": "llamacpp"}, "m"), say=said.append)
    assert fake.runs()[-1][fake.runs()[-1].index("--gpus") + 1] == "all"
    assert any("using all GPUs (NVIDIA L4, NVIDIA L4)" in m for m in said)
    serving.cleanup(say=quiet)
    server = serving.ensure(
        serving.parse_serve({"engine": "llamacpp", "gpus": [1]}, "m"), say=quiet
    )
    assert '"device=1"' in fake.runs()[-1] and server.info["gpus"] == ["NVIDIA L4"]
    serving.cleanup(say=quiet)
    fake.gpus = False
    for serve in ({"engine": "llamacpp", "gpus": "all"}, {"engine": "vllm"}):
        with pytest.raises(serving.ServingError) as info:
            serving.ensure(serving.parse_serve(serve, "m"), say=quiet)
        assert (
            info.value.code == "environment.no_gpu" and "NVIDIA Container Toolkit" in info.value.fix
        )
    assert (
        serving.serve_problems({"engine": "vllm", "gpus": "none"}, "m")[0][1] == "vLLM needs a GPU"
    )
    monkeypatch.setattr(serving, "PLATFORM", "darwin")
    said.clear()
    serving.ensure(serving.parse_serve({"engine": "llamacpp"}, "m"), say=said.append)
    assert any("install Ollama natively" in m for m in said)


def test_SRV_013_memory_cap_and_out_of_memory(fake: FakeRuntime) -> None:
    serving.ensure(serving.parse_serve(custom(memory="512m"), "fake"), say=quiet)
    run = fake.runs()[0]
    assert run[run.index("--memory") + 1] == "512m"
    serving.cleanup(say=quiet)
    assert serving.serve_problems({"engine": "ollama", "memory": "lots"}, "m")[0][0] == "memory"
    fake.oom = True
    fake.engine_runs = False
    with pytest.raises(serving.ServingError) as info:
        serving.ensure(serving.parse_serve(custom(memory="512m"), "fake"), say=quiet)
    assert info.value.code == "serving.out_of_memory"
    assert "lack of memory" in str(info.value) and "smaller model" in info.value.fix


def test_SRV_014_network_only_while_downloading(
    fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    serving.ensure(serving.parse_serve(custom(), "fake"), say=quiet)
    name = fake.runs()[0][fake.runs()[0].index("--name") + 1]
    connect = ["network", "connect", "bridge", name]
    disconnect = ["network", "disconnect", "bridge", name]
    assert fake.calls.index(connect) < fake.calls.index(disconnect)
    assert fake.containers[name]["networks"] == {name}  # only the internal network is left
    assert fake.runs()[0][fake.runs()[0].index("--network") + 1] == name
    assert any(c[:3] == ["network", "create", "--internal"] for c in fake.calls)
    serving.cleanup(say=quiet)
    fake.calls.clear()
    serving.ensure(serving.parse_serve(custom(network="on"), "fake"), say=quiet)
    assert not any(c[:2] == ["network", "disconnect"] for c in fake.calls)
    serving.cleanup(say=quiet)
    fake.calls.clear()
    monkeypatch.setattr(serving, "HTTP", FakeHttp(models=[]))
    with pytest.raises(serving.ServingError, match="not in the model cache"):
        serving.ensure(
            serving.parse_serve({"engine": "ollama", "gpus": "none", "network": "off"}, "m"),
            say=quiet,
        )
    assert not any(c[:3] == ["network", "connect", "bridge"] for c in fake.calls)


def test_SRV_015_secrets_by_name_only(
    fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "hf_SECRETVALUE123"
    monkeypatch.setenv("HF_TOKEN", secret)
    assert serving.serve_problems({"engine": "vllm", "env_from": ["HF TOKEN"]}, "m")
    text = scenario(custom(env_from=["HF_TOKEN"]), tmp=tmp_path)
    result = run_scenario(load_scenario_text(text))
    run = fake.runs()[0]
    assert run[run.index("HF_TOKEN") - 1] == "-e" and not any(secret in c for c in run)
    assert secret not in result.log_path.read_text(encoding="utf-8")
    assert main(["model", "ps"]) == 0
    assert all(secret not in " ".join(c) for c in fake.calls)


# --------------------------------------------------------------------------- SRV-016..018


def test_SRV_016_serving_recorded_in_run_start_and_submissions(
    fake: FakeRuntime, tmp_path: Path
) -> None:
    from agentplaykit import bench

    text = scenario(custom(), tmp=tmp_path)
    result = run_scenario(load_scenario_text(text))
    start = events(result.log_path)[0]
    info = start["agents"][0]["serving"]
    assert info["engine"] == "custom" and info["image"] == "python:3.12-slim"
    assert info["digest"] == "sha256:abc123" and info["model"] == "fake" and info["gpus"] == []
    assert info["key"] == serving.parse_serve(custom(), "fake").key
    assert "serving" not in start["agents"][1]
    assert validate_log(result.log_path) == []
    folder = tmp_path
    tasks = [{"role": "x", "runs": [{"log": result.log_path.name}]}]
    served = bench._served(folder, tasks)
    assert served == [{k: v for k, v in info.items() if k != "start_s"}]
    sub_schema = json.loads(
        (ROOT / "specs" / "schemas" / "submission.schema.json").read_text(encoding="utf-8")
    )
    assert "serving" in sub_schema["properties"]["agent"]["properties"]
    js = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    assert "Served by AgentPlay" in js and '"Engine", "Image"' in js


def test_SRV_017_served_models_cost_nothing_and_start_time_once(
    fake: FakeRuntime, tmp_path: Path
) -> None:
    text = scenario(custom(), tmp=tmp_path)
    first = run_scenario(load_scenario_text(text))
    end = events(first.log_path)[-1]
    assert end["total_cost_usd"] == 0
    assert ChatApiAgent({"model": "m", "serve": {"engine": "ollama"}}).local
    second = run_scenario(load_scenario_text(text))
    a = events(first.log_path)[0]["agents"][0]["serving"]["start_s"]
    b = events(second.log_path)[0]["agents"][0]["serving"]["start_s"]
    assert a == b  # recorded once, for the container


def test_SRV_018_server_log_kept_on_failure(fake: FakeRuntime, tmp_path: Path) -> None:
    fake.engine_runs = False
    fake.log = b"START\n" + b"x" * 3_000_000 + b"\nEND\n"
    text = scenario(custom(), tmp=tmp_path)
    with pytest.raises(serving.ServingError):
        run_scenario(load_scenario_text(text))
    log = tmp_path / "served-files" / "serving" / "custom.log"
    data = log.read_text(encoding="utf-8")
    assert data.startswith("START") and data.rstrip().endswith("END")
    assert len(data.encode()) <= 1_000_000


# --------------------------------------------------------------------------- SRV-019..021


def test_SRV_019_model_serve_prints_base_url(
    fake: FakeRuntime, capsys: pytest.CaptureFixture[str]
) -> None:
    agent = json.dumps({"use": "chat_api", "config": {"model": "fake", "serve": custom()}})
    assert main(["model", "serve", agent, "--seconds", "0.1"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"base_url: http://127\.0\.0\.1:\d+/v1", out)
    assert "removed 1 model container" in out and not fake.containers
    assert main(["model", "serve", "{use: chat_api, config: {model: m}}"]) == 2


def test_SRV_020_guide() -> None:
    guide = (ROOT / "docs" / "guides" / "model-containers.md").read_text(encoding="utf-8")
    for engine in ("engine: ollama", "engine: vllm", "engine: llamacpp", "engine: custom"):
        assert engine in guide
    for words in ("gpus:", "memory:", "cache", "--runs", "experiment", "bench run",
                  "model serve", "model ps", "model stop", "model prune",
                  "too large", "no GPU"):  # fmt: skip
        assert words in guide, words
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "guides/model-containers.md" in nav


def test_SRV_021_ci_serves_a_real_ollama() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    sandbox = ci[ci.index("\n  sandbox:") : ci.index("\n  pip-install:")]
    assert "tests/conformance/test_serving.py" in sandbox
    assert "engine: ollama" in sandbox and "agentplaykit play" in sandbox
    assert "label=agentplaykit=model" in sandbox  # nothing is left afterwards


# --------------------------------------------------------------------------- real containers


@docker
def test_SRV_014_real_container_has_no_internet_after_ready(tmp_path: Path) -> None:
    serving._SERVERS.clear()
    runtime = find_runtime("auto")
    spec = serving.parse_serve(custom(), "fake")
    try:
        server = serving.ensure(spec, say=quiet)
        probe = "import urllib.request; urllib.request.urlopen('http://1.1.1.1', timeout=5)"
        done = runtime(["exec", server.name, "python3", "-c", probe], timeout=60)
        assert done.returncode != 0  # cut off
        agent = ChatApiAgent({"model": "fake", "serve": custom()})
        agent.attach(server)
        assert (
            agent.act({"observation": {}, "actions": [7], "agent_id": "x", "step": 0})["action"]
            == 7
        )
    finally:
        serving.cleanup(say=quiet)
    left = runtime(["ps", "-aq", "--filter", "label=agentplaykit=model"], timeout=30)
    assert not left.stdout.strip()


@docker
def test_SRV_008_real_experiment_workers_share_one_container(tmp_path: Path) -> None:
    serving._SERVERS.clear()
    runtime = find_runtime("auto")
    path = tmp_path / "s.yaml"
    path.write_text(scenario(custom(), tmp=tmp_path))
    exp = tmp_path / "exp.yaml"
    exp.write_text(
        yaml.safe_dump(
            {"agentplay": 1, "experiment": "shared", "scenarios": ["s.yaml"], "seeds": 4}
        )
    )
    code = main(["experiment", "run", str(exp), "--workers", "2", "--out", str(tmp_path / "out")])
    serving.cleanup(say=quiet)
    assert code == 0
    logs = sorted((tmp_path / "out").rglob("*.jsonl"))
    keys = {events(p)[0]["agents"][0]["serving"]["key"] for p in logs if p.name != "manifest.jsonl"}
    assert len(keys) == 1
    left = runtime(["ps", "-aq", "--filter", "label=agentplaykit=model"], timeout=30)
    assert not left.stdout.strip()
