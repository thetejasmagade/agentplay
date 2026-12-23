# Scenario file

A scenario is one YAML file that names a world, its agents, its limits and how runs are scored.
`agentplaykit check FILE` reports every problem in it without running anything.

```yaml
agentplay: 1
name: my-game
description: optional text
seed: 7
world: {use: tic-tac-toe, config: {}}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: ollama, name: my-model, config: {model: "qwen2.5:3b"}, wrap: [format_hints]}
limits:
  max_steps: 200
  max_seconds: 600
  max_cost_usd: 1.0
  max_illegal: 3
  max_message_chars: 500
  max_messages_per_turn: 3
  max_tokens: 200000
  count_rejected_steps: true
log: {path: runs/my-game.jsonl}
evaluators:
  - {use: outcome, config: {agent: x}}
```

```text
ok: my-game (world tic-tac-toe; agents x, o)
```

## Top-level fields

| Field | Default | What it is |
| --- | --- | --- |
| `agentplay` | required | the scenario format's version: `1` |
| `name` | required | lowercase letters, digits, `-` and `_`, starting with a letter or digit; used in log names |
| `description` | none | any text |
| `seed` | `0` | the run's seed; `--runs N` plays this seed and the N-1 after it |
| `world` | required | the world: `use` and `config`, or `file` |
| `agents` | required, unless `tournament` is set | one entry per seat in the world |
| `tournament` | none | entrants that take turns in the seats; see below |
| `limits` | see below | when a run stops |
| `log` | `{path: runs/<name>-<seed>.jsonl}` | `path` must end in `.jsonl` |
| `evaluators` | none | how runs are scored, after they end |

## `world`

| Field | What it is |
| --- | --- |
| `use` | the world's name or file; see [how `use` is found](#how-use-is-found) |
| `config` | the world's settings; each world's guide lists them |
| `file` | a YAML file that holds `use` and `config`, relative to the scenario |

## `agents`

| Field | What it is |
| --- | --- |
| `id` | the seat in the world, such as `x` or `white`; required |
| `use` | the agent's name or file |
| `config` | the agent's settings; see [Agent settings](agent-settings.md) |
| `name` | the label in reports (default: its `use` and model) |
| `wrap` | [wrappers](wrappers.md) to add, such as `[format_hints]` or `[memory]` |
| `file` | a YAML file that holds the other fields, relative to the scenario |

## `tournament`

Instead of `agents`, a tournament lists entrants and plays every pairing on both sides. See
[Compare agents](reports.md#run-a-tournament).

| Field | Default | What it is |
| --- | --- | --- |
| `roles` | required | the seats to fill, such as `[x, o]` |
| `entrants` | required | agents as in `agents`, with a `name` and without an `id` |
| `games` | `2` | games per seating |
| `max_total_cost_usd` | none | stop starting new games once this much is spent |

## `limits`

`null` turns a limit off.

| Limit | Default | When it is reached |
| --- | --- | --- |
| `max_steps` | `200` | the run ends: `step_limit` |
| `max_seconds` | `600` | the run ends: `time_limit` |
| `max_cost_usd` | `1.0` | the run ends: `budget_exceeded` |
| `max_illegal` | `3` | rejected moves in a row by one agent before it forfeits |
| `max_message_chars` | `500` | a longer message is dropped, and its sender is told why |
| `max_messages_per_turn` | `3` | messages past this many in one turn are dropped |
| `max_tokens` | `200000` | the run ends: `budget_exceeded`; counts only when an agent's cost is not known |
| `count_rejected_steps` | `true` | `false`: `max_steps` counts only accepted moves |

`play --max-steps N` and `--max-cost USD` override the first and third for one run.

## `evaluators`

| Field | What it is |
| --- | --- |
| `use` | `outcome`, `behaviour`, `strategy`, `judge`, or a `.py` file |
| `config` | the evaluator's settings |
| `id` | a label for its result (default: its `use`) |
| `file` | a YAML file that holds the other fields |

See [Score runs with evaluators](../tutorials/evaluate.md).

## How `use` is found

In this order; the first match wins:

1. A file next to the scenario, such as `my_world.py`, `my_world.py:Maze`, or a world file
   such as `prisoners.yaml` ([Worlds without code](worlds-without-code.md)).
2. A short name from `@register` or from the nearest `agentplaykit.yaml`.
3. An installed plugin (entry points `agentplaykit.envs`, `agentplaykit.agents`,
   `agentplaykit.evaluators`, `agentplaykit.wrappers`).
4. A built-in name.

| Kind | Built-in names |
| --- | --- |
| worlds | `blank`, `browser`, `chess`, `http`, `openspiel/<game>`, `rps`, `sandbox`, `tic-tac-toe`, `workspace` |
| agents | `anthropic`, `chat_api`, `claude`, `command`, `deepseek`, `gemini`, `groq`, `http`, `huggingface`, `human`, `mcp`, `mistral`, `ollama`, `openai`, `openrouter`, `together`, `transformers` |
| scripted agents | `scripted/biased`, `scripted/chess`, `scripted/lines`, `scripted/minimax`, `scripted/random`, `scripted/shell`, `testkit/sloppy` |
| wrappers | `format_hints`, `instructions`, `memory` |
| evaluators | `behaviour`, `judge`, `outcome`, `strategy` |

An unknown name gets a "did you mean" hint:

```text
error: unknown world "tic-tac-tow": not a file, or a local, installed or built-in name (s.yaml:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list` [config.invalid]
```

## A project file

Give your own worlds, agents, evaluators and wrappers short names in `agentplaykit.yaml` at
your project root:

```yaml
envs:
  maze: "worlds/maze.py:Maze"
agents:
  greedy: "agents/greedy.py"
```

Then `world: {use: maze}` works in any scenario below that folder, and `agentplaykit env list`
shows it:

```text
maze         local    .../agentplaykit.yaml
```

The sections are `envs`, `agents`, `evaluators` and `wrappers`.

## Split a large scenario

Keep parts in their own files with `file`:

```yaml
world: {file: parts/world.yaml}
agents:
  - {file: parts/x.yaml}
  - {id: o, use: scripted/random}
```

## Never put keys in a scenario

`agentplaykit check` refuses fields such as `api_key` or `token`:

```text
error: secret in scenario (key.yaml:agents[1].config.api_key) -> remove it and set api_key_env to the name of an environment variable that holds it [config.invalid]
```

Name the environment variable instead: `api_key_env: OPENROUTER_API_KEY`.

Details: [SPEC-005](../specs/SPEC-005-scenario.md) and
[`scenario.schema.json`](https://github.com/thetejasmagade/agentplay/blob/master/specs/schemas/scenario.schema.json).
