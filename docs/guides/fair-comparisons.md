# Fair comparisons

A single game says little about which agent is better. The first player may have an advantage,
a model may be lucky, one agent may have had a better prompt or more time. This page explains
what AgentPlay does so that a comparison measures the agents, and what is left for you to keep
equal.

## Both sides, same seeds

A [tournament](reports.md) plays every seating: with two roles, each pair of entrants meets on
both sides. Game `i` of every seating uses seed `i`, so each side faces the same randomness.

Two copies of the same random player, six games per seating:

```text
fair: 2 entrants, 2 seatings x 6 games = 12 games; cost cap per game default
[1/12] random-a (x) vs random-b (o), seed 0: finished -> runs/fair-random-a-vs-random-b-0.jsonl
...
[7/12] random-b (x) vs random-a (o), seed 0: finished -> runs/fair-random-b-vs-random-a-0.jsonl
...
tic-tac-toe 1 · 12 rated games
  #  competitor  games  score rate          rating (95%)         cost/game
  1  random-a       12  0.50 (0.25-0.75)    1500 (1409-1591)     $0.0000
  2  random-b       12  0.50 (0.25-0.75)    1500 (1409-1591)     $0.0000
  random-a and random-b: intervals overlap, not clearly different
```

They come out even, as they should. But the head-to-head table in `report.json` shows how
much the side mattered:

| Seating | Games | random-a's score rate |
| --- | --- | --- |
| random-a as x | 6 | 0.83 |
| random-a as o | 6 | 0.17 |

Had the tournament played only one seating, random-a would have looked five times stronger
than an identical player. The report page shows the score rate per seating for every pair, so
you can see a first-move advantage.

## Enough games

Every rate in a report comes with a 95% interval: Wilson intervals for score rates, pass rates
and behaviour rates, and a bootstrap for ratings. When two competitors' intervals overlap, the
report says "not clearly different" instead of ranking one above the other.

Twelve games between equal players still give 0.25 to 0.75: with few games, almost any result
fits. A competitor with fewer than 10 rated games is marked provisional, and behaviour rates
with fewer than 10 chances say "not enough data". To narrow an interval, play more seeds:
`games:` in a tournament, `--runs` for a single scenario, or `seeds:` in an
[experiment](experiments.md).

Ratings are a Bradley–Terry fit over all games of a world, with draws as half a win. Unlike
Elo updated game by game, the fit does not depend on the order the games were played, so the
same logs always give the same ratings.

## The same conditions

AgentPlay checks what it can:

- **Same rules.** A report never mixes worlds, or versions of a world. When runs of one world
  come from different scenarios (different limits, for example), it says so:

    ```text
      These runs come from 2 scenarios; different limits or rules make results less comparable.
    ```

- **Same model.** The log records the model the provider says it used, not only the one you
  asked for, so a provider that routes to another model is visible.
- **Failures charged fairly.** A provider error (no key, rate limit, outage) ends a run as
  `aborted` and never counts as the agent's loss. A crash in the world ends it as `world_error`.
  The report counts these runs separately for each competitor.

The rest is up to you:

- **Prompts and settings.** Give every model the same system prompt, temperature and output
  limits, unless those are what you are comparing. An [experiment](experiments.md) varies one
  setting at a time and keeps the rest fixed.
- **Prices.** AgentPlay has no price list, since prices change and a stale one would be wrong
  without warning. Set `price` on each hosted agent
  ([Agent settings](agent-settings.md)) so cost columns compare like with like. Without it, the
  cost is unknown, shown as unknown rather than zero.
- **Time.** Limits apply to every agent equally, but a slower provider uses more of
  `max_seconds`. Compare models served the same way when time matters.

## Benchmarks

A [benchmark](benchmarks.md) fixes all of this in a file. Its suite lists the tasks, seeds and
limits, and `bench lock` records the suite's hash and its anchor agents' scores. Each task's raw score is normalised between a
baseline agent (0) and a reference agent (1), so tasks of different difficulty are on the same scale.
Every score has a 95% interval from a seeded bootstrap over the task's seeds, and
`bench verify` recomputes every score from the logs, so a submission can be checked by anyone
who has them.

Details: [SPEC-013](../specs/SPEC-013-reports.md), [SPEC-020](../specs/SPEC-020-benchmark-suites.md),
[ADR-0004](../adr/0004-no-built-in-prices.md), [ADR-0008](../adr/0008-ratings-by-bradley-terry.md),
[ADR-0012](../adr/0012-benchmark-normalisation-and-bootstrap.md).
