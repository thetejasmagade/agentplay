# Command line

Every command, with every option. Run `agentplaykit COMMAND --help` for the same list in the
terminal.

| To | Run |
| --- | --- |
| play a scenario, many seeds, or a tournament | [`play`](#play) |
| watch a run live or replay it | [`play --live`](#play), [`view`](#view) |
| compare agents across runs | [`report`](#report) |
| find problems in a scenario or world file | [`check`](#check) |
| check a world, an agent or a world server | [`test`](#test) |
| run many scenarios, agents and settings | [`experiment`](#experiment) |
| score an agent on a benchmark | [`bench`](#bench) |
| find the best settings for a small model | [`model check`](#model-check) |
| serve a model in a container | [`model serve`](#model-serve) |
| start a world, agent, workspace or browser task | [`new`](#new) |
| copy the examples | [`example`](#example) |
| check the installation | [`doctor`](#doctor), [`path`](#path) |

## Options for every command

These go before the command, as in `agentplaykit --debug play s.yaml`:

| Option | What it does |
| --- | --- |
| `--version`, `-V` | print the version |
| `--debug` | show tracebacks on errors |

## `play`

Run a scenario (no argument: a built-in demo).

```text
agentplaykit play [--seed SEED] [--out OUT] [--max-steps MAX_STEPS] [--max-cost MAX_COST] [--runs RUNS] [--live] [--human [ID]] [--no-open] [scenario]
```

| Argument | What it does |
| --- | --- |
| `scenario` | scenario YAML file |
| `--seed SEED` | override the scenario seed |
| `--out OUT` | log file path (default runs/<name>-<seed>.jsonl) |
| `--max-steps MAX_STEPS` | override limits.max_steps |
| `--max-cost MAX_COST` | override limits.max_cost_usd (USD) |
| `--runs RUNS` | run N episodes (seeds base..base+N-1) and print a summary; --out is then a directory |
| `--live` | watch the run live in your browser |
| `--human ID` | play agent ID yourself (default: the first agent), in the terminal or with --live in the browser |
| `--no-open` | with --live: print the address only; for a tournament: do not open the report |

Guide: [Quickstart](../quickstart.md), [Play it yourself](play-yourself.md), [Compare agents](reports.md) for tournaments.

## `view`

Replay a run log or summary in your browser.

```text
agentplaykit view [--out OUT] [--no-open] [--live] path
```

| Argument | What it does |
| --- | --- |
| `path` | a run log (.jsonl) or a summary (-summary.json) |
| `--out OUT` | where to write the page (default: next to the input, .html) |
| `--no-open` | write the page without opening it |
| `--live` | follow a log that is still being written |

Guide: [Watch and replay](viewer.md).

## `report`

Compare agents across run logs (ratings, costs).

```text
agentplaykit report [--out OUT] [--no-open] [--no-pages] paths [paths ...]
```

| Argument | What it does |
| --- | --- |
| `paths` | run logs (.jsonl), -summary.json files, or folders of logs |
| `--out OUT` | folder for report.json and report.html (default: the logs') |
| `--no-open` | write the report without opening it |
| `--no-pages` | do not write a replay page for each run |

Guide: [Compare agents](reports.md).

## `check`

Validate a scenario without running or importing code.

```text
agentplaykit check scenario
```

| Argument | What it does |
| --- | --- |
| `scenario` | scenario YAML file |

Guide: [Scenario file](scenarios.md), [Worlds without code](worlds-without-code.md).

## `env`

Worlds.

### `env list`

List available worlds.

```text
agentplaykit env list [{openspiel}]
```

| Argument | What it does |
| --- | --- |
| `family` | openspiel: list every OpenSpiel game |

Guide: [Game library](game-library.md).

## `test`

Check a world or agent file against the specs.

```text
agentplaykit test [--world WORLD] [--seeds SEEDS] [--sloppy] plugin
```

| Argument | What it does |
| --- | --- |
| `plugin` | .py file defining Environment or Agent subclasses, a world file (.yaml), a world server's URL, or a scenario with an http world |
| `--world WORLD` | world for agent checks (name or .py file) |
| `--seeds SEEDS` | seeds to try (default 5) |
| `--sloppy` | play worlds against models that make mistakes |

Guide: [Write a world](../tutorials/write-a-world.md), [World helpers](world-helpers.md#test-it-against-sloppy-models), [Worlds over HTTP](http-worlds.md).

## `world`

World servers (SPEC-034).

### `world serve`

Serve a Python world over the HTTP protocol.

```text
agentplaykit world serve [--port PORT] [--config CONFIG] [--verbose] world
```

| Argument | What it does |
| --- | --- |
| `world` | a world name (tic-tac-toe), MODULE:Class or FILE.py:Class |
| `--port PORT` | port on 127.0.0.1 (default 8765) |
| `--config CONFIG` | the world's config as JSON |
| `--verbose` | print each request |

Guide: [Worlds over HTTP](http-worlds.md).

## `experiment`

Run many scenarios, agents, settings and seeds from one file.

```text
agentplaykit experiment [--out OUT] [--workers WORKERS] [--stop-on-error] [--fresh] {plan,run,status} target
```

| Argument | What it does |
| --- | --- |
| `action` |  |
| `target` | the experiment file (plan, run) or its folder under --out (status) |
| `--out OUT` | where experiments go (default runs) |
| `--workers WORKERS` | games played at once, in separate processes |
| `--stop-on-error` | stop starting runs after a failed run |
| `--fresh` | start over in a new folder instead of resuming |

Guide: [Run experiments](experiments.md).

## `bench`

Score agents on benchmark suites, and build leaderboards.

### `bench lock`

Hash a suite and measure its anchors.

```text
agentplaykit bench lock [--workers WORKERS] suite
```

| Argument | What it does |
| --- | --- |
| `suite` | a built-in suite's name, a suite folder or its suite.yaml |
| `--workers WORKERS` | games played at once |

Guide: [Run a benchmark](benchmarks.md#make-your-own-suite).

### `bench run`

Score one agent on a suite.

```text
agentplaykit bench run --agent AGENT [--name NAME] [--out OUT] [--workers WORKERS] [--budget BUDGET] suite
```

| Argument | What it does |
| --- | --- |
| `suite` | a built-in suite's name, a suite folder or its suite.yaml |
| `--agent AGENT` | the agent: a reference (bot.py:Bot), a mapping ({use: ollama, config: {model: qwen2.5:3b}}) or a YAML file holding one |
| `--name NAME` | the agent's name on the board (default: its model) |
| `--out OUT` | where results go (default runs) |
| `--workers WORKERS` | games played at once |
| `--budget BUDGET` | stop starting runs after this many USD |

Guide: [Run a benchmark](benchmarks.md).

### `bench verify`

Recompute a submission's scores from its logs.

```text
agentplaykit bench verify [--suite SUITE] submission
```

| Argument | What it does |
| --- | --- |
| `submission` | submission.json or its folder |
| `--suite SUITE` | the suite's folder, to check site hashes when it is not built in (WEB-011) |

Guide: [Run a benchmark](benchmarks.md#check-a-submission).

### `bench board`

Build a leaderboard page from submissions.

```text
agentplaykit bench board [--out OUT] submissions [submissions ...]
```

| Argument | What it does |
| --- | --- |
| `submissions` | submission.json files or their folders |
| `--out OUT` | folder to write (default board) |

Guide: [Run a benchmark](benchmarks.md#build-a-leaderboard).

## `model`

Check how reliably a model plays, and serve models in containers.

### `model check`

Play short games in three settings and recommend one (SPEC-025).

```text
agentplaykit model check --agent AGENT [--games GAMES] [--worlds WORLDS] [--out OUT] [--workers WORKERS] [--budget BUDGET]
```

| Argument | What it does |
| --- | --- |
| `--agent AGENT` | the agent: a reference (bot.py:Bot), a mapping ({use: ollama, config: {model: qwen2.5:3b}}) or a YAML file holding one |
| `--games GAMES` | games per world per setting (default 2) |
| `--worlds WORLDS` | worlds to play, separated by commas (default tic-tac-toe,rps,chess) |
| `--out OUT` | where logs go (default runs/model-check) |
| `--workers WORKERS` | games played at once |
| `--budget BUDGET` | stop starting games after this many USD |

Guide: [Use small local models](small-models.md).

### `model serve`

Start an agent's model container and print its base_url (SPEC-033).

```text
agentplaykit model serve agent
```

| Argument | What it does |
| --- | --- |
| `agent` | an agent with serve: a mapping ({use: ollama, config: {model: llama3.2, serve: {engine: ollama}}}) or a YAML file holding one |

Guide: [Run models in containers](model-containers.md).

### `model ps`

List running model containers.

```text
agentplaykit model ps [--runtime {auto,docker,podman}]
```

| Argument | What it does |
| --- | --- |
| `--runtime RUNTIME` | which runtime |

Guide: [Run models in containers](model-containers.md).

### `model stop`

Stop model containers by key, or all.

```text
agentplaykit model stop [--runtime {auto,docker,podman}] [--all] [key]
```

| Argument | What it does |
| --- | --- |
| `--runtime RUNTIME` | which runtime |
| `key` | the serving key (or its start) from model ps |
| `--all` | stop every model container |

Guide: [Run models in containers](model-containers.md).

### `model prune`

Remove leftover model containers (and, with --cache, the model cache).

```text
agentplaykit model prune [--runtime {auto,docker,podman}] [--cache] [--yes]
```

| Argument | What it does |
| --- | --- |
| `--runtime RUNTIME` | which runtime |
| `--cache` | also remove the model cache |
| `--yes` | do not ask before removing |

Guide: [Run models in containers](model-containers.md).

## `new`

Create a working world, agent, wrapper, workspace or browser task.

```text
agentplaykit new [--dir DIR] [--http] [--kind {matrix,quiz,conversation}] {world,agent,wrapper,workspace,browser} name
```

| Argument | What it does |
| --- | --- |
| `kind` | what to create |
| `name` | a lowercase name, such as auction |
| `--dir DIR` | folder to create (default: the name) |
| `--http` | a world server in Python (standard library only) and its scenario (SPEC-034) |
| `--kind WORLD_KIND` | a world file with no code: a game of choices, a quiz or a conversation |

Guide: [Write a world](../tutorials/write-a-world.md), [Write an agent](../tutorials/write-an-agent.md), [Workspaces](workspaces.md), [Browser tasks](browser.md).

## `sandbox`

Sandbox containers.

### `sandbox prune`

Remove leftover sandbox containers.

```text
agentplaykit sandbox prune [--runtime {auto,docker,podman}]
```

| Argument | What it does |
| --- | --- |
| `--runtime RUNTIME` | which runtime |

Guide: [Sandbox tasks](sandbox.md).

## `workspace`

Give a workspace commands, or list and remove them.

### `workspace list`

The workspaces on this machine.

```text
agentplaykit workspace list [--runtime {auto,docker,podman}]
```

| Argument | What it does |
| --- | --- |
| `--runtime RUNTIME` | which runtime |

Guide: [Workspaces](workspaces.md#giving-commands-yourself).

### `workspace exec`

Run one command in a running workspace.

```text
agentplaykit workspace exec [--member MEMBER] [--runtime {auto,docker,podman}] [--root] RUN ...
```

| Argument | What it does |
| --- | --- |
| `RUN` | the run's log path, or its workspace ID |
| `--member MEMBER` | in apart mode: whose copy |
| `--runtime RUNTIME` | which runtime |
| `--root` | run it as root |
| `command` | -- COMMAND |

### `workspace shell`

Open a shell in a running workspace.

```text
agentplaykit workspace shell [--member MEMBER] [--runtime {auto,docker,podman}] [--root] RUN
```

| Argument | What it does |
| --- | --- |
| `RUN` | the run's log path, or its workspace ID |
| `--member MEMBER` | in apart mode: whose copy |
| `--runtime RUNTIME` | which runtime |
| `--root` | open it as root |

### `workspace rm`

Remove a kept workspace.

```text
agentplaykit workspace rm [--member MEMBER] [--runtime {auto,docker,podman}] RUN
```

| Argument | What it does |
| --- | --- |
| `RUN` | the run's log path, or its workspace ID |
| `--member MEMBER` | in apart mode: whose copy |
| `--runtime RUNTIME` | which runtime |

## `example`

List the examples, or copy one into this folder to run it.

```text
agentplaykit example [--all] [--dir DIR] [NAME ...]
```

| Argument | What it does |
| --- | --- |
| `NAME` | examples to copy |
| `--all` | copy every example |
| `--dir DIR` | folder to copy into (default: examples) |

Guide: [Quickstart](../quickstart.md).

## `path`

Make `agentplaykit` work as a command by itself (put it on PATH).

```text
agentplaykit path [--add]
```

| Argument | What it does |
| --- | --- |
| `--add` | add the command's folder to your PATH for new terminals |

Guide: [Install](../install.md).

## `doctor`

Check this installation.

```text
agentplaykit doctor
```

Guide: [Install](../install.md).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success: the run ended and its log was written (also for forfeits and limits) |
| 1 | Run problem: the world crashed or a provider failed (`world_error`, `aborted`) |
| 2 | Usage or scenario error |
| 3 | Environment problem (see `agentplaykit doctor`) |

## Error messages

Every mistake is reported in one line that names the file, the field, the fix and an error code:

```text
error: unknown world "tic-tac-tow": not a file, or a local, installed or built-in name (s.yaml:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list` [config.invalid]
```

[Error codes](../troubleshooting.md) explains every code in square brackets.
