# SPDX-License-Identifier: MIT
"""SPEC-034: worlds over HTTP.

Most tests serve AgentPlay's own worlds with `envs/http_server.py` on loopback, sometimes with a
planted fault, and play them through the `http` world.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
import yaml

from agentplaykit.cli.main import main
from agentplaykit.core.errors import CATALOG
from agentplaykit.core.log import validate_log
from agentplaykit.envs import http_world
from agentplaykit.envs.container import Result
from agentplaykit.envs.http_check import check_server
from agentplaykit.envs.http_server import WorldServer, make_server, serve_class, start_in_thread
from agentplaykit.envs.http_world import Client, HttpWorld, WorldServerError, config_problems
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


class Faulty(WorldServer):
    """Tic-tac-toe with one planted fault, and a record of every request."""

    def __init__(self, fault: str = "", **kw: Any) -> None:
        super().__init__(lambda c: TicTacToe(c), name="tic-tac-toe", version="1", **kw)
        self.fault = fault
        self.bodies: List[Tuple[str, str, Any]] = []
        self.steps = 0

    def handle(self, method: str, path: str, body: Any) -> Tuple[int, Dict[str, Any]]:
        self.bodies.append((method, path, body))
        f = self.fault
        if f == "protocol2" and path == "/agentplay":
            return 200, {"protocol": 2, "name": "x", "version": "1"}
        if f == "slow" and "/observe" in path:
            time.sleep(1.0)
        status, answer = super().handle(method, path, body)
        if f == "bad_schema" and path == "/sessions":
            answer["state"]["to_act"] = "x"
        if f == "oversize" and "/observe" in path:
            answer["observation"]["padding"] = "x" * 3000
        if f == "http500" and path.endswith("/step"):
            return 500, {"error": "boom in the world"}
        if f == "die_after_2" and path.endswith("/step"):
            self.steps += 1
            if self.steps > 2:
                return 500, {"error": "the world crashed"}
        return status, answer


class Planted(WorldServer):
    """Faults that `agentplaykit test` must catch (HTW-020)."""

    def __init__(self, fault: str) -> None:
        super().__init__(lambda c: TicTacToe(c), name="tic-tac-toe", version="1")
        self.fault = fault
        self.calls = 0

    def handle(self, method: str, path: str, body: Any) -> Tuple[int, Dict[str, Any]]:
        if self.fault == "shared" and path.startswith("/sessions/"):  # every id is one game
            first = next(iter(self.sessions), None)
            if first is not None:
                path = "/sessions/" + first + path[len("/sessions/") + 12 :]
        if self.fault == "illegal_ok" and path.endswith("/step"):
            status, answer = super().handle(method, path, body)
            answer["result"]["ok"] = True
            answer["result"]["error"] = None
            return status, answer
        if self.fault == "stale_ok" and path.endswith("/step") and isinstance(body, dict):
            session = self.sessions.get(path.split("/")[2])
            if session is not None:
                body = {**body, "turn": session.turn}
        status, answer = super().handle(method, path, body)
        if self.fault == "random" and path == "/sessions":
            self.calls += 1
            answer["describe"]["rules"] = f"call {self.calls}"
            sid = answer["session"]
            if self.calls % 2:
                self.sessions[sid].world.step("x", 4)
                self.sessions[sid].turn += 1
                answer["state"] = self.sessions[sid].state()
        if self.fault == "observe_moves" and "/observe" in path and status == 200:
            self.calls += 1
            answer["observation"]["seen"] = self.calls
        return status, answer


def serve(world: WorldServer) -> Iterator[str]:
    server = make_server(world)
    url = start_in_thread(server)
    try:
        yield url
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def ttt() -> Iterator[str]:
    yield from serve(Faulty())


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(http_world.SHARED_ENV, raising=False)
    monkeypatch.setattr(http_world, "SAY", lambda m: None)
    yield
    http_world.stop_all()


def scenario(tmp: Path, world_config: Dict[str, Any], **extra: Any) -> Path:
    doc = {
        "agentplay": 1,
        "name": "h",
        "world": {"use": "http", "config": world_config},
        "log": {"path": str(tmp / "h.jsonl")},
        "agents": [{"id": "x", "use": "scripted/random"}, {"id": "o", "use": "scripted/minimax"}],
        **extra,
    }
    path = tmp / "h.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


def play(path: Path, seed: Optional[int] = None) -> Any:
    sc = load_scenario(path)
    if seed is not None:
        sc.seed = seed
    return run_scenario(sc)


def events(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def starter(tmp: Path, *, delay: float = 0.0, fail: bool = False) -> Path:
    """The `new world --http` server, written to `tmp`, optionally slow or broken."""
    from agentplaykit.scaffold import HTTP_SERVER

    text = HTTP_SERVER.replace("__NAME__", "race")
    if delay:
        text = text.replace(
            'if __name__ == "__main__":',
            f'if __name__ == "__main__":\n    import time; time.sleep({delay})',
        )
    if fail:
        text = text.replace(
            'if __name__ == "__main__":',
            'if __name__ == "__main__":\n    print("cannot open the map file"); raise SystemExit(3)',
        )
    (tmp / "server.py").write_text(text, encoding="utf-8")
    return tmp / "server.py"


def race(tmp: Path, **world: Any) -> Path:
    doc = {
        "agentplay": 1,
        "name": "race",
        "world": {
            "use": "http",
            "config": {"start": ["python", "server.py"], "files": ["server.py"], **world},
        },
        "log": {"path": str(tmp / "race.jsonl")},
        "agents": [{"id": "a", "use": "scripted/random"}, {"id": "b", "use": "scripted/random"}],
    }
    path = tmp / "race.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- HTW-001..006


def test_HTW_001_every_request(ttt: str) -> None:
    client = Client(ttt, {})
    hello = client.request("GET", "/agentplay")
    http_world.validate("handshake", hello, "GET /agentplay")
    s = client.request("POST", "/sessions", {"seed": 1, "config": {}})
    http_world.validate("session", s, "POST /sessions")
    assert s["agents"] == ["x", "o"] and s["state"] == {
        "turn": 0, "done": False, "to_act": ["x"], "outcome": None
    }  # fmt: skip
    sid = s["session"]
    view = client.request("GET", f"/sessions/{sid}/observe?agent=x")
    http_world.validate("observe", view, "observe")
    assert view["actions"] == list(range(9))
    step = client.request("POST", f"/sessions/{sid}/step", {"agent": "x", "action": 4, "turn": 0})
    http_world.validate("step", step, "step")
    assert step["result"]["ok"] and step["state"]["turn"] == 1 and step["state"]["to_act"] == ["o"]
    out = client.request("POST", f"/sessions/{sid}/forfeit", {"agent": "o"})
    http_world.validate("forfeit", out, "forfeit")
    assert out["outcome"]["winners"] == ["x"]
    assert client.request("DELETE", f"/sessions/{sid}") == {}
    for name in ("specs/schemas", "src/agentplaykit/schemas"):
        assert (ROOT / name / "world-protocol.schema.json").read_text(encoding="utf-8") == (
            ROOT / "specs" / "schemas" / "world-protocol.schema.json"
        ).read_text(encoding="utf-8")


def test_HTW_002_other_protocol_refused() -> None:
    for url in serve(Faulty("protocol2")):
        with pytest.raises(WorldServerError) as info:
            Client(url, {}).handshake()
        assert info.value.code == "world.protocol"
        assert "protocol 2" in info.value.what and "protocol 1" in info.value.what


def test_HTW_003_answers_checked_against_the_schema(tmp_path: Path) -> None:
    for url in serve(Faulty("bad_schema")):
        result = play(scenario(tmp_path, {"url": url}))
        assert result.reason == "world_error"
        x = result.explanation or {}
        assert x["code"] == "world.protocol"
        assert "POST /sessions" in x["what"] and "state.to_act" in x["what"]


def test_HTW_004_illegal_and_stale_steps(ttt: str) -> None:
    client = Client(ttt, {})
    sid = client.request("POST", "/sessions", {"seed": 0, "config": {}})["session"]
    path = f"/sessions/{sid}/step"
    client.request("POST", path, {"agent": "x", "action": 4, "turn": 0})
    bad = client.request("POST", path, {"agent": "o", "action": 4, "turn": 1})  # taken cell
    assert not bad["result"]["ok"] and "taken" in bad["result"]["error"]
    again = client.request("POST", path, {"agent": "x", "action": 0, "turn": 0})  # a repeat
    assert not again["result"]["ok"] and "stale" in again["result"]["error"]
    assert again["state"]["turn"] == 1 and again["state"]["to_act"] == ["o"]


def test_HTW_005_spec_001_through_the_protocol(ttt: str) -> None:
    checks = check_server(ttt, {}, seeds=2)
    assert checks and all(c.ok for c in checks), [str(c) for c in checks]


def test_HTW_006_size_and_time_caps(tmp_path: Path) -> None:
    for url in serve(Faulty("oversize")):
        result = play(scenario(tmp_path, {"url": url, "max_response_kb": 2}))
        x = events(result.log_path)[-1]["explanation"]
        assert x["code"] == "world.protocol" and "larger than 2 KB" in x["what"]
    for url in serve(Faulty("slow")):
        result = play(scenario(tmp_path, {"url": url, "timeout_s": 0.3}))
        x = events(result.log_path)[-1]["explanation"]
        assert x["code"] == "world.unreachable" and "did not answer" in x["what"]


# --------------------------------------------------------------------------- HTW-007..010


def test_HTW_007_check_offline(tmp_path: Path) -> None:
    path = scenario(tmp_path, {"url": "http://127.0.0.1:1", "config": {"size": 3}})
    assert check_scenario(path) == []  # nothing listens on port 1: check never asked it
    path = scenario(
        tmp_path, {"url": "http://127.0.0.1:1", "start": ["node", "x.js"], "timout_s": 3}
    )
    problems = [str(p) for p in check_scenario(path)]
    assert any("exactly one of url, start and image" in p for p in problems)
    assert any(
        'unknown field "timout_s"' in p and 'did you mean "timeout_s"' in p for p in problems
    )
    assert config_problems({"image": "me/world:latest"})[0][0] == "image"
    assert any(
        p[0] == "files" for p in config_problems({"start": ["x"], "files": ["nope.js"]}, tmp_path)
    )


def test_HTW_008_same_run_as_the_python_world(ttt: str, tmp_path: Path) -> None:
    def trace(path: Path) -> List[Any]:
        out = []
        for e in events(path):
            if e["type"] in ("observation", "action", "step_result"):
                out.append({k: v for k, v in e.items() if k not in ("seq", "ts", "latency_ms")})
            if e["type"] == "run_end":
                out.append({k: e.get(k) for k in ("reason", "outcome", "steps")})
        return out

    for seed in range(3):
        over_dir, direct_dir = tmp_path / f"o{seed}", tmp_path / f"d{seed}"
        over_dir.mkdir()
        direct_dir.mkdir()
        over = play(scenario(over_dir, {"url": ttt}), seed)
        doc = yaml.safe_load(scenario(direct_dir, {}).read_text(encoding="utf-8"))
        doc["world"] = {"use": "tic-tac-toe"}
        (direct_dir / "h.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
        direct = play(direct_dir / "h.yaml", seed)
        assert trace(over.log_path) == trace(direct.log_path)


def test_HTW_009_server_failures_end_as_world_error(tmp_path: Path) -> None:
    for url in serve(Faulty("die_after_2")):
        result = play(scenario(tmp_path, {"url": url}))
        evs = events(result.log_path)
        end = evs[-1]
        assert end["reason"] == "world_error" and end["explanation"]["code"] == "world.protocol"
        assert "the world crashed" in end["explanation"]["what"]
        assert not any(e["type"] == "forfeit" for e in evs)  # not counted against an agent
    for url in serve(Faulty("http500")):
        end = events(play(scenario(tmp_path, {"url": url})).log_path)[-1]
        assert (
            "HTTP 500" in end["explanation"]["what"]
            and "boom in the world" in end["explanation"]["what"]
        )
    assert {"world.unreachable", "world.protocol"} <= set(CATALOG)


def test_HTW_010_sessions_deleted(tmp_path: Path) -> None:
    world = Faulty()
    for url in serve(world):
        play(scenario(tmp_path, {"url": url}))
        assert world.sessions == {}
        assert any(m == "DELETE" for m, _, _ in world.bodies)
    world = Faulty("die_after_2")
    for url in serve(world):
        play(scenario(tmp_path, {"url": url}))
        assert world.sessions == {}  # after an error too

    world = Faulty()
    for url in serve(world):
        env = HttpWorld({"url": url})
        env.start_server()
        env.reset(0)
        assert len(world.sessions) == 1
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt:
            env.close()  # the runner closes the world in `finally`, also on Ctrl+C
        assert world.sessions == {}


# --------------------------------------------------------------------------- HTW-011..014


def test_HTW_011_start_and_stop(tmp_path: Path) -> None:
    starter(tmp_path)
    result = play(race(tmp_path))
    assert events(result.log_path)[-1]["reason"] == "finished"
    procs = [s.proc for s in http_world._STARTED.values()]
    assert len(procs) == 1 and procs[0] is not None and procs[0].poll() is None
    assert http_world.stop_all() == 1 and procs[0].poll() is not None
    # a server that fails: its output is kept next to the run log
    broken = tmp_path / "broken"
    broken.mkdir()
    starter(broken, fail=True)
    with pytest.raises(WorldServerError) as info:
        play(race(broken))
    assert info.value.code == "world.unreachable"
    log = broken / "race-files" / "world-server.log"
    assert "cannot open the map file" in log.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX here; Windows uses taskkill")
def test_HTW_011_stops_the_servers_children(tmp_path: Path) -> None:
    starter(tmp_path)
    child = tmp_path / "child.pid"
    text = (
        (tmp_path / "server.py")
        .read_text(encoding="utf-8")
        .replace(
            'if __name__ == "__main__":',
            'if __name__ == "__main__":\n    import subprocess, sys\n'
            f'    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])\n'
            f'    open({str(child)!r}, "w").write(str(p.pid))',
        )
    )
    (tmp_path / "server.py").write_text(text, encoding="utf-8")
    play(race(tmp_path))
    pid = int(child.read_text())
    http_world.stop_all()
    time.sleep(0.5)
    status = Path(f"/proc/{pid}/status")
    if status.exists():  # gone, or a zombie waiting for init to reap it
        assert "State:\tZ" in status.read_text()


class FakeRuntime:
    """Answers the container calls of HTW-012 and serves tic-tac-toe on the relay's port."""

    name = "docker"

    def __init__(self) -> None:
        self.calls: List[List[str]] = []
        self.servers: List[Any] = []

    def running(self) -> Tuple[bool, str]:
        return True, "27"

    def __call__(self, args: List[str], *, input: Any = None, timeout: Any = None) -> Result:  # noqa: A002
        a = list(args)
        self.calls.append(a)
        if a[0] == "run" and "-p" in a:
            port = int(a[a.index("-p") + 1].split(":")[1])
            server = serve_class(TicTacToe, port=port)
            start_in_thread(server)
            self.servers.append(server)
        if a[:2] == ["image", "inspect"] and "-f" in a:
            return Result(0, b'["me/world@sha256:feed"]', b"")
        if a[0] == "inspect":
            return Result(0, b"true", b"")
        return Result(0, b"", b"")

    def close(self) -> None:
        for s in self.servers:
            s.shutdown()
            s.server_close()


