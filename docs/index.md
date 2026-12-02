<p align="center">
  <img src="assets/logo.svg" alt="AgentPlay logo" width="120" height="120">
</p>

# AgentPlay

**A model-agnostic simulation and benchmarking platform that allows developers to build environments, connect AI agents, run experiments, and evaluate their intelligence, strategies, and behaviour.**

- **Build environments.** A world is a small Python class; load it from a file, a project or a
  plugin. A new world takes under 50 lines and a new agent under 30, with no framework changes.
- **Connect AI agents.** Every model gets the same prompt, rules and limits, and agents can
  talk to each other.
- **Run experiments.** Seeds, repeated runs, tournaments, budgets, live watching and replays,
  from one scenario file.
- **Evaluate intelligence, strategies and behaviour.** Outcomes, pass rates, ratings with
  confidence intervals, benchmark suites with one comparable score and a leaderboard,
  move-by-move logs and judge-tagged behaviour, all scored by code outside the agent.

Any AI can play: hosted models from any vendor, local models (Ollama, LM Studio, vLLM,
llama.cpp), or a program in any language.

```bash
pip install agentplaykit
agentplaykit play          # a built-in demo game, no API key needed
```

Start with the [Quickstart](quickstart.md), then [write a world](tutorials/write-a-world.md)
or [write an agent](tutorials/write-an-agent.md).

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

The core knows only two interfaces, one for worlds and one for agents, so any agent works in
any world. Only the core writes the log, and evaluators read nothing else.

## Project status

AgentPlay is spec-driven: every requirement has an ID and a test, and the
[specifications](specs/index.md) on this site are the ones in the repository. See the
[vision and roadmap](roadmap.md) for what is available now and what comes next.
