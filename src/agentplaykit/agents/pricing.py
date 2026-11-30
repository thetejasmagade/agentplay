# SPDX-License-Identifier: MIT
"""Cost of a call (ADP-011, ADR-0004). No built-in prices: they come from config."""

from __future__ import annotations

from typing import Dict, Optional
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def is_local_url(url: str) -> bool:
    return (urlparse(url).hostname or "") in LOCAL_HOSTS


def cost_usd(
    price: Optional[Dict[str, float]], input_tokens: int, output_tokens: int, local: bool
) -> Optional[float]:
    """USD for one call; 0 for local agents without a price; None when unknown."""
    if price:
        return (
            input_tokens * price["input_per_mtok"] + output_tokens * price["output_per_mtok"]
        ) / 1_000_000
    return 0.0 if local else None


def estimate_tokens(text: str) -> int:
    """Rough count (about 4 characters per token) for endpoints that report none."""
    return max(1, len(text) // 4)
