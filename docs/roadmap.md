# Vision and roadmap

## Vision

**AgentPlay is a model-agnostic simulation and benchmarking platform that allows developers to
build environments, connect AI agents, run experiments, and evaluate their intelligence,
strategies, and behaviour.**

- **Model-agnostic:** no AI vendor is built into the core. Every model gets the same prompt, rules
  and limits, so results can be compared fairly
  ([ADR-0003](adr/0003-model-neutral.md)).
- **Build environments:** a world is a small Python class: who acts, what each agent sees, which
  moves are legal, and what happens. Worlds load from a file, a project or an installed plugin.
- **Connect AI agents:** hosted models, local models, any program in any language, or your own
  Python class.
- **Run experiments:** seeds, repeated runs, tournaments, budgets, live watching and replays,
  all from one scenario file.
- **Evaluate intelligence, strategies and behaviour:** outcomes and pass rates, ratings with
  confidence intervals, full move-by-move logs, and judges that tag behaviour.

## Where AgentPlay stands

| Pillar | Available now | Still to build |
| --- | --- | --- |
| **Model-agnostic** | `chat_api` for any OpenAI-compatible API; presets for OpenAI, OpenRouter, Groq, DeepSeek, Gemini, Mistral, Together, Hugging Face, Claude and Ollama; `anthropic` (installed by default); `transformers` for local models; `command`, `http` and `mcp` for any program; constrained output and `model check` for small models; `serve:` to run Ollama, vLLM or llama.cpp in a container for one run | Images in observations for vision models; adapters for agent frameworks |
| **Build environments** | A small world interface and world helpers, `agentplaykit new`, worlds from files and plugins, a test kit with sloppy models; built-in tic-tac-toe, rock-paper-scissors, chess, blank and sandbox (Docker) worlds; scripted chess opponents at three levels; debate, negotiation and trust examples; 120+ OpenSpiel games, with hidden information, chance and cooperation; worlds without code: games of choices, quizzes and conversations in one YAML file; workspaces, where agents share one isolated computer on any task; browser tasks on local sites or allowed real ones; worlds over HTTP, in any language | Formulas in world files; board and story worlds without code; computer opponents and move analysis for OpenSpiel games; PettingZoo environments |
| **Connect AI agents** | The same prompt for every model, chat between agents, limits, retries and forfeits; wrappers for memory, instructions and format hints; lenient reading of imperfect replies, the same for every model; playing a world yourself, in the terminal or the browser (`play --human`) | Nothing planned yet |
| **Run experiments** | Scenarios, seeds, `--runs N`, tournaments, cost budgets, live view, replays, sandboxed tasks; experiment files that sweep agents, worlds, settings and seeds, in parallel and resumable | Running workers on other machines; stopping a cell early once results are clear |
| **Evaluate intelligence** | Outcomes, pass rates, ratings with intervals (Bradley–Terry), leaderboards; versioned benchmark suites with a combined score, verification and static leaderboards; the `agentplay-web-basics` browser benchmark | Held-out seeds; publishing boards to the Hugging Face Hub |
| **Evaluate strategy** | Move-by-move analysis with accuracy, regret and blunders (tic-tac-toe exactly, chess approximately); openings, learning over a series of games and exploiting a weak opponent | Analysts for more worlds; strategy summaries in words |
| **Evaluate behaviour** | Behaviour metrics from logs (illegal moves, recovery, forfeits, messages); labels a world reports; says versus does, judged with agreement between judges; consistency across runs; who changed what in a workspace; findings with steps to reproduce in browser tasks | Behaviour labels for more worlds |

## Released

