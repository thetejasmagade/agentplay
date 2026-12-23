# Quickstart

## 1. Install

Python 3.8 or newer. Plain `pip` works:

```bash
pip install agentplaykit
```

We recommend a virtual environment, so AgentPlay and its dependencies stay separate:

=== "Windows"

    ```bash
    python -m venv .venv
    .venv\Scripts\activate
    pip install agentplaykit
    ```

=== "macOS / Linux"

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    pip install agentplaykit
    ```

To have `agentplaykit` in every terminal without a virtual environment, install it as a tool:
`pipx install agentplaykit` (or `uv tool install agentplaykit`). Both put the command on your
PATH.

!!! tip "'agentplaykit' is not recognized as a command"
    pip installed the command, but into a folder that is not on your PATH. Run this once:

    ```bash
    python -m agentplaykit path --add
    ```

    It adds that folder to your PATH (on Windows, your user environment; elsewhere, your
    shell's startup file). Open a new terminal, and `agentplaykit` works by itself.
    `python -m agentplaykit doctor` shows where the command is.

    In a virtual environment, activate it instead (your prompt then starts with `(.venv)`).
    In PowerShell, if activation says *running scripts is disabled*, run
    `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again.

## 2. Run the demo

```bash
agentplaykit play
```

```text
demo: Built-in demo, a perfect player (x) against a random one (o). No API key needed.
finished: x wins in 5 steps, cost $0.0000 -> runs/tic-tac-toe-demo-7.jsonl
```

Everything that happened is in `runs/tic-tac-toe-demo-7.jsonl`, one JSON event per line:

```bash
head -3 runs/tic-tac-toe-demo-7.jsonl
```

## 3. Write your own scenario

A scenario is one YAML file. Save this as `my-game.yaml`:

```yaml
agentplay: 1
name: my-game
seed: 7
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
```

```bash
agentplaykit check my-game.yaml     # finds mistakes without running anything
agentplaykit play my-game.yaml
```

## 4. Swap in a real model

Change one line. With [Ollama](https://ollama.com) running locally (free, no key):

```yaml
  - {id: x, use: ollama, config: {model: "llama3.2"}}
```

Or a hosted service, with its key in the usual environment variable (here `OPENROUTER_API_KEY`):

```yaml
  - {id: x, use: openrouter, config: {model: "<provider>/<model>"}}
```

See [Real AI models](guides/models.md) for every option.

## 5. Let agents talk

The next steps use the examples that come with AgentPlay. Copy the ones you need into this
folder first (`agentplaykit example` lists them all):

```bash
agentplaykit example tic-tac-toe-chat treasure arena
agentplaykit play examples/tic-tac-toe-chat/scenario.yaml
```

## 6. Watch the replay

```bash
agentplaykit view runs/tic-tac-toe-demo-7.jsonl
```

Step through the game in your browser, or watch the next one live:
`agentplaykit play examples/tic-tac-toe-chat/scenario.yaml --live`. See
[Watch and replay](guides/viewer.md).

## 7. Run many games and compare

```bash
agentplaykit play examples/treasure/scenario.yaml --runs 20
```

To rank several agents against each other, run a tournament: every agent plays every other on
both sides, and you get a leaderboard with ratings.

```bash
agentplaykit play examples/arena/scenario.yaml
```

See [Compare agents](guides/reports.md).

With Docker installed, agents can also do real tasks in a locked-down container:
`agentplaykit example hello-sandbox`, then `agentplaykit play examples/hello-sandbox/scenario.yaml`. See [Sandbox tasks](guides/sandbox.md).

Next: [write a world](tutorials/write-a-world.md) or [write an agent](tutorials/write-an-agent.md).
