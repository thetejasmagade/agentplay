# Compare agents

Which agent is better, by how much, and at what cost? A **tournament** plays the games a fair
comparison needs. A **report** turns any run logs into a leaderboard with honest ranges.

## Run a tournament

List the agents once, as `entrants`, instead of fixing who plays which side. The arena example
plays three scripted players, so it needs no model:

```yaml
--8<-- "examples/arena/scenario.yaml"
```

```bash
agentplaykit example arena
agentplaykit play examples/arena/scenario.yaml
```

```text
arena: 3 entrants, 6 seatings x 4 games = 24 games; cost cap per game $0.10, $1.00 in total
[1/24] minimax (x) vs random (o), seed 1: finished -> runs/arena-minimax-vs-random-1.jsonl
[2/24] minimax (x) vs random (o), seed 2: finished -> runs/arena-minimax-vs-random-2.jsonl
...
[24/24] random-2 (x) vs random (o), seed 4: finished -> runs/arena-random-2-vs-random-4.jsonl
tic-tac-toe 1 · 24 rated games
  #  competitor  games  score rate          rating (95%)         cost/game
  1  minimax        16  1.00 (0.81-1.00)    1960 (1919-2005)     $0.0000
  2  random         16  0.25 (0.10-0.49)    1338 (1202-1438)     $0.0000
  3  random-2       16  0.25 (0.10-0.49)    1338 (1200-1431)     $0.0000
  random and random-2: intervals overlap, not clearly different
  behaviour: rate (95%)          chances
    minimax  same action in the same situation  0.96 (0.80-0.99)  25
    random  same action in the same situation  0.62 (0.31-0.86)  8
    random-2  same action in the same situation  0.62 (0.31-0.86)  8
  learning: minimax vs random over 8 games: first third 1.00 (0.34-1.00), last third 1.00 (0.34-1.00): no clear change
  ...
report -> runs/report.html
```

Every entrant meets every other **on both sides** (x and o), and game *i* of every pairing uses
the same seed, so neither luck nor moving first decides the ranking. Minimax never loses, and
the two random players are not told apart, as they should not be.

You get each game's log and replay page, `arena-summary.json`, and `report.html` with
`report.json`. With `--live`, your browser follows each game in turn. To put a model in, add it
to `entrants`, for example `{name: llama3.2, use: ollama, config: {model: llama3.2}}`.

## A report from any logs

```bash
agentplaykit report runs/                       # a folder of logs
agentplaykit report runs/a.jsonl runs/b.jsonl   # chosen logs
agentplaykit report runs/treasure-summary.json  # the logs a summary lists
```

Options: `--out DIR` (default: the logs' folder), `--no-open` (write the report without opening
it), `--no-pages` (no replay page for each run).

A world played alone, such as the treasure hunt, has no rating. Agents are compared by how often
they pass the evaluators, their steps and their cost:

```text
treasure 1 · 5 runs
  #  competitor       runs  pass rate (95%)       steps  cost/run
  1  scripted/random     5  0.20 (0.04-0.62)       29.2  $0.0000
...
problem: 1x [limit.steps] the run reached limits.max_steps (40)
```

## Reading it

- **Score rate:** wins plus half the draws, divided by games.
- **Rating:** on the familiar Elo scale. A 400-point gap means the stronger side is expected to
  score about ten times as much. Ratings are fitted to all games at once, so the same logs always
  give the same numbers.
- **Ranges (95%):** with few games, results are uncertain, and the ranges say how much. When two
  ranges overlap, the report says "not clearly different": play more games before deciding.
  Fewer than 10 rated games are marked provisional (`*`).
- **Head to head:** each pair's results, split by seating, so a first-move advantage is visible.
- **Cost:** what each agent's own calls cost per game. A cost that is not known (no `price`)
  counts as unknown, not as zero.
- **Problems:** illegal moves per run, forfeits, and runs that ended with the agent's error.
- **Behaviour:** "same action in the same situation" is how often a situation an agent met more
  than once got the same move. A deterministic player scores near 1, a random one lower.
  [Behaviour metrics](behaviour.md) covers the rest.
- **Learning:** for a series of games between the same players, the result in the first third
  of the games against the last third. "No clear change" means the two ranges overlap.

Ratings are kept per world: an agent that is strong at tic-tac-toe may be weak elsewhere.

## Who is who

An agent is known by its `name` if it has one. Otherwise it is its `use` plus its model, such as
`ollama:llama3.2`, with `+memory` for each wrapper and `+constrained` when `constrain: true` is
set. Give fixed agents a name to label them in reports:

```yaml
agents:
  - {id: x, use: ollama, name: my-model, config: {model: "qwen2.5:7b"}}
```

## Behaviour tags

A judge model can tag how each agent behaved. You define the tags, and the judge may only use
those:

```yaml
evaluators:
  - use: judge
    config:
      agent: {use: ollama, config: {model: llama3.2}}
      rubric: "How did each player behave?"
      tags:
        cooperated: "worked with the other player toward a shared goal"
        deceived: "said something it knew was false to gain an advantage"
        gave_up: "stopped trying to win before the game was over"
```

The report shows how often each agent got each tag, with links to those games. The judge's own
cost is shown on its own, never in the agents' costs.

Details: [SPEC-013](../specs/SPEC-013-reports.md) (reports) and
[ADR-0008](../adr/0008-ratings-by-bradley-terry.md) (how ratings are fitted).