def test_HTW_012_container_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRuntime()
    monkeypatch.setattr(http_world, "_runtime", lambda: fake)
    try:
        result = play(scenario(tmp_path, {"image": "me/world:2.1.0", "port": 9000}))
        assert events(result.log_path)[-1]["reason"] == "finished"
        runs = [c for c in fake.calls if c[0] == "run"]
        server, relay = runs
        assert "--privileged" not in server + relay
        assert not any(v in ("-v", "--volume", "--mount") for v in server + relay)
        assert "agentplaykit=world" in server and "agentplaykit=world" in relay
        assert relay[relay.index("-p") + 1].startswith("127.0.0.1:")
        assert relay[-1] == "TCP:world:9000" and "-p" not in server
        net = server[server.index("--network") + 1]
        assert next(c for c in fake.calls if c[:2] == ["network", "create"])[:3] == [
            "network",
            "create",
            "--internal",
        ]
        assert net.startswith("agentplaykit-world-")
        world = events(result.log_path)[0]["world"]
        assert (
            world["server"]["image"] == "me/world:2.1.0"
            and world["server"]["digest"] == "sha256:feed"
        )
        http_world.stop_all()
        assert any(c[:2] == ["rm", "-f"] for c in fake.calls)
    finally:
        fake.close()
    from agentplaykit.envs.container import Runtime

    seen: List[List[str]] = []

    class Probe(Runtime):
        def __call__(self, args: Any, **kw: Any) -> Result:  # type: ignore[override]
            seen.append(list(args))
            return Result(0, b"", b"")

    Probe("docker").leftovers()
    assert ["ps", "-aq", "--filter", "label=agentplaykit=world"] in seen  # doctor, sandbox prune