| Version | What it added | Guide | Details |
| --- | --- | --- | --- |
| v0.1 | The engine: worlds, agents, runner, message bus, scenarios, registry, CLI, run log, evaluators | [how it works](guides/how-it-works.md) | [SPEC-001](specs/SPEC-001-environment.md) to [SPEC-011](specs/SPEC-011-security.md) |
| v0.2 | The tic-tac-toe world renamed from `ox` |  | [ADR-0006](adr/0006-rename-ox-to-tic-tac-toe.md) |
| v0.3 | Provider presets: `use: openai`, `gemini`, `ollama` and more, with only `model` to set | [guide](guides/models.md) | [ADR-0005](adr/0005-provider-presets.md) |
| v0.4 | The viewer: replays and live watching in the browser | [guide](guides/viewer.md) | [SPEC-012](specs/SPEC-012-viewer.md) |
| v0.5 | Reports, tournaments and ratings | [guide](guides/reports.md) | [SPEC-013](specs/SPEC-013-reports.md) |
| v0.6 | Sandbox worlds: real tasks in locked-down containers | [guide](guides/sandbox.md) | [SPEC-014](specs/SPEC-014-sandbox.md) |
| v0.7 | `chat_api`, the generic agent for any OpenAI-compatible API | [guide](guides/models.md) | [SPEC-009](specs/SPEC-009-adapters.md) |
| v0.8 | Hugging Face models: hosted (`huggingface`) and local (`transformers`) | [guide](guides/small-models.md) | [SPEC-015](specs/SPEC-015-hugging-face.md) |
| v0.9 | Build your own: agent wrappers, world helpers, `agentplaykit new` and the sloppy model | [guide](guides/world-helpers.md) | [SPEC-016](specs/SPEC-016-agent-wrappers.md), [SPEC-017](specs/SPEC-017-world-helpers.md), [SPEC-018](specs/SPEC-018-scaffolding-and-sloppy-model.md) |
| v0.10 | Experiments: scenarios × agents × settings × seeds from one file, parallel and resumable | [guide](guides/experiments.md) | [SPEC-019](specs/SPEC-019-experiments.md) |
| v0.11 | Errors and diagnostics: a code, a plain sentence and a fix for every problem, everywhere | [guide](troubleshooting.md) | [SPEC-023](specs/SPEC-023-errors-and-diagnostics.md) |
| v0.12 | Benchmarks: versioned suites, one comparable score with intervals, verification and leaderboards | [guide](guides/benchmarks.md) | [SPEC-020](specs/SPEC-020-benchmark-suites.md) |
| v0.13 | Chess: a built-in chess world with the full rules, talk between players and a board in the viewer | [guide](guides/chess.md) | [SPEC-024](specs/SPEC-024-chess.md) |
| v0.14 | Behaviour and strategy: behaviour metrics from logs, judged consistency, and move-by-move analysis with blunders | [guide](guides/behaviour.md) | [SPEC-021](specs/SPEC-021-behaviour-metrics.md), [SPEC-022](specs/SPEC-022-strategy-analysis.md) |
| v0.15 | Small models and chess opponents: constrained output, lenient reading, `model check`, and `scripted/chess` at three levels | [guide](guides/small-models.md) | [SPEC-025](specs/SPEC-025-small-model-reliability.md), [SPEC-026](specs/SPEC-026-chess-opponents.md) |
| v0.16 | Play it yourself: a `human` agent for any world, in the terminal or by clicking in the browser | [guide](guides/play-yourself.md) | [SPEC-027](specs/SPEC-027-human-play.md) |
| v0.17 | Game library: OpenSpiel's 120+ games as worlds, eight of them with written rules | [guide](guides/game-library.md) | [SPEC-028](specs/SPEC-028-openspiel-games.md) |
| v0.18 | Worlds without code: games of choices, quizzes and conversations in one YAML file | [guide](guides/worlds-without-code.md) | [SPEC-029](specs/SPEC-029-worlds-without-code.md) |
| v0.19 | Shared workspace: agents in one isolated computer on any task, with who changed what and hidden checks | [guide](guides/workspaces.md) | [SPEC-030](specs/SPEC-030-shared-workspace.md) |
| v0.20 | The browser world: a real headless browser on a local site, or on real sites you allow, with hidden checks | [guide](guides/browser.md) | [SPEC-031](specs/SPEC-031-browser-world.md) |
| v0.21 | Claude by default: the Anthropic SDK installed with AgentPlay, and a `claude` preset | [guide](guides/models.md) | [ADR-0014](adr/0014-anthropic-by-default.md) |
| v0.22 | Web benchmark: `agentplay-web-basics`, ten browser tasks with one score per model | [guide](guides/web-benchmark.md) | [SPEC-032](specs/SPEC-032-web-benchmark.md) |
| v0.23 | Models in containers: `serve:` starts Ollama, vLLM or llama.cpp for a run and removes it afterwards | [guide](guides/model-containers.md) | [SPEC-033](specs/SPEC-033-model-containers.md) |
| v0.24 | Worlds over HTTP: a game or simulator in any language, with `world serve` and `test <url>` | [guide](guides/http-worlds.md) | [SPEC-034](specs/SPEC-034-worlds-over-http.md) |
| v0.24.1 | `agentplaykit path --add`, when only `python -m agentplaykit` works | [guide](install.md#agentplaykit-is-not-recognized-as-a-command) |  |
| v0.24.2 | The examples ship in the package: `agentplaykit example` | [guide](quickstart.md) |  |
| v0.24.3 | The `anthropic` agent with no credentials ends `aborted` with `provider.auth`, instead of losing by forfeit | [guide](troubleshooting.md#provider.auth) |  |

The [changelog](https://github.com/thetejasmagade/agentplay/blob/master/CHANGELOG.md) lists
every change.

## Next

Each release starts with a spec, as every part of AgentPlay does. The "Still to build" column
above lists what is planned for each pillar; beyond that:

- Minecraft, built on worlds over HTTP.
- Training data from logs, and publishing results to the Hugging Face Hub.

The order may change with feedback.
