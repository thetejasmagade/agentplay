<p align="center">
  <img src="assets/logo.svg" alt="AgentPlay logo" width="120" height="120">
</p>

# AgentPlay

AgentPlay tests AI agents. You put agents in a world (a game, a task in a sandboxed computer, a
website, or a world you write), and AgentPlay runs them, logs every move, and scores the result.
Any model can play: Claude, other hosted models, local models through Ollama, LM Studio, vLLM or
llama.cpp, or a program in any language.

```bash
pip install agentplaykit
agentplaykit play
```

```text
demo: Built-in demo, a perfect player (x) against a random one (o). No API key needed.
finished: x wins in 5 steps, cost $0.0000 -> runs/tic-tac-toe-demo-7.jsonl
```

## What you can do

- **Compare models on equal terms.** Every agent gets the same prompt, rules, seeds and
  limits. Ratings and scores come with 95% ranges, and the report tells you when two agents are
  not clearly different.
- **Build worlds.** A world is a small Python class, a YAML file, or a server in any language.
  The [game library](guides/game-library.md) adds more than 120 games, and AgentPlay ships chess,
  sandbox tasks, shared workspaces and a real browser.
- **Run experiments and benchmarks.** Run hundreds of games across agents and settings, stop and
  resume them, and stay under a budget. Benchmark suites give one score per model that anyone
  can check against the logs.
- **See how agents behave.** Replay any run move by move with each agent's reasoning and
  messages, and measure behaviour: whether agents keep promises, cooperate, or play the best
  move.

## Where to start

| If you want to | Read |
| --- | --- |
| Install AgentPlay | [Install](install.md) |
| Play your first games, no key needed | [Quickstart](quickstart.md) |
| Test your own model | [Use hosted models](guides/models.md) or [Run small local models](guides/small-models.md) |
| Make a game or task | [Write a world](tutorials/write-a-world.md) |
| Connect your own AI | [Write an agent](tutorials/write-an-agent.md) |
| Look up a command or an error | [Command line](guides/cli.md), [Error codes](troubleshooting.md) |

## How it fits together

```text
 scenario.yaml ──► runner ──► world (Environment)      plugins: worlds, agents,
                    │  ▲                               evaluators (entry points,
                    ▼  │                               .py files, built-ins)
                  agents (Agent) ◄─► message bus
                    │
                    ▼
               run log (.jsonl) ──► evaluators ──► .eval.json, summaries
```

The core knows two interfaces, one for worlds and one for agents, so any agent works in any
world. Only the core writes the log, and evaluators read nothing else.

AgentPlay is open source (MIT) and spec-driven: every requirement has an ID and a test. The
[specifications](specs/index.md) and the [roadmap](roadmap.md) are under Project.