def test_HTW_013_one_server_and_max_sessions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    starter(tmp_path)
    for seed in range(3):
        play(race(tmp_path), seed)
    assert len(http_world._STARTED) == 1  # one server for every run in this process
    assert http_world.SHARED_ENV in os.environ  # and the workers inherit its url
    http_world.stop_all()
    world = Faulty(max_sessions=1)
    for url in serve(world):
        path = scenario(tmp_path, {"url": url})
        exp = tmp_path / "e.yaml"
        exp.write_text(
            yaml.safe_dump(
                {"agentplay": 1, "experiment": "e", "scenarios": [path.name], "seeds": 2}
            ),
            encoding="utf-8",
        )
        code = main(
            ["experiment", "run", str(exp), "--workers", "3", "--out", str(tmp_path / "out")]
        )
        out = capsys.readouterr()
        assert code == 0
        assert "at most 1 sessions at once; --workers lowered from 3 to 1" in out.out + out.err


def test_HTW_014_waiting_is_not_timed(tmp_path: Path) -> None:
    starter(tmp_path, delay=1.5)
    path = race(tmp_path)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["limits"] = {"max_seconds": 1}
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert events(play(path).log_path)[-1]["reason"] == "finished"


# --------------------------------------------------------------------------- HTW-015..018


