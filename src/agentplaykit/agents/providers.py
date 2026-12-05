# SPDX-License-Identifier: MIT
"""Provider presets: named adapters for common OpenAI-compatible services (ADP-020, ADR-0005).

Each preset is a row of defaults over `chat_api`; config can override any of them, so
`use: openrouter` with only `model` set is enough, and a proxy still works by setting
`base_url`. Standard library only. Services that are not OpenAI-compatible ship as plugins.

To add a service: add a row to PRESETS, a class below, an entry in the registry's BUILTINS
and a test.
"""

from __future__ import annotations

from typing import Dict, Optional

from agentplaykit.agents.chat_api import ChatApiAgent, Preset


def huggingface_hint(status: int, text: str) -> Optional[str]:
    """The fix for an error from Hugging Face's router (HFM-003)."""
    if status in (401, 403):
        return (
            "create a token at https://huggingface.co/settings/tokens with permission to call "
            "Inference Providers, and put it in HF_TOKEN"
        )
    lowered = text.lower()
    if (
        status in (400, 404, 422)
        and "model" in lowered
        and ("not supported" in lowered or "not found" in lowered or "does not exist" in lowered)
    ):
        return (
            "no provider serves this model: pick a model whose Hub page shows Inference "
            "Providers, or run it on your machine with the transformers agent"
        )
    return None


def claude_hint(status: int, text: str) -> Optional[str]:
    """The fix for an error from Anthropic's OpenAI-compatible endpoint (ADP-028)."""
    if status in (401, 403):
        return (
            "create an API key in the Claude Console (https://platform.claude.com) and put it "
            "in ANTHROPIC_API_KEY"
        )
    lowered = text.lower()
    if status == 400:
        for name in ("temperature", "top_p"):
            if name in lowered:
                return f"remove {name} from the agent's config: this Claude model rejects it"
    return None


PRESETS: Dict[str, Preset] = {
    "openai": Preset("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "openrouter": Preset(
        "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY",
        reported_cost=True,  # ADP-022
        attribution=True,  # ADP-023
    ),
    "groq": Preset("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "deepseek": Preset("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "gemini": Preset("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "mistral": Preset("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "together": Preset("https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    "huggingface": Preset(
        "https://router.huggingface.co/v1", "HF_TOKEN", status_hint=huggingface_hint
    ),
    "claude": Preset(  # ADP-028: the compatible endpoint's limits
        "https://api.anthropic.com/v1",
        "ANTHROPIC_API_KEY",
        status_hint=claude_hint,
        forced_tool=False,
        strict_schema=True,
        json_mode=False,
    ),
    "ollama": Preset(
        "http://localhost:11434/v1",
        None,  # local: no key, cost 0 (ADP-024)
        down_hint="is Ollama running? start it with `ollama serve`",
    ),
}


class OpenAIAgent(ChatApiAgent):
    """OpenAI models; key from OPENAI_API_KEY."""

    kind = "openai"
    preset = PRESETS[kind]


class OpenRouterAgent(ChatApiAgent):
    """Hundreds of hosted models through OpenRouter; key from OPENROUTER_API_KEY.

    Records the cost OpenRouter reports for each call when no `price` is set. Set `app_name`
    and `app_url` to send OpenRouter's attribution headers.
    """

    kind = "openrouter"
    preset = PRESETS[kind]


class GroqAgent(ChatApiAgent):
    """Groq; key from GROQ_API_KEY."""

    kind = "groq"
    preset = PRESETS[kind]


class DeepSeekAgent(ChatApiAgent):
    """DeepSeek; key from DEEPSEEK_API_KEY."""

    kind = "deepseek"
    preset = PRESETS[kind]


class GeminiAgent(ChatApiAgent):
    """Google Gemini through its OpenAI-compatible endpoint; key from GEMINI_API_KEY."""

    kind = "gemini"
    preset = PRESETS[kind]


class MistralAgent(ChatApiAgent):
    """Mistral; key from MISTRAL_API_KEY."""

    kind = "mistral"
    preset = PRESETS[kind]


class TogetherAgent(ChatApiAgent):
    """Together AI; key from TOGETHER_API_KEY."""

    kind = "together"
    preset = PRESETS[kind]


class HuggingFaceAgent(ChatApiAgent):
    """Open models on the Hugging Face Hub through Inference Providers; key from HF_TOKEN.

    `model` is a Hub id, optionally with a router suffix such as `:fastest` (HFM-001, HFM-002).
    """

    kind = "huggingface"
    preset = PRESETS[kind]


class ClaudeAgent(ChatApiAgent):
    """Claude through Anthropic's OpenAI-compatible endpoint; key from ANTHROPIC_API_KEY.

    For comparing Claude with other models over one API. Anthropic describes this endpoint as
    meant for testing, so `use: anthropic` (the SDK, installed with agentplaykit) is the
    recommended way to run Claude. With `constrain`, tool calls are not forced and the schema
    is strict; `json_mode` is refused (ADP-028).
    """

    kind = "claude"
    preset = PRESETS[kind]


class OllamaAgent(ChatApiAgent):
    """A local Ollama server (localhost:11434); no key, cost 0."""

    kind = "ollama"
    preset = PRESETS[kind]
