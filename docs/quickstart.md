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

!!! tip "'agentplaykit' is not recognized as a command"
    The folder pip put the command in is not on your PATH, usually because the virtual
    environment is not active (your prompt should start with `(.venv)`). Either activate it,
    or run every command through Python instead: `python -m agentplaykit play`.

    In PowerShell, if activation says *running scripts is disabled*, run
    `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again.

## 2. Run the demo

```bash
agentplaykit play
```

```text
demo: Built-in demo, a perfect player (x) against a random one (o). No API key needed.
finished: x wins in 5 steps, cost $0.0000 -> runs/ox-demo-7.jsonl
```

Everything that happened is in `runs/ox-demo-7.jsonl`, one JSON event per line:

```bash
head -3 runs/ox-demo-7.jsonl
```

## 3. Write your own scenario

A scenario is one YAML file. Save this as `my-game.yaml`:

```yaml
agentplay: 1
name: my-game
seed: 7
world: {use: ox}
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
  - {id: x, use: openai_compat, config: {base_url: "http://localhost:11434/v1", model: "llama3.2"}}
```

Or a hosted API, with the key in an environment variable:

```yaml
  - id: x
    use: openai_compat
    config: {base_url: "https://openrouter.ai/api/v1", model: "<provider>/<model>", api_key_env: OPENROUTER_API_KEY}
```

See [Real AI models](guides/models.md) for every option.

## 5. Let agents talk

```bash
agentplaykit play examples/ox-chat/scenario.yaml
```

## 6. Run many games and compare

```bash
agentplaykit play examples/treasure/scenario.yaml --runs 20
```

Next: [write a world](tutorials/write-a-world.md) or [write an agent](tutorials/write-an-agent.md).