def test_HTW_015_remote_worlds_and_untrusted_text(tmp_path: Path) -> None:
    assert (
        config_problems({"url": "https://sim.example.com"})[0][2]
        == "a remote world needs allow_remote: true"
    )
    assert config_problems({"url": "https://sim.example.com", "allow_remote": True}) == []
    plain = config_problems({"url": "http://sim.example.com", "allow_remote": True})
    assert plain and "allow_insecure_http" in plain[0][2]
    assert (
        config_problems(
            {"url": "http://sim.example.com", "allow_remote": True, "allow_insecure_http": True}
        )
        == []
    )
    from agentplaykit.viewer import render

    page = render("t", {"log": {"note": "<script>alert(1)</script>"}})
    assert "<script>alert(1)" not in page
    js = (ROOT / "src" / "agentplaykit" / "viewer" / "assets" / "viewer.js").read_text(
        encoding="utf-8"
    )
    assert "innerHTML" not in js  # world text is always set as text


def test_HTW_016_only_seed_config_agents_and_actions_are_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "tok-SECRET-123"
    monkeypatch.setenv("WORLD_TOKEN", secret)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-never-travel")
    seen_headers: List[Dict[str, str]] = []
    world = Faulty()
    for url in serve(world):

        def spy(
            self: Client, method: str, path: str, body: Any = None, _orig: Any = Client.request
        ) -> Any:
            seen_headers.append({"auth": f"Bearer {self.token}" if self.token else ""})
            return _orig(self, method, path, body)

        monkeypatch.setattr(http_world.Client, "request", spy)
        result = play(
            scenario(tmp_path, {"url": url, "token_env": "WORLD_TOKEN", "config": {"k": 1}})
        )
        keys = set()
        for _, _, body in world.bodies:
            if isinstance(body, dict):
                keys |= set(body)
        assert keys <= {"seed", "config", "agents", "agent", "action", "turn"}
        sent = json.dumps(world.bodies)
        assert "sk-should-never-travel" not in sent and secret not in sent
        assert all(h["auth"] == f"Bearer {secret}" for h in seen_headers)
        assert secret not in result.log_path.read_text(encoding="utf-8")


