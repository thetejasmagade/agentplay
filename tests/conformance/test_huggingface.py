# SPDX-License-Identifier: MIT
"""SPEC-015 Hugging Face models (HFM-001..015), with CLI-016 and SEC-015.

The `transformers` agent is tested against fake `torch`, `transformers` and `huggingface_hub`
modules that record every call, so CI needs no network, model or GPU (HFM-015). A real tiny
model runs in tests/live/test_live_hf.py.
"""

from __future__ import annotations

import json
import sys
import types
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest

from agentplaykit.agents import hf_local
from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.hf_local import TransformersAgent
from agentplaykit.agents.prompting import build_prompt
from agentplaykit.cli.main import main
from agentplaykit.core import AgentError, ProviderError, run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.registry import Registry
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario

from .fakes import FakeServer, fixture, iter_lines

ROOT = Path(__file__).resolve().parents[2]
REQUEST: Dict[str, Any] = {
    "agent_id": "x",
    "step": 0,
    "observation": {"board": [None] * 9, "you": "x", "turn": "x"},
    "actions": list(range(9)),
    "rules": "Tic-tac-toe.",
    "inbox": [],
    "notes": [],
    "last_error": None,
    "limits": {},
}
MODEL = "org/tiny-chat"


# ---------------- fakes ----------------


class Encoding(dict):  # type: ignore[type-arg]
    """What a tokenizer returns: input ids with a shape, movable to a device."""

    class _Ids(list):  # type: ignore[type-arg]
        @property
        def shape(self) -> Tuple[int, int]:
            return (1, len(self[0]))

    def __init__(self, n: int) -> None:
        super().__init__(input_ids=Encoding._Ids([[7] * n]))
        self.device = "cpu"

    def to(self, device: str) -> Encoding:
        self.device = device
        return self


class FakeTokenizer:
    def __init__(self, world: FakeWorld) -> None:
        self.world = world
        self.chat_template = None if world.no_template else "{{ messages }}"
        self.eos_token_id = 2
        self.pad_token_id = None

    def apply_chat_template(
        self, messages: List[Dict[str, str]], tokenize: bool, add_generation_prompt: bool
    ) -> str:
        assert tokenize is False and add_generation_prompt is True
        if self.world.no_system_role and any(m["role"] == "system" for m in messages):
            raise ValueError("System role not supported")
        self.world.templated.append(messages)
        return "<chat>" + json.dumps(messages)

    def __call__(self, text: str, return_tensors: str) -> Encoding:
        assert return_tensors == "pt"
        return Encoding(len(text.split()))

    def decode(self, ids: List[int], skip_special_tokens: bool) -> str:
        assert skip_special_tokens is True
        return self.world.reply_text


class FakeModel:
    def __init__(self, world: FakeWorld) -> None:
        self.world = world
        self.device = "cpu"

    def to(self, device: str) -> FakeModel:
        self.device = device
        return self

    def eval(self) -> None:
        pass

    def generate(self, **kwargs: Any) -> List[List[int]]:
        if self.world.oom:
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        self.world.generated.append(kwargs)
        n = len(kwargs["input_ids"][0])
        return [[7] * n + [9] * self.world.output_tokens]


