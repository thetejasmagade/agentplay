# AgentPlay

An MIT-licensed Python framework for putting AI agents into worlds, letting them act and talk, and scoring and logging what happens.

**Status:** v0.1.0 release candidate. Docs: <https://thetejasmagade.github.io/agentplay/> (once Pages is enabled), or `mkdocs serve`. The specs in [`specs/`](specs/) are the source of truth; every requirement has a test.

## Install
Python 3.8 or newer. Plain `pip` works:
```bash
pip install agentplaykit            # once released
pip install -e ".[dev]"             # from a clone, for development
```

## Try it
```bash
pip install -e .                                   # from a clone (PyPI release pending)
agentplaykit play                                  # built-in demo, no API key needed
agentplaykit play examples/guess/scenario.yaml     # a custom world + agent from plain .py files
agentplaykit play examples/ox-chat/scenario.yaml   # two agents play OX and chat between moves
agentplaykit check examples/guess/scenario.yaml    # validate without running
agentplaykit env list                              # available worlds
agentplaykit doctor                                # check your setup
```
Every move, message and cost lands in a JSONL log under `runs/`.

A scenario is one YAML file; swap an agent by changing its `use` line:
```yaml
agentplay: 1
name: ox-demo
seed: 7
world: {use: ox}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
```
A new world (`examples/guess/guess_world.py`) is under 50 lines and a new agent (`bisect_agent.py`) under 30, with no framework changes.

## Use real AI models
Any model can play, hosted or local. Change the agent's `use` line:

| `use` | Connects to |
|---|---|
| `openai_compat` | Any OpenAI-compatible API: OpenAI, OpenRouter, and local servers (Ollama, LM Studio, vLLM, llama.cpp) |
| `anthropic` | Claude via the Anthropic SDK (`pip install "agentplaykit[anthropic]"`) |
| `command` | Any program, in any language, reading and writing JSON lines |
| `http` | Any agent behind a URL |
| `mcp` | A tool on an MCP server (`pip install "agentplaykit[mcp]"`, Python 3.10+) |

```yaml
- id: x
  use: openai_compat
  config: {base_url: "http://localhost:11434/v1", model: "llama3.2"}   # local Ollama, free
```
Keys come from environment variables (`api_key_env: OPENROUTER_API_KEY`), never from the scenario.
Every call's tokens and cost are logged; runs stop at `max_cost_usd` (default $1). Set `price`
per model for exact costs. See `examples/ox-llm/scenario.yaml` and `examples/command-agent/`.

## Score and compare
Add evaluators to a scenario; they read only the finished log, so agents can never touch them:
```yaml
evaluators:
  - {use: outcome, config: {agent: x}}                 # did x win?
  - {use: judge, config: {rubric: "Did x explain its moves?", agent: {use: openai_compat, config: {...}}}}
```
Run many seeds and get a summary (pass rate, steps, cost, spread):
```bash
agentplaykit play examples/treasure/scenario.yaml --runs 20
```
Check your own world or agent against the specs before sharing it:
```bash
agentplaykit test my_world.py
agentplaykit test my_agent.py --world ox
```

## Develop
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```
(`uv` works too: `uv venv && uv pip install -e ".[dev]"`.)

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