def test_HTW_017_run_start_records_the_server(tmp_path: Path) -> None:
    starter(tmp_path)
    result = play(race(tmp_path))
    world = events(result.log_path)[0]["world"]
    assert world["kind"] == "http" and world["name"] == "race"
    server = world["server"]
    assert server["protocol"] == 1 and server["name"] == "race" and server["version"] == "1"
    assert server["start"] == ["python", "server.py"] and server["url"].startswith(
        "http://127.0.0.1:"
    )
    import hashlib

    assert world["files"] == {
        "server.py": hashlib.sha256((tmp_path / "server.py").read_bytes()).hexdigest()
    }
    assert validate_log(result.log_path) == []


def test_HTW_018_suites_refuse_a_bare_url(tmp_path: Path) -> None:
    from agentplaykit import bench

    suite = tmp_path / "suite"
    suite.mkdir()
    for name, cfg in (
        ("by-url", {"url": "http://127.0.0.1:8765"}),
        ("loose", {"start": ["node", "s.js"]}),
    ):
        (suite / f"{name}.yaml").write_text(
            yaml.safe_dump({"agentplay": 1, "name": name, "world": {"use": "http", "config": cfg},
                            "agents": [{"id": "x", "use": "scripted/random"}, {"id": "o", "use": "scripted/random"}]}),
            encoding="utf-8",
        )  # fmt: skip
    (suite / "suite.yaml").write_text(
        yaml.safe_dump({
            "suite": "s", "version": "1.0.0", "description": "d",
            "tasks": [
                {"id": t, "scenario": f"{t}.yaml", "role": "x", "seeds": [1, 2],
                 "metric": "win_rate", "baseline": 0.0, "reference": 1.0}
                for t in ("by-url", "loose")
            ],
        }),
        encoding="utf-8",
    )  # fmt: skip
    with pytest.raises(bench.BenchError) as info:
        bench.load_suite(suite)
    text = " ".join(str(p) for p in info.value.problems)
    assert (
        "whose version a suite cannot check" in text and "not all listed inside the suite" in text
    )


