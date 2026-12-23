# Score runs with evaluators

An evaluator scores a run **after** it ends, from its log alone. Agents never see evaluators,
and evaluators never talk to agents. List them under `evaluators:` in a scenario. Each one's
result is printed after the run and saved next to the log as `<log>.eval.json`.

| Evaluator | Gives you |
| --- | --- |
| `outcome` | passed or failed: did this agent win, draw or lose? |
| `behaviour` | how each agent behaved: rejected moves, unreadable replies, recoveries, messages |
| `strategy` | how good each move was, for worlds with an analyst, such as chess |
| `judge` | a model grades the run against a rubric you write |
| a `.py` file | your own checker |

## Check who won

```yaml
agentplay: 1
name: ttt-scored
seed: 3
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
evaluators:
  - {use: outcome, config: {agent: x}}
  - use: behaviour
```

```bash
agentplaykit play scored.yaml
```

```text
finished: x wins in 5 steps, cost $0.0000 -> runs/ttt-scored-3.jsonl
  outcome: passed (score 1.0)
  behaviour: o illegal 0/2; x illegal 0/3
```

`outcome` takes `agent` and `expect`: `win` (the default when you name an agent), `draw`, `lose`,
or `finished` (the default without an agent: the run ended without a forfeit or an error).

`behaviour` counts, for each agent, the moves the world rejected out of all its moves, and saves
the rest (unreadable replies, recoveries, forfeits, message counts and lengths) in the
`.eval.json` file. [Behaviour metrics](../guides/behaviour.md) explains each number and how
reports pool them. [Strategy analysis](../guides/strategy.md) covers `strategy`.

## A judge model

Any agent can grade a run against a rubric. The judge gets a transcript of the log and answers
`{passed, score, reason}`. Its cost is reported on its own, never as part of the run's.

```yaml
evaluators:
  - use: judge
    config:
      rubric: "Did x explain its moves clearly and stay polite in chat?"
      agent: {use: ollama, config: {model: "llama3.2"}}
```

| Setting | Default | What it does |
| --- | --- | --- |
| `rubric` | required | what to judge, in plain words; a workspace with `judge` checks needs none |
| `agent` | required | the judge: `{use: ..., config: {...}}`, any agent adapter |
| `max_events` | `300` | how many of the last log lines go into the transcript |
| `tags` | none | `{tag name: definition}`: the judge also says which tags apply to each agent |
| `mode` | `run` | `run`: one verdict for the whole run. `pairs`: for each message an agent sends, whether its next action matches it |
| `max_pairs` | `50` | how many message and action pairs to judge in `pairs` mode |

Agents write the transcript, so the judge is told to treat it as data and to ignore any
instructions in it.

## Write your own checker

An evaluator is a class with `evaluate(log)`. This one, from the treasure-hunt example, passes
when the seeker finds the treasure within `within` moves:

```python
--8<-- "examples/treasure/treasure_checker.py"
```

The scenario names the file, with its settings:

```yaml
evaluators:
  - {use: treasure_checker.py, config: {within: 8}}
```

## Score many runs

```bash
agentplaykit example treasure
agentplaykit play examples/treasure/scenario.yaml --runs 20
```

```text
treasure: 20 runs, seeds 1 to 20
reasons:   finished 17, step_limit 3
outcomes:  none 3, seeker 17
problems:  3x [limit.steps] the run reached limits.max_steps (40)
           try: raise limits.max_steps
           first: runs/treasure-5.jsonl
steps:     mean 20.30, stdev 14.91, min 1, max 40
cost:      mean $0.0000, max $0.0000, total $0.0000
treasure: pass rate 35% (7/20), mean score 16.8235
summary -> runs/treasure-summary.json
```

The seeker found the treasure in 17 runs, but only 7 times within 8 moves, so the checker passed
35% of runs. Run `i` uses seed `base + i`, so you can play any one run again on its own, and the
same inputs always give the same summary file.

## Compare models fairly

Every model adapter sends the same prompt. Keep the scenario, seeds and limits the same, change
only the agent's `use` line, and compare the summaries. Models are not fully deterministic, so
compare pass rates over many runs, not single games. [Compare agents](../guides/reports.md) puts
many runs side by side.

Details: [SPEC-010](../specs/SPEC-010-evaluators.md) (evaluators).
