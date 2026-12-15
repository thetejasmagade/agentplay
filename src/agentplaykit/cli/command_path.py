# SPDX-License-Identifier: MIT
"""Make `agentplaykit` work as a command by itself (SPEC-007 CLI-022).

pip always installs the `agentplaykit` command, but into a folder that is not always on PATH:
a virtual environment that is not active, `pip install --user` (~/.local/bin,
%APPDATA%\\Python\\PythonXY\\Scripts, ~/Library/Python/X.Y/bin), or the Microsoft Store Python.
Then only `python -m agentplaykit` works. This finds that folder, says how to fix it, and with
`agentplaykit path --add` puts it on the user's PATH for new terminals.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MARK = "# added by `agentplaykit path --add`"
TIP_ENV = "AGENTPLAYKIT_NO_PATH_TIP"


def command_name() -> str:
    return "agentplaykit.exe" if sys.platform == "win32" else "agentplaykit"


def _schemes() -> List[str]:
    names = sysconfig.get_scheme_names()
    wanted = [f"{os.name}_user", "osx_framework_user"]
    return [n for n in wanted if n in names]


def candidate_dirs() -> List[Path]:
    """Folders where pip may have put the command, most likely first."""
    dirs: List[Path] = []
    paths: List[Optional[str]] = [sysconfig.get_path("scripts")]
    for scheme in _schemes():
        with contextlib.suppress(KeyError):  # a scheme this Python does not know
            paths.append(sysconfig.get_path("scripts", scheme))
    paths.append(str(Path(sys.executable).parent))
    for p in paths:
        if p and Path(p) not in dirs:
            dirs.append(Path(p))
    return dirs


def _same(a: str, b: str) -> bool:
    na, nb = os.path.normpath(a), os.path.normpath(b)
    if sys.platform == "win32":
        return na.lower() == nb.lower()
    return na == nb


def on_path(folder: Path, path: Optional[str] = None) -> bool:
    value = os.environ.get("PATH", "") if path is None else path
    return any(_same(str(folder), p) for p in value.split(os.pathsep) if p)


def in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


@dataclass
class Status:
    folder: Optional[Path]  # where the installed command is, if found
    on_path: bool
    found: Optional[str]  # what `agentplaykit` resolves to on PATH now
    venv: bool  # the command belongs to a virtual environment

    @property
    def ok(self) -> bool:
        return self.found is not None


def status() -> Status:
    found = shutil.which("agentplaykit")
    folder = None
    for d in candidate_dirs():
        if (d / command_name()).exists():
            folder = d
            break
    venv = in_venv() and folder is not None and _same(str(folder), sysconfig.get_path("scripts"))
    return Status(folder, folder is not None and on_path(folder), found, venv)


def activate_command() -> str:
    scripts = Path(sysconfig.get_path("scripts"))
    if sys.platform == "win32":
        return str(scripts / "activate")
    return f"source {scripts / 'activate'}"


def fix(st: Status) -> str:
    """The one-line fix for this system."""
    if st.ok:
        return ""
    if st.folder is None:
        return "pip install agentplaykit (the command was not found next to this Python)"
    if st.venv:
        return f"activate the virtual environment: {activate_command()}"
    return (
        "agentplaykit path --add (or: python -m agentplaykit path --add), then open a new terminal"
    )


# --------------------------------------------------------------------------- adding to PATH


def _startup_files(home: Path) -> List[Path]:
    """The shell startup files that set PATH for new terminals."""
    shell = Path(os.environ.get("SHELL", "")).name
    if shell == "zsh":
        return [home / ".zshrc"]
    if shell == "fish":
        return [home / ".config" / "fish" / "conf.d" / "agentplaykit.fish"]
    if shell == "bash":
        files = [home / ".bashrc"]
        if sys.platform == "darwin":  # Terminal opens login shells, which read .bash_profile
            files.append(home / ".bash_profile")
        return files
    return [home / ".profile"]


def _add_posix(folder: Path, home: Path) -> List[Tuple[Path, bool]]:
    done: List[Tuple[Path, bool]] = []
    for rc in _startup_files(home):
        text = rc.read_text(encoding="utf-8") if rc.exists() else ""
        if str(folder) in text:
            done.append((rc, False))
            continue
        if rc.name.endswith(".fish"):
            line = f'fish_add_path "{folder}"'
        else:
            line = f'export PATH="{folder}:$PATH"'
        rc.parent.mkdir(parents=True, exist_ok=True)
        with rc.open("a", encoding="utf-8") as f:
            f.write(("\n" if text and not text.endswith("\n") else "") + f"\n{MARK}\n{line}\n")
        done.append((rc, True))
    return done


def _add_windows(folder: Path) -> List[Tuple[Path, bool]]:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        raise OSError("not Windows")
    import ctypes
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, kind = "", winreg.REG_EXPAND_SZ
        if on_path(folder, str(current).replace(";", os.pathsep)):
            return [(Path("HKCU\\Environment\\Path"), False)]
        value = f"{current};{folder}" if current else str(folder)
        winreg.SetValueEx(key, "Path", 0, kind, value)
    ctypes.windll.user32.SendMessageTimeoutW(  # tell Explorer, so new terminals see it
        0xFFFF,
        0x1A,
        0,
        "Environment",
        0x2,
        5000,
        None,  # broadcast WM_SETTINGCHANGE
    )
    return [(Path("HKCU\\Environment\\Path"), True)]


def add(folder: Path, home: Optional[Path] = None) -> List[Tuple[Path, bool]]:
    """Put `folder` on the user's PATH for new terminals; (where, changed) for each place."""
    if sys.platform == "win32":
        return _add_windows(folder)
    return _add_posix(folder, home or Path.home())


# --------------------------------------------------------------------------- the tip


def tip(argv0: str, isatty: bool, environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """CLI-022: a one-line tip when run as `python -m agentplaykit` and the command is missing."""
    env = os.environ if environ is None else environ
    if not isatty or env.get(TIP_ENV) or not argv0.endswith("__main__.py"):
        return None
    st = status()
    if st.ok or st.folder is None:
        return None
    if st.venv:
        return f"tip: to type just `agentplaykit`, {fix(st)}"
    return "tip: to type just `agentplaykit`, run `python -m agentplaykit path --add` once"


__all__ = ["Status", "add", "candidate_dirs", "fix", "on_path", "status", "tip"]