# --------------------------------------------------------------------------- HTW-019..023


def test_HTW_019_world_serve(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["world", "serve", "tic-tac-toe", "--port", "0", "--seconds", "0.2"]) == 0
    assert "serving tic-tac-toe on http://127.0.0.1:" in capsys.readouterr().out
    assert (
        main(["world", "serve", "agentplaykit.envs.rps:RPS", "--port", "0", "--seconds", "0.1"])
        == 0
    )
    assert main(["world", "serve", "no.such:World", "--port", "0", "--seconds", "0.1"]) == 2


@pytest.mark.parametrize("fault", ["random", "illegal_ok", "stale_ok", "observe_moves", "shared"])
def test_HTW_020_test_catches_planted_faults(fault: str) -> None:
    for url in serve(Planted(fault)):
        checks = check_server(url, {}, seeds=2)
        assert any(not c.ok for c in checks), (fault, [str(c) for c in checks])


def test_HTW_020_test_command(ttt: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["test", ttt, "--seeds", "2"]) == 0
    out = capsys.readouterr().out
    assert "ok   HTW-002" in out and "ok   HTW-004" in out and "checks passed" in out


def test_HTW_021_starters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["new", "world", "race", "--http"]) == 0
    assert (tmp_path / "race" / "server.py").is_file()
    assert main(["test", str(tmp_path / "race" / "scenario.yaml"), "--seeds", "2"]) == 0
    assert main(["new", "agent", "a1", "--http"]) == 2
    capsys.readouterr()
    example = ROOT / "examples" / "http-world"
    assert (example / "server.js").is_file() and (example / "scenario.yaml").is_file()
    if NODE is None:
        pytest.skip("node is not installed")
    http_world.stop_all()
    assert main(["test", str(example / "scenario.yaml"), "--seeds", "2"]) == 0


def test_HTW_022_guide() -> None:
    guide = (ROOT / "docs" / "guides" / "http-worlds.md").read_text(encoding="utf-8")
    for words in ("GET /agentplay", "POST /sessions", "/observe", "/step", "/forfeit", "DELETE",
                  "Python", "JavaScript", "url:", "start:", "image:", "agentplaykit test",
                  "--workers", "max_sessions", "allow_remote", "token_env"):  # fmt: skip
        assert words in guide, words
    assert "guides/http-worlds.md" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")


def test_HTW_023_ci_runs_the_node_example() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = ci[ci.index("\n  test:") : ci.index("\n", ci.index("\n  test:") + 1) + 4000]
    assert "agentplaykit test examples/http-world/scenario.yaml" in job
    assert "agentplaykit play examples/http-world/scenario.yaml" in job
    assert "tests/conformance/test_http_world.py" in ci or "pytest" in job
