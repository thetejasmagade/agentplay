# SPDX-License-Identifier: MIT
from agentplaykit import __version__
from agentplaykit.cli.main import main


def test_version_is_set() -> None:
    assert __version__


def test_cli_version(capsys: object) -> None:
    assert main(["--version"]) == 0
