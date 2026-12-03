# SPDX-License-Identifier: MIT
"""Plain-data checks (SPEC-001 ENV-016, SPEC-004 RUN-016)."""

from __future__ import annotations

import json
import math
from typing import Any, Dict


class PlainDataError(ValueError):
    """A value crossing an interface is not plain JSON data."""


def ensure_plain(value: Any, where: str, path: str = "$") -> None:
    """Raise PlainDataError naming `where` and the field path if `value` is not plain data."""
    if value is None or isinstance(value, (bool, str, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PlainDataError(f"{where}: {path} is {value!r}; NaN and infinity are not allowed")
        return
    if isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            ensure_plain(item, where, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for k, item in value.items():
            if not isinstance(k, str):
                raise PlainDataError(f"{where}: {path} has non-string key {k!r}")
            ensure_plain(item, where, f"{path}.{k}")
        return
    raise PlainDataError(
        f"{where}: {path} is a {type(value).__name__}; only JSON values "
        "(null, bool, number, string, list, object) may cross the interface"
    )


def copy_plain(value: Any) -> Any:
    """Deep copy of plain data, so receivers cannot hold references to the sender's state."""
    return json.loads(json.dumps(value))


def as_dict(value: Any) -> Dict[str, Any]:
    """`value` when it is a dict, else an empty dict: for reading untrusted log data."""
    return value if isinstance(value, dict) else {}
