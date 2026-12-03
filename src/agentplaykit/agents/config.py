# SPDX-License-Identifier: MIT
"""Config helpers shared by the adapters (ADP-008)."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional
from urllib.parse import urlparse


class ConfigError(ValueError):
    """A problem in an agent's config. `fix` tells the user what to do."""

    def __init__(
        self, message: str, fix: str = "fix the agent's config", code: str = "config.invalid"
    ) -> None:
        super().__init__(message)
        self.fix = fix
        self.code = code  # SPEC-023: config.invalid, config.missing_key or config.missing_extra


def flag(config: Dict[str, Any], key: str, adapter: str) -> bool:
    """A true/false option, default false; anything else is a config error."""
    value = config.get(key, False)
    if not isinstance(value, bool):
        raise ConfigError(
            f'the {adapter} adapter\'s "{key}" must be true or false, got {value!r}',
            f'write "{key}: true" or remove it',
        )
    return value


def require(config: Dict[str, Any], key: str, adapter: str, example: str = "...") -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(
            f'the {adapter} adapter needs "{key}" in its config',
            f'add "{key}: {example}" under the agent\'s config',
        )
    return value


def read_key(env_name: Optional[str], adapter: Optional[str] = None) -> Optional[str]:
    """Read an API key from the environment variable named in config (SEC-001).

    `adapter` names the adapter in the error, for presets whose key variable is a default.
    """
    if not env_name:
        return None
    value = os.environ.get(env_name)
    if not value:
        needed = f" (the {adapter} adapter reads its API key from it)" if adapter else ""
        no_key = "set api_key_env: null" if adapter else "remove api_key_env"
        raise ConfigError(
            f"environment variable {env_name} is not set{needed}",
            f"export {env_name}=<your key>, or {no_key} for servers that need no key",
            "config.missing_key",
        )
    return value


def check_price(price: Any) -> Optional[Dict[str, float]]:
    if price is None:
        return None
    try:
        return {
            "input_per_mtok": float(price["input_per_mtok"]),
            "output_per_mtok": float(price["output_per_mtok"]),
        }
    except (TypeError, KeyError, ValueError) as exc:
        raise ConfigError(
            f"invalid price {price!r}",
            'use "price: {input_per_mtok: 2.0, output_per_mtok: 10.0}" (USD per million tokens)',
        ) from exc


def check_key_transport(url: str, key: Optional[str], config: Dict[str, Any]) -> None:
    """Refuse to send a key over plain http to a remote host (SEC-009)."""
    from agentplaykit.agents.pricing import is_local_url

    if not key or config.get("allow_insecure_http"):
        return
    if urlparse(url).scheme == "http" and not is_local_url(url):
        raise ConfigError(
            f"refusing to send an API key over plain http to {url}",
            "use https, or set allow_insecure_http: true if you trust this network",
        )
