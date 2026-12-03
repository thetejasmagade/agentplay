# SPDX-License-Identifier: MIT
"""Hugging Face Hub models run in this Python process with `transformers` (SPEC-015, ADR-0010).

Install with: pip install "agentplaykit[hf]", plus PyTorch for your computer. Config:

    model (required)       a Hub id such as Qwen/Qwen2.5-3B-Instruct, or a local folder
    revision               branch, tag or commit to load (default main)
    device                 auto (CUDA, then Apple MPS, then CPU), cuda, mps or cpu
    dtype                  auto, float16, bfloat16 or float32
    max_output_tokens      default 512
    temperature            default 0 (greedy: the same input gives the same reply)
    offline                true: use only files already downloaded
    api_key_env            default HF_TOKEN, used only when set (gated or private models)
    trust_remote_code      default false: never run code from the model repository
    allow_pickle           default false: load safetensors weights only

Every model gets the same prompt as the other model agents (ADP-003), through its own chat
template, and replies are parsed by the shared text parser (ADP-009).
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple, Type

from agentplaykit.agents.config import ConfigError, flag, require
from agentplaykit.agents.prompting import build_prompt, parse_text_reply
from agentplaykit.core import Agent, AgentError

MIN_PYTHON = (3, 9)  # the oldest Python that the supported transformers releases run on
DEVICES = ("auto", "cuda", "mps", "cpu")
DTYPES = ("auto", "float16", "bfloat16", "float32")
TORCH_FIX = (
    "install PyTorch for your computer: see https://pytorch.org/get-started/locally/ "
    "(CPU only: pip install torch)"
)
EXTRA_FIX = 'pip install "agentplaykit[hf]"'
# Files a chat model needs. Weights are added by the loader: safetensors, or pickle if allowed.
NEEDED = ["*.json", "*.jinja", "*.model", "*.tiktoken", "*.txt", "tokenizer*"]
PICKLE = ["*.bin", "*.pt", "*.pth", "*.ckpt"]


def _stderr(text: str) -> None:
    print(text, file=sys.stderr)


notice: Callable[[str], None] = _stderr  # where download and safety notices go (tests swap it)


class Loaded(NamedTuple):
    tokenizer: Any
    model: Any
    device: str
    commit: Optional[str]  # the Hub commit loaded; None for a local folder


_LOADED: Dict[Tuple[Any, ...], Loaded] = {}  # one copy per model and settings (HFM-010)
_NOTICED: Set[Tuple[str, bool, bool]] = set()


def modules() -> Tuple[Any, Any, Any]:
    """(torch, transformers, huggingface_hub), or an error that says how to install them."""
    if tuple(sys.version_info[:2]) < MIN_PYTHON:
        raise ConfigError(
            f"the transformers agent needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer "
            f"(this is {sys.version_info[0]}.{sys.version_info[1]})",
            "use a newer Python, or run the model with Ollama and the chat_api agent",
        )
    try:
        torch = importlib.import_module("torch")
    except ImportError as exc:
        raise ConfigError(
            "the transformers agent needs PyTorch, which is not installed",
            TORCH_FIX,
            "config.missing_extra",
        ) from exc
    try:
        transformers = importlib.import_module("transformers")
        hub = importlib.import_module("huggingface_hub")
    except ImportError as exc:
        raise ConfigError(
            "the transformers agent needs the Hugging Face libraries, which are not installed",
            EXTRA_FIX,
            "config.missing_extra",
        ) from exc
    return torch, transformers, hub


def pick_device(torch: Any, wanted: str) -> str:
    if wanted != "auto":
        return wanted
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def pick_dtype(torch: Any, wanted: str, device: str) -> Any:
    if wanted == "auto":
        if device == "cuda":
            wanted = "bfloat16" if torch.cuda.is_bf16_supported() else "float16"
        else:
            wanted = "float16" if device == "mps" else "float32"
    return getattr(torch, wanted)


def _hub_error(hub: Any, name: str) -> Type[BaseException]:
    for where in ("errors", "utils"):
        found = getattr(getattr(hub, where, None), name, None)
        if isinstance(found, type) and issubclass(found, BaseException):
            return found
    return type(name, (Exception,), {})  # an older or fake hub without it: never matches


def _human(size: Optional[int]) -> str:
    if not size:
        return "size unknown"
    gb = size / 1e9
    return f"{gb:.1f} GB" if gb >= 1 else f"{size / 1e6:.0f} MB"


def _has(folder: Path, patterns: List[str]) -> bool:
    return any(next(folder.glob(p), None) is not None for p in patterns)


def fetch(
    hub: Any, model: str, revision: str, token: Optional[str], offline: bool, patterns: List[str]
) -> Tuple[Path, Optional[str]]:
    """The local folder holding the model's files, downloading them first if needed (HFM-011)."""
    if Path(model).is_dir():
        return Path(model), None
    missing = _hub_error(hub, "LocalEntryNotFoundError")
    try:
        folder = Path(
            hub.snapshot_download(
                model,
                revision=revision,
                allow_patterns=patterns,
                token=token,
                local_files_only=True,
            )
        )
        if _has(folder, ["*.safetensors", *PICKLE]):
            return folder, folder.name
    except (missing, FileNotFoundError, OSError, ValueError):
        pass
    if offline:
        raise ConfigError(
            f'model "{model}" (revision {revision}) is not downloaded yet, and offline is true',
            "run once with offline: false to download it, or use a model you already have",
        )
    try:
        info = hub.HfApi().model_info(model, revision=revision, files_metadata=True, token=token)
    except _hub_error(hub, "GatedRepoError") as exc:
        raise ConfigError(
            f'model "{model}" is gated: its owner must approve each user',
            f"accept its license at https://huggingface.co/{model}, create a token at "
            "https://huggingface.co/settings/tokens and put it in HF_TOKEN",
        ) from exc
    except _hub_error(hub, "RevisionNotFoundError") as exc:
        raise ConfigError(
            f'model "{model}" has no revision "{revision}"',
            "use a branch, tag or commit that exists on its Hub page, or remove revision",
        ) from exc
    except _hub_error(hub, "RepositoryNotFoundError") as exc:
        raise ConfigError(
            f'no model "{model}" on the Hugging Face Hub (or it is private)',
            "copy the exact id from its page on huggingface.co, for example "
            "Qwen/Qwen2.5-3B-Instruct; for a private model set HF_TOKEN",
        ) from exc
    except OSError as exc:
        raise ConfigError(
            f'cannot reach the Hugging Face Hub to download "{model}": {exc}',
            "check the internet connection, or set offline: true for a model already downloaded",
        ) from exc
    files = {s.rfilename: getattr(s, "size", None) for s in (info.siblings or [])}
    safe = [f for f in files if f.endswith(".safetensors")]
    if not safe and not any(Path(f).match(p) for f in files for p in PICKLE):
        raise ConfigError(f'model "{model}" has no weights files', "choose another model")
    if not safe and "*.bin" not in patterns:
        raise ConfigError(
            f'model "{model}" has only pickle weights (.bin), which can run code when loaded',
            "choose a model with .safetensors weights, or set allow_pickle: true if you trust "
            "its publisher",
        )
    size = sum(v or 0 for f, v in files.items() if any(Path(f).match(p) for p in patterns))
    notice(
        f'note: downloading "{model}" from the Hugging Face Hub ({_human(size)}); '
        "this happens once, later runs use the copy on this computer"
    )
    folder = Path(
        hub.snapshot_download(model, revision=revision, allow_patterns=patterns, token=token)
    )
    return folder, getattr(info, "sha", None) or folder.name


