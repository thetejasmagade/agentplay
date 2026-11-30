# SPDX-License-Identifier: MIT
"""Environment for agent programs started by AgentPlay (SEC-010).

Programs get only what they need to start, never the parent's API keys, unless a variable is
listed in the agent's `pass_env` config.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List

SAFE_VARIABLES = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "VIRTUAL_ENV",
    "PYTHONIOENCODING",
    # Windows needs these to start programs at all
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
)


def check_pass_env(value: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError('"pass_env" must be a list of environment variable names')
    return list(value)


def minimal_env(pass_env: Any = None, **extra: str) -> Dict[str, str]:
    """The minimal environment plus `pass_env` variables and `extra` values."""
    names = list(SAFE_VARIABLES) + check_pass_env(pass_env)
    env = {name: os.environ[name] for name in names if name in os.environ}
    env.update(extra)
    return env
