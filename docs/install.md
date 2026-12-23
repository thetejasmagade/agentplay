# Install

AgentPlay needs Python 3.8 or newer. It installs with plain `pip`, and the command you use is
`agentplaykit`.

## In a virtual environment (recommended)

A virtual environment keeps AgentPlay and its dependencies apart from the rest of your system.

=== "macOS / Linux"

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    pip install agentplaykit
    ```

=== "Windows"

    ```bash
    python -m venv .venv
    .venv\Scripts\activate
    pip install agentplaykit
    ```

    In PowerShell, if activation says *running scripts is disabled*, run
    `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again.

Check it:

```bash
agentplaykit --version
```

```text
agentplaykit 0.24.2
```

Activate the environment again in each new terminal, before you run `agentplaykit`.

## As a command for every terminal

To have `agentplaykit` everywhere without activating anything, install it as a tool with
[pipx](https://pipx.pypa.io) or [uv](https://docs.astral.sh/uv/):

```bash
pipx install agentplaykit
```

```bash
uv tool install agentplaykit
```

Both put the command in a folder of their own. The first time you use either tool, it asks you
to add that folder to your PATH. Run its command once, then open a new terminal:

```bash
pipx ensurepath
```

```bash
uv tool update-shell
```

## Check your installation

```bash
agentplaykit doctor
```

```text
ok   agentplaykit command: /home/you/project/.venv/bin/agentplaykit
ok   python 3.13.18
ok   jsonschema 4.26.0
ok   PyYAML 6.0.5
ok   schemas packaged
info Anthropic SDK: installed (2.25.0)
info optional extra mcp: not installed -> pip install "agentplaykit[mcp]" [config.missing_extra]
...
info docker is installed but not running (...) -> start docker [environment.runtime_missing]
```

Lines marked `info` are optional parts. You need them only for the features they name.

## Optional extras

The core install covers every built-in world, scripted agents, and any model service you reach
over the network, including Ollama and Claude. A few features need more:

| You want | Install | Needs |
| --- | --- | --- |
| An agent that is an MCP server (`use: mcp`) | `pip install "agentplaykit[mcp]"` | Python 3.10 or newer |
| Hugging Face models on your own machine (the `transformers` agent) | `pip install "agentplaykit[hf]"`, plus [PyTorch](https://pytorch.org/get-started/locally/) | Python 3.9 or newer |
| The OpenSpiel game library | `pip install "agentplaykit[openspiel]"` | Python 3.9 or newer |
| Sandbox tasks, workspaces, browser tasks, models in containers | [Docker](https://docs.docker.com/get-docker/) or Podman, running | |

## "agentplaykit is not recognized as a command"

pip installed the command, but into a folder that is not on your PATH. This happens with
`pip install --user`, with the Microsoft Store Python, or when the virtual environment is not
active. Ask AgentPlay where the command is:

```bash
python -m agentplaykit path
```

```text
the agentplaykit command is in /home/you/project/.venv/bin (not on PATH)
it belongs to a virtual environment; activate it: source /home/you/project/.venv/bin/activate
```

Outside a virtual environment, add the folder to your PATH once, then open a new terminal:

```bash
python -m agentplaykit path --add
```

On Windows this changes your user environment. On macOS and Linux it adds one line to your
shell's startup file (`.zshrc`, `.bashrc`, `.profile`, or for fish a file in
`~/.config/fish/conf.d/`), and never twice.

## Next

Run your first game in the [Quickstart](quickstart.md).