def load(config: Dict[str, Any], token: Optional[str]) -> Loaded:
    """Load (once per process) the model a config names (HFM-010, HFM-012)."""
    torch, transformers, hub = modules()
    model_id = str(config["model"])
    revision = str(config.get("revision") or "main")
    device = pick_device(torch, str(config.get("device", "auto")))
    dtype_name = str(config.get("dtype", "auto"))
    trust = bool(config.get("trust_remote_code", False))
    pickle_ok = bool(config.get("allow_pickle", False))
    key = (model_id, revision, device, dtype_name, trust, pickle_ok)
    if key in _LOADED:
        return _LOADED[key]
    if (trust or pickle_ok) and (model_id, trust, pickle_ok) not in _NOTICED:
        _NOTICED.add((model_id, trust, pickle_ok))
        allowed = " and ".join(
            n for n, on in (("trust_remote_code", trust), ("allow_pickle", pickle_ok)) if on
        )
        notice(
            f'note: {allowed} is on for "{model_id}": loading it can run code from that '
            "repository with your permissions"
        )
    patterns = (
        NEEDED + ["*.safetensors"] + (PICKLE if pickle_ok else []) + (["*.py"] if trust else [])
    )
    folder, commit = fetch(
        hub, model_id, revision, token, bool(config.get("offline", False)), patterns
    )
    if not pickle_ok and not _has(folder, ["*.safetensors"]):
        raise ConfigError(
            f'model "{model_id}" has no .safetensors weights in {folder}',
            "choose a model with .safetensors weights, or set allow_pickle: true if you trust "
            "its publisher",
        )
    try:
        tokenizer = transformers.AutoTokenizer.from_pretrained(str(folder), trust_remote_code=trust)
        if not getattr(tokenizer, "chat_template", None):
            raise ConfigError(
                f'model "{model_id}" has no chat template, so it is not a chat model',
                "choose a chat or instruct model (ids often end in -Instruct or -chat)",
            )
        model = transformers.AutoModelForCausalLM.from_pretrained(
            str(folder),
            dtype=pick_dtype(torch, dtype_name, device),
            trust_remote_code=trust,
            use_safetensors=None if pickle_ok else True,
        )
        model = model.to(device)
        model.eval()
    except ConfigError:
        raise
    except Exception as exc:
        raise _explain(exc, model_id, device) from exc
    loaded = Loaded(tokenizer, model, device, commit)
    _LOADED[key] = loaded
    return loaded