class FakeWorld:
    """Fake torch, transformers and huggingface_hub that share one record of calls."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.reply_text = '{"action": 4, "reasoning": "centre"}'
        self.output_tokens = 5
        self.no_template = False
        self.no_system_role = False
        self.oom = False
        self.cuda = False
        self.mps = False
        # repo id -> (commit, {filename: size})
        self.repos: Dict[str, Tuple[str, Dict[str, int]]] = {
            MODEL: (
                "abcdef1234567890",
                {
                    "config.json": 1_000,
                    "tokenizer.json": 2_000_000,
                    "model.safetensors": 270_000_000,
                    "modeling_x.py": 100,
                },
            ),
            "org/pickle-only": ("1111111111", {"config.json": 1, "pytorch_model.bin": 5_000}),
        }
        self.gated = {"meta-llama/Gated-Instruct"}
        self.cached: Dict[Tuple[str, str], Path] = {}
        self.downloads: List[Dict[str, Any]] = []
        self.tokenizer_loads: List[Dict[str, Any]] = []
        self.model_loads: List[Dict[str, Any]] = []
        self.templated: List[List[Dict[str, str]]] = []
        self.generated: List[Dict[str, Any]] = []
        self.seeds: List[int] = []
        self.torch = self._torch()
        self.transformers = self._transformers()
        self.hub = self._hub()

    def _torch(self) -> Any:
        world = self
        torch = types.ModuleType("torch")
        torch.float16, torch.bfloat16, torch.float32 = "float16", "bfloat16", "float32"  # type: ignore[attr-defined]
        torch.cuda = types.SimpleNamespace(  # type: ignore[attr-defined]
            is_available=lambda: world.cuda,
            is_bf16_supported=lambda: True,
            get_device_name=lambda i: "Tesla T4",
        )
        torch.backends = types.SimpleNamespace(  # type: ignore[attr-defined]
            mps=types.SimpleNamespace(is_available=lambda: world.mps)
        )
        torch.manual_seed = world.seeds.append  # type: ignore[attr-defined]

        @contextmanager
        def inference_mode() -> Iterator[None]:
            yield

        torch.inference_mode = inference_mode  # type: ignore[attr-defined]
        return torch

    def _transformers(self) -> Any:
        world = self
        mod = types.ModuleType("transformers")

        class AutoTokenizer:
            @staticmethod
            def from_pretrained(folder: str, **kwargs: Any) -> FakeTokenizer:
                world.tokenizer_loads.append({"folder": folder, **kwargs})
                return FakeTokenizer(world)

        class AutoModelForCausalLM:
            @staticmethod
            def from_pretrained(folder: str, **kwargs: Any) -> FakeModel:
                world.model_loads.append({"folder": folder, **kwargs})
                return FakeModel(world)

        mod.AutoTokenizer = AutoTokenizer  # type: ignore[attr-defined]
        mod.AutoModelForCausalLM = AutoModelForCausalLM  # type: ignore[attr-defined]
        return mod

    def _hub(self) -> Any:
        world = self
        hub = types.ModuleType("huggingface_hub")
        errors = types.SimpleNamespace(
            LocalEntryNotFoundError=type("LocalEntryNotFoundError", (Exception,), {}),
            GatedRepoError=type("GatedRepoError", (Exception,), {}),
            RepositoryNotFoundError=type("RepositoryNotFoundError", (Exception,), {}),
            RevisionNotFoundError=type("RevisionNotFoundError", (Exception,), {}),
        )
        hub.errors = errors  # type: ignore[attr-defined]

        def snapshot_download(
            repo: str,
            revision: str,
            allow_patterns: List[str],
            token: Optional[str],
            local_files_only: bool = False,
        ) -> str:
            if local_files_only:
                if (repo, revision) not in world.cached:
                    raise errors.LocalEntryNotFoundError(repo)
                return str(world.cached[(repo, revision)])
            commit, files = world.repos[repo]
            folder = world.tmp / "hub" / repo.replace("/", "--") / commit
            folder.mkdir(parents=True, exist_ok=True)
            got = [f for f in files if any(Path(f).match(p) for p in allow_patterns)]
            for name in got:
                (folder / name).write_text("x", encoding="utf-8")
            world.downloads.append(
                {"repo": repo, "revision": revision, "files": sorted(got), "token": token}
            )
            world.cached[(repo, revision)] = folder
            return str(folder)

        class HfApi:
            def model_info(
                self, repo: str, revision: str, files_metadata: bool, token: Optional[str]
            ) -> Any:
                assert files_metadata is True
                if repo in world.gated and not token:
                    raise errors.GatedRepoError(repo)
                if repo not in world.repos:
                    raise errors.RepositoryNotFoundError(repo)
                if revision not in ("main", world.repos[repo][0]):
                    raise errors.RevisionNotFoundError(revision)
                commit, files = world.repos[repo]
                siblings = [types.SimpleNamespace(rfilename=f, size=s) for f, s in files.items()]
                return types.SimpleNamespace(sha=commit, siblings=siblings)

        hub.snapshot_download = snapshot_download  # type: ignore[attr-defined]
        hub.HfApi = HfApi  # type: ignore[attr-defined]
        return hub


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeWorld]:
    w = FakeWorld(tmp_path)
    monkeypatch.setitem(sys.modules, "torch", w.torch)
    monkeypatch.setitem(sys.modules, "transformers", w.transformers)
    monkeypatch.setitem(sys.modules, "huggingface_hub", w.hub)
    monkeypatch.setattr(hf_local, "MIN_PYTHON", (3, 0))  # the fakes run on every Python
    monkeypatch.setattr(hf_local, "_LOADED", {})
    monkeypatch.setattr(hf_local, "_NOTICED", set())
    notices: List[str] = []
    monkeypatch.setattr(hf_local, "notice", notices.append)
    w.notices = notices  # type: ignore[attr-defined]
    monkeypatch.delenv("HF_TOKEN", raising=False)
    yield w


def agent(**config: Any) -> TransformersAgent:
    a = TransformersAgent({"model": MODEL, **config})
    a.reset(11, "x")
    return a


# ---------------- the huggingface preset (HFM-001..003) ----------------


def hf_preset(url: str, **config: Any) -> Any:
    registry = Registry(entry_points=lambda group: [])
    entry = registry.find("agent", "huggingface")
    assert entry is not None and entry.level == "builtin"
    return registry.load(entry)({"base_url": url, "retries": 0, **config})


def test_HFM_001_preset_is_hosted_and_needs_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentplaykit.agents.providers import PRESETS

    p = PRESETS["huggingface"]
    assert (p.base_url, p.api_key_env, p.hosted) == (
        "https://router.huggingface.co/v1",
        "HF_TOKEN",
        True,
    )
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="HF_TOKEN"):
        hf_preset("https://router.huggingface.co/v1", model="m")
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    a = hf_preset("http://127.0.0.1:9/v1", model="m")
    assert a.local is False  # never a free local endpoint, even through localhost (ADP-011)


def test_HFM_002_model_with_router_suffix_is_sent_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    body = fixture("openai_chat_text.json")
    body["model"] = "meta-llama/Llama-3.1-8B-Instruct"
    with FakeServer((200, {}, body)) as srv:
        a = hf_preset(f"{srv.url}/v1", model="meta-llama/Llama-3.1-8B-Instruct:fastest")
        reply = a.act(REQUEST)
    assert srv.requests[0]["json"]["model"] == "meta-llama/Llama-3.1-8B-Instruct:fastest"
    assert reply["meta"]["model"] == "meta-llama/Llama-3.1-8B-Instruct"
    assert reply["meta"]["provider"] == "huggingface"
    assert srv.requests[0]["headers"]["Authorization"] == "Bearer hf_test"


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (401, {"error": "Invalid credentials in Authorization header"}, "settings/tokens"),
        (403, {"error": "not allowed"}, "Inference Providers, and put it in HF_TOKEN"),
        (
            400,
            {
                "error": "The requested model 'x/y' is not supported by any provider you have enabled."
            },
            "run it on your machine with the transformers agent",
        ),
    ],
)
def test_HFM_003_router_errors_name_the_fix(
    status: int, body: Dict[str, Any], expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_secret_value")
    with FakeServer((status, {}, body)) as srv, pytest.raises(ProviderError) as info:
        hf_preset(f"{srv.url}/v1", model="x/y").act(REQUEST)
    assert expected in str(info.value)
    assert "hf_secret_value" not in str(info.value)


# ---------------- the transformers agent (HFM-004..009) ----------------


def test_HFM_004_missing_pieces_say_how_to_install(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)  # import torch now fails
    with pytest.raises(ConfigError, match="PyTorch") as info:
        agent()
    assert "pytorch.org" in info.value.fix and "pip install torch" in info.value.fix
    monkeypatch.setitem(sys.modules, "torch", world.torch)
    monkeypatch.setitem(sys.modules, "transformers", None)
    with pytest.raises(ConfigError, match="Hugging Face libraries") as info:
        agent()
    assert info.value.fix == 'pip install "agentplaykit[hf]"'
    monkeypatch.setattr(hf_local, "MIN_PYTHON", (99, 0))
    with pytest.raises(ConfigError, match="needs Python 99.0 or newer"):
        agent()


def test_HFM_004_extra_and_registry() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    extra = text.split("\nhf = [", 1)[1].split("]", 1)[0]
    assert "transformers" in extra and "huggingface_hub" in extra and "safetensors" in extra
    assert "torch" not in extra  # PyTorch is installed by the user for their computer
    assert all("python_version >= '3.9'" in line for line in extra.split(",") if '"' in line)
    reg = Registry(entry_points=lambda group: [])
    entry = reg.find("agent", "transformers")
    assert entry is not None and entry.target == "agentplaykit.agents.hf_local:TransformersAgent"


def test_HFM_005_config(world: FakeWorld) -> None:
    with pytest.raises(ConfigError, match='needs "model"'):
        TransformersAgent({})
    with pytest.raises(ConfigError, match='invalid device "tpu"'):
        agent(device="tpu")
    with pytest.raises(ConfigError, match='invalid dtype "int4"'):
        agent(dtype="int4")
    with pytest.raises(ConfigError, match="must be numbers"):
        agent(temperature="hot")
    a = agent(max_output_tokens=64)
    a.act(REQUEST)
    assert world.generated[-1]["max_new_tokens"] == 64
    assert world.model_loads[-1]["dtype"] == "float32"  # auto on cpu
    assert a.loaded.device == "cpu"


@pytest.mark.parametrize(
    "cuda,mps,device,dtype",
    [
        (True, False, "cuda", "bfloat16"),
        (False, True, "mps", "float16"),
        (False, False, "cpu", "float32"),
    ],
)
def test_HFM_005_auto_device_and_dtype(
    world: FakeWorld, cuda: bool, mps: bool, device: str, dtype: str
) -> None:
    world.cuda, world.mps = cuda, mps
    a = agent()
    assert a.loaded.device == device
    assert world.model_loads[-1]["dtype"] == dtype
    a.act(REQUEST)
    assert world.generated[-1]["input_ids"]  # the encoding was moved to the device


def test_HFM_006_same_prompt_through_the_chat_template(world: FakeWorld) -> None:
    agent().act(REQUEST)
    system, user = build_prompt(REQUEST)
    assert world.templated[-1] == [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def test_HFM_006_template_without_system_role_gets_it_in_the_user_turn(world: FakeWorld) -> None:
    world.no_system_role = True
    agent().act(REQUEST)
    system, user = build_prompt(REQUEST)
    assert world.templated[-1] == [{"role": "user", "content": f"{system}\n\n{user}"}]


def test_HFM_006_model_without_chat_template_is_rejected(world: FakeWorld) -> None:
    world.no_template = True
    with pytest.raises(ConfigError, match="no chat template") as info:
        agent()
    assert "-Instruct" in info.value.fix


def test_HFM_007_text_mode_and_unreadable_replies(world: FakeWorld) -> None:
    a = agent()
    reply = a.act(REQUEST)
    assert reply["action"] == 4 and reply["reasoning"] == "centre"
    assert reply["meta"]["mode"] == "text"
    assert a.capabilities()["tool_calls"] is False
    world.reply_text = "I think the corner is nice"
    with pytest.raises(AgentError):
        a.act(REQUEST)


def test_HFM_008_usage_cost_and_model_with_commit(world: FakeWorld) -> None:
    reply = agent().act(REQUEST)
    prompt_words = len(("<chat>" + json.dumps(world.templated[-1])).split())
    assert reply["usage"] == {"input_tokens": prompt_words, "output_tokens": 5, "cost_usd": 0.0}
    assert reply["meta"]["provider"] == "transformers"
    assert reply["meta"]["model"] == f"{MODEL}@abcdef12"


def test_HFM_008_local_folder_has_no_commit(world: FakeWorld, tmp_path: Path) -> None:
    folder = tmp_path / "my-model"
    folder.mkdir()
    (folder / "model.safetensors").write_text("x", encoding="utf-8")
    a = TransformersAgent({"model": str(folder)})
    assert a.act(REQUEST)["meta"]["model"] == str(folder)
    assert world.downloads == [] and world.model_loads[-1]["folder"] == str(folder)


def test_HFM_009_greedy_by_default_and_seeded_sampling(world: FakeWorld) -> None:
    a = agent()
    a.act(REQUEST)
    assert world.generated[-1]["do_sample"] is False and "temperature" not in world.generated[-1]
    assert world.seeds == []

    def seeds_of_a_run() -> List[int]:
        world.seeds.clear()
        b = agent(temperature=0.7)
        b.reset(11, "x")
        b.act(REQUEST)
        b.act(REQUEST)
        return list(world.seeds)

    first = seeds_of_a_run()
    assert first == [11, 12]  # the agent's seed plus the calls so far
    assert world.generated[-1]["do_sample"] is True and world.generated[-1]["temperature"] == 0.7
    assert seeds_of_a_run() == first  # a repeated run repeats


# ---------------- loading (HFM-010, HFM-011) ----------------

SCENARIO = """\
agentplay: 1
name: hf-local
seed: 3
world: {{use: tic-tac-toe}}
agents:
  - {{id: x, use: transformers, config: {{model: "{model}"}}}}
  - {{id: o, use: transformers, config: {{model: "{model}"}}}}
