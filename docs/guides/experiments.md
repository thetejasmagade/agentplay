# Run experiments

An **experiment** plays many games from one file: several scenarios, agents, settings and
seeds, in parallel, with a cost estimate first and one report at the end. You can stop it and
carry on later.

## Try the example

The example seats three scripted players in every seating of a tic-tac-toe game, and compares
two values of `limits.max_illegal`. It needs no model and no key:

```bash
agentplaykit example experiment tic-tac-toe-chat
```

```yaml
--8<-- "examples/experiment/tic-tac-toe.yaml"
```

The experiment's `scenarios` path points to the tic-tac-toe example, which is why the command
copies both.

## Plan, run, report

See what will run, and what it may cost, without playing anything:

```bash
agentplaykit experiment plan examples/experiment/tic-tac-toe.yaml
```

```text
experiment tic-tac-toe-players: 12 cells, 120 runs, 120 left -> runs/tic-tac-toe-players
  tic-tac-toe-chat x=minimax o=random max_illegal=3  (10 runs)
  tic-tac-toe-chat x=minimax o=random max_illegal=5  (10 runs)
  tic-tac-toe-chat x=minimax o=random+memory max_illegal=3  (10 runs)
  ...
  tic-tac-toe-chat x=random+memory o=random max_illegal=5  (10 runs)
cost: at most $120.00 for the runs left (each run's max_cost_usd)
      no earlier runs to estimate the expected cost from
      the experiment stops starting runs at $1.00
```

Each combination of scenario, seating and setting values is a **cell**, and each cell plays every
seed. The "at most" figure adds up each run's `limits.max_cost_usd`. `max_total_cost_usd` stops
the experiment much earlier. `agentplaykit check` on the experiment file checks every generated
scenario, also without playing.

Run it, four games at a time:

```bash
agentplaykit experiment run examples/experiment/tic-tac-toe.yaml --workers 4
```

```text
...
  tic-tac-toe-chat x=random+memory o=random max_illegal=5 seed 16: finished
done 120, failed 0, not played 0; cost $0.0000 -> runs/tic-tac-toe-players/experiment.json
```

Then report on every run:

```bash
agentplaykit report runs/tic-tac-toe-players
```

```text
tic-tac-toe 1 · 120 rated games
  #  competitor     games  score rate          rating (95%)         cost/game
  1  minimax           80  0.97 (0.91-0.99)    1943 (1858-2095)     $0.0000
  2  random            80  0.26 (0.18-0.37)    1341 (1287-1386)     $0.0000
  3  random+memory     80  0.26 (0.18-0.37)    1341 (1281-1395)     $0.0000
  These runs come from 12 scenarios; different limits or rules make results less comparable.
  random and random+memory: intervals overlap, not clearly different
...
report -> runs/tic-tac-toe-players/report.html
```

`report.html` and `report.json` also have an **Experiment** section. For each varied setting it
shows each value's results per competitor: rating or pass rate with intervals, runs, cost and
steps. Here `max_illegal: 3` and `max_illegal: 5` give the same results, since scripted players
never send an illegal move. [Compare agents](reports.md) explains the rest of the report.

To compare models, put them in `entrants`, for example
`{name: qwen-3b, use: ollama, config: {model: "qwen2.5:3b"}}`.

## What the file can say

| Key | Meaning |
| --- | --- |
| `experiment` | The experiment's name, also its folder under `--out` |
| `scenarios` | Scenario files, relative to the experiment file |
| `seeds` | A count N (each scenario's own seed and the N-1 after it), or a list of exact seeds |
| `entrants` | Named agents (`name`, `use`, `config`, `wrap`) to seat in the scenarios' roles |
| `seating` | `fixed` (the scenarios' own agents, the default), `all` (every seating of distinct entrants, as tournaments do), or `each` (every entrant in every role, against the scenario's other agents) |
| `vary` | A setting path to a list of values. Paths go into the scenario: `world.config.rounds`, `limits.max_illegal`, or `agents.<id>.config.temperature` for one agent |
| `limits` | Limits applied to every scenario |
| `max_total_cost_usd` | Stop starting new runs once the experiment has spent this much |
| `max_parallel_per_provider` | Games at once per hosted provider (default 2), to avoid rate limits |

Every run plays exactly as `agentplaykit play` would play that scenario and seed.

## Running many games at once

- `--workers N` plays N games at once, in separate processes. The logs are the same as with one
  worker, apart from timings.
- A game counts against every hosted provider its agents use (`anthropic`, `openrouter`,
  `gemini`, a `chat_api` host...). At most `max_parallel_per_provider` games use one provider at
  once. Scripted agents, `.py` agents, `ollama`, `transformers`, `command`, `http` and `mcp`
  agents, and a `chat_api` on your own machine don't count. Each worker loads its
  own copy of a `transformers` model, so more workers means more memory.
- A failed run (`world_error`, `aborted`) is recorded and the experiment carries on.
  `--stop-on-error` stops starting new runs instead.

## Stop and carry on

Logs go to `runs/<experiment>/<cell>/`, where the cell folder is a readable label plus a hash of
its settings. `runs/<experiment>/experiment.json`, the **manifest**, lists every run with its
state (`done`, `failed` or `not played`), and is saved after every finished run.

- **Ctrl+C** leaves the manifest and every finished log valid. Run the same command again to
  carry on: finished runs are skipped and the rest are played. Run it once everything is done
  and nothing plays:

    ```text
    experiment tic-tac-toe-players: 120 runs, 120 already done, 0 to play -> runs/tic-tac-toe-players
    ```

- **Changing the file** changes the affected cells' hashes, so their new runs go to new folders
  and never mix with the old results. Unchanged cells stay done.
- `--fresh` starts over in a new folder (`runs/tic-tac-toe-players-2`).

Check progress at any time, from another terminal too:

```bash
agentplaykit experiment status runs/tic-tac-toe-players
```

```text
experiment tic-tac-toe-players: 120 done, 0 failed, 0 left of 120 runs; cost so far $0.0000
```

The manifest also records what you need to repeat the experiment: the file's hash, each cell's
scenario hash, the agents' settings (never keys), the AgentPlay, Python and platform versions,
and the models that answered.

In Python, `run_experiment("experiment.yaml", out="runs", workers=4)` from
`agentplaykit.experiments` runs an experiment and returns the manifest.

Details: [SPEC-019](../specs/SPEC-019-experiments.md).