def _explain(exc: BaseException, model_id: str, device: str) -> ConfigError:
    text = f"{type(exc).__name__}: {exc}"
    if "out of memory" in text.lower() or "OutOfMemory" in type(exc).__name__:
        return ConfigError(
            f'not enough memory to run "{model_id}" on {device}',
            "try a smaller model, dtype: float16, or device: cpu",
        )
    return ConfigError(f'cannot load "{model_id}": {text}', "check the model id and its files")


class TransformersAgent(Agent):
    """A Hugging Face model running in this process (SPEC-015 HFM-004..013)."""

    kind = "transformers"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        c = self.config
        self.model_id = require(c, "model", self.kind, "Qwen/Qwen2.5-3B-Instruct")
        self.strict = flag(c, "strict_replies", self.kind)
        for name, allowed in (("device", DEVICES), ("dtype", DTYPES)):
            if str(c.get(name, "auto")) not in allowed:
                raise ConfigError(
                    f'invalid {name} "{c.get(name)}"', f"use one of {', '.join(allowed)}"
                )
        try:
            self.max_new = int(c.get("max_output_tokens", 512))
            self.temperature = float(c.get("temperature", 0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                "max_output_tokens and temperature must be numbers",
                "for example max_output_tokens: 512, temperature: 0",
            ) from exc
        env = c.get("api_key_env", "HF_TOKEN")
        self.token = os.environ.get(env) or None if env else None
        self.seed = 0
        self.calls = 0
        self.loaded = load(c, self.token)  # before run_start, so loading is not play time

    def secrets(self) -> List[str]:
        return [self.token] if self.token else []

    def reset(self, seed: int, agent_id: str) -> None:
        self.seed, self.calls = seed, 0

    def _input_text(self, system: str, user: str) -> str:
        tokenizer = self.loaded.tokenizer
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            return str(
                tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            )
        except Exception:
            # Some templates (Gemma, for example) have no system role: send it in the user turn.
            merged = [{"role": "user", "content": f"{system}\n\n{user}"}]
            return str(
                tokenizer.apply_chat_template(merged, tokenize=False, add_generation_prompt=True)
            )

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        torch = importlib.import_module("torch")
        tokenizer, model, device, commit = self.loaded
        system, user = build_prompt(request)
        inputs = tokenizer(self._input_text(system, user), return_tensors="pt").to(device)
        in_tokens = int(inputs["input_ids"].shape[-1])
        options: Dict[str, Any] = {"max_new_tokens": self.max_new}
        if self.temperature > 0:
            torch.manual_seed((self.seed + self.calls) % (2**63))  # HFM-009
            options.update(do_sample=True, temperature=self.temperature)
        else:
            options.update(do_sample=False)
        if getattr(tokenizer, "pad_token_id", None) is None:
            options["pad_token_id"] = getattr(tokenizer, "eos_token_id", None)
        self.calls += 1
        try:
            with torch.inference_mode():
                output = model.generate(**inputs, **options)
        except Exception as exc:
            problem = _explain(exc, self.model_id, device)
            raise AgentError(f"{problem} -> {problem.fix}") from exc
        new = output[0][in_tokens:]
        text = tokenizer.decode(new, skip_special_tokens=True)
        reply = parse_text_reply(text, request.get("actions"), self.strict)
        reply["usage"] = {"input_tokens": in_tokens, "output_tokens": len(new), "cost_usd": 0.0}
        reply["meta"] = {
            **(reply.get("meta") or {}),
            "provider": "transformers",
            "model": f"{self.model_id}@{commit[:8]}" if commit else self.model_id,
            "mode": "text",
        }
        return reply


__all__ = ["Loaded", "TransformersAgent", "load", "modules"]
