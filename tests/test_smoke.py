# SPDX-License-Identifier: MIT
from agentplay import __version__
from agentplay.cli.main import main


def test_version_is_set() -> None:
    assert __version__


def test_cli_version(capsys: object) -> None:
    assert main(["--version"]) == 0
