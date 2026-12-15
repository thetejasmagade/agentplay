# SPDX-License-Identifier: MIT
import sys

from agentplaykit.cli.main import main

code = main()
try:  # SPEC-007 CLI-022: say how to make the plain `agentplaykit` command work
    from agentplaykit.cli.command_path import tip

    message = tip(sys.argv[0], sys.stderr.isatty())
    if message:
        print(message, file=sys.stderr)
except Exception:  # a tip must never change the result
    pass
raise SystemExit(code)