limits: {{max_steps: 30}}
log: {{path: runs/hf-local.jsonl}}
"""


def test_HFM_010_one_load_shared_by_agents_and_runs(world: FakeWorld, tmp_path: Path) -> None:
    from agentplaykit.evals.summary import run_many

    world.reply_text = "not json"  # every move is illegal, so games end fast by forfeit
    path = tmp_path / "s.yaml"
    path.write_text(SCENARIO.format(model=MODEL), encoding="utf-8")
    reg = Registry(entry_points=lambda group: [])
    run_many(load_scenario(path, registry=reg), 3, out_dir=tmp_path / "runs", registry=reg)
    assert len(world.model_loads) == 1 and len(world.tokenizer_loads) == 1
    assert len(world.downloads) == 1
    agent(device="cpu", dtype="float16")  # different settings: a second copy
    assert len(world.model_loads) == 2


def test_HFM_010_loaded_before_run_start_and_check_loads_nothing(
    world: FakeWorld, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(SCENARIO.format(model=MODEL), encoding="utf-8")
    reg = Registry(entry_points=lambda group: [])
    monkeypatch.setattr(hf_local, "load", lambda *a: pytest.fail("check must not load"))
    assert check_scenario(path, registry=reg) == []
    monkeypatch.undo()


def test_HFM_010_loading_time_is_not_play_time(world: FakeWorld, tmp_path: Path) -> None:
    order: List[str] = []
    real = hf_local.load

    def recording_load(config: Dict[str, Any], token: Optional[str]) -> Any:
        order.append("load")
        return real(config, token)

    hf_local.load = recording_load  # type: ignore[assignment]
    try:
        world.reply_text = "not json"
        x, o = agent(), agent()
        order.append("run")
        log = tmp_path / "r.jsonl"
        run_episode(TicTacToe(), {"x": x, "o": o}, seed=1, log_path=log)
    finally:
        hf_local.load = real  # type: ignore[assignment]
    assert order == ["load", "load", "run"]


def test_HFM_011_download_notice_once_with_size(world: FakeWorld) -> None:
    agent()
    notices: List[str] = world.notices  # type: ignore[attr-defined]
    assert notices == [
        f'note: downloading "{MODEL}" from the Hugging Face Hub (272 MB); '
        "this happens once, later runs use the copy on this computer"
    ]
    assert world.downloads[0]["files"] == ["config.json", "model.safetensors", "tokenizer.json"]
    hf_local._LOADED.clear()
    agent()  # already on this computer: no notice, no download
    assert len(notices) == 1 and len(world.downloads) == 1


def test_HFM_011_errors_name_the_fix(world: FakeWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="is gated") as info:
        agent(model="meta-llama/Gated-Instruct")
    assert "accept its license" in info.value.fix and "HF_TOKEN" in info.value.fix
    with pytest.raises(ConfigError, match='no model "org/typo"') as info:
        agent(model="org/typo")
    assert "copy the exact id" in info.value.fix
    with pytest.raises(ConfigError, match='has no revision "v9"'):
        agent(revision="v9")
    with pytest.raises(ConfigError, match="not downloaded yet, and offline is true"):
        agent(offline=True)
    agent()  # downloads it
    hf_local._LOADED.clear()
    assert agent(offline=True).loaded.commit == "abcdef1234567890"  # now works offline
    world.oom = True
    with pytest.raises(AgentError, match="not enough memory") as err:
        agent().act(REQUEST)
    assert "smaller model" in str(err.value)


# ---------------- safety (HFM-012, HFM-013, SEC-015) ----------------


def test_HFM_012_safetensors_only_and_no_remote_code_by_default(world: FakeWorld) -> None:
    """Covers HFM-012, SEC-015."""
    agent()
    assert world.model_loads[-1]["use_safetensors"] is True
    assert world.model_loads[-1]["trust_remote_code"] is False
    assert world.tokenizer_loads[-1]["trust_remote_code"] is False
    assert "modeling_x.py" not in world.downloads[-1]["files"]  # no repository code fetched
    with pytest.raises(ConfigError, match="only pickle weights") as info:
        agent(model="org/pickle-only")
    assert "allow_pickle: true" in info.value.fix
    assert world.notices == [world.notices[0]]  # type: ignore[attr-defined]


def test_SEC_015_opting_in_prints_a_notice(world: FakeWorld) -> None:
    """Covers SEC-015, HFM-012."""
    agent(model="org/pickle-only", allow_pickle=True)
    assert world.model_loads[-1]["use_safetensors"] is None
    agent(trust_remote_code=True)
    assert world.model_loads[-1]["trust_remote_code"] is True
    assert "modeling_x.py" in world.downloads[-1]["files"]
    notices = [n for n in world.notices if "can run code" in n]  # type: ignore[attr-defined]
    assert notices == [
        'note: allow_pickle is on for "org/pickle-only": loading it can run code from that '
        "repository with your permissions",
        f'note: trust_remote_code is on for "{MODEL}": loading it can run code from that '
        "repository with your permissions",
    ]


def test_HFM_013_token_used_for_gated_models_and_never_logged(
    world: FakeWorld, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "hf_ABCDEFsecret0123456789"
    monkeypatch.setenv("HF_TOKEN", token)
    world.repos["meta-llama/Gated-Instruct"] = world.repos[MODEL]
    world.reply_text = f"my token is {token}"  # even if a model repeats it
    path = tmp_path / "s.yaml"
    path.write_text(SCENARIO.format(model="meta-llama/Gated-Instruct"), encoding="utf-8")
    reg = Registry(entry_points=lambda group: [])
    scenario = load_scenario(path, registry=reg)
    result = run_scenario(scenario, registry=reg)
    assert world.downloads[-1]["token"] == token
    text = Path(result.log_path).read_text(encoding="utf-8")
    assert token not in text
    assert any(e["type"] == "agent_error" for e in iter_lines(Path(result.log_path)))


# ---------------- doctor and tests (HFM-014, HFM-015, CLI-016) ----------------


def test_HFM_014_doctor_without_the_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Covers HFM-014, CLI-016."""
    from agentplaykit.cli import main as cli

    real = cli.metadata.version

    def version(dist: str) -> str:
        if dist in ("transformers", "huggingface_hub", "torch"):
            raise cli.metadata.PackageNotFoundError(dist)
        return real(dist)

    monkeypatch.setattr(cli.metadata, "version", version)
    main(["doctor"])
    out = capsys.readouterr().out
    assert (
        'info optional extra hf: not installed (only the transformers agent needs it) -> pip install "agentplaykit[hf]"'
        in out
    )
    assert "info PyTorch: not installed (only the transformers agent needs it)" in out
    assert "FAIL" not in out.split("optional extra hf")[1]


def test_HFM_014_doctor_with_the_extra_shows_devices(
    world: FakeWorld, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Covers HFM-014, CLI-016."""
    from agentplaykit.cli import main as cli

    versions = {"transformers": "4.57.0", "huggingface_hub": "0.35.0", "torch": "2.9.0"}
    real = cli.metadata.version
    monkeypatch.setattr(cli.metadata, "version", lambda d: versions.get(d) or real(d))
    world.cuda = True
    main(["doctor"])
    out = capsys.readouterr().out
    assert "info optional extra hf: installed (transformers 4.57.0, huggingface_hub 0.35.0)" in out
    assert "info PyTorch 2.9.0: devices cuda (Tesla T4), cpu" in out
    assert world.model_loads == []  # doctor loads no model


def test_HFM_015_live_test_and_ci_job_exist() -> None:
    live = (ROOT / "tests" / "live" / "test_live_hf.py").read_text(encoding="utf-8")
    assert "AGENTPLAYKIT_LIVE_HF" in live and "TransformersAgent" in live
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "AGENTPLAYKIT_LIVE_HF" in ci and "download.pytorch.org/whl/cpu" in ci
