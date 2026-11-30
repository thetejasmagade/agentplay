# SPDX-License-Identifier: MIT
"""Config helpers shared by the adapters (ADP-008)."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional


class ConfigError(ValueError):
    """A problem in an agent's config. `fix` tells the user what to do."""

    def __init__(self, message: str, fix: str = "fix the agent's config") -> None:
        super().__init__(message)
        self.fix = fix


def require(config: Dict[str, Any], key: str, adapter: str, example: str = "...") -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(
            f'the {adapter} adapter needs "{key}" in its config',
            f'add "{key}: {example}" under the agent\'s config',
        )
    return value


def read_key(env_name: Optional[str]) -> Optional[str]:
    """Read an API key from the environment variable named in config (SEC-001)."""
    if not env_name:
        return None
    value = os.environ.get(env_name)
    if not value:
        raise ConfigError(
            f"environment variable {env_name} is not set",
            f"export {env_name}=<your key>, or remove api_key_env for servers that need no key",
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
