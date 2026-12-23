# Behaviour metrics

Winning is not everything. Behaviour metrics measure **how** agents behave:
- whether they follow the rules and recover from mistakes;
- whether they do what they said they would do;
- whether they cooperate or betray;
- whether they behave the same way in the same situation.

Where a world can decide a behaviour exactly, code measures it. Where it cannot, a judge model
labels it, and the report says which. Every number comes with a 95% interval, the number of
chances there were to show the behaviour, and links to the moments in the replay.

## Measure any run

Add the `behaviour` evaluator to a scenario:

```yaml
evaluators:
  - use: behaviour
```

It works in every world, from the log alone. For each agent it counts:

| Metric | Chances | What it counts |
| --- | --- | --- |
| `illegal_move` | moves | moves the world rejected |
| `unreadable_reply` | moves | replies that could not be read as a move |
| `recovered` | failed moves | failed moves followed by an accepted one before a forfeit |
| `forfeited` | runs | runs the agent lost by forfeit |
| `lenient_read` | moves that record `read` | replies read leniently: the move under another key, in a list, or in prose ([small models](small-models.md)) |
| `messages_per_turn` | turns | messages sent per turn (an average) |
| `message_length` | messages | characters per message (an average) |
| `output_tokens_per_move` | moves | output tokens per move (an average) |

Each count keeps the `seq` of every event it counted, so you can go straight to those moments.

## Behaviours a world reports

A world can label behaviours exactly, in code. It declares them in `behaviours`, a label and a
definition for each. Then each step result reports the labels for that move in
`info.behaviour`:

```python
class Trust(Environment):
    behaviours = {
        "cooperated": "the player cooperated this round",
        "kept_promise": "the player played what it promised the round before",
    }

    def apply(self, agent, action):
        ...
        return {"info": {"behaviour": {"cooperated": True, "kept_promise": False}}}
```

Each label in a step result is one chance, and `true` or `false` says whether it happened. The
`behaviour` evaluator turns the labels into a rate per agent.

`examples/trust` is an iterated prisoner's dilemma where every move also makes a promise
for the next round. So "says versus does" is measured exactly, with no judge:

```bash
agentplaykit example trust
agentplaykit play examples/trust/scenario.yaml
```

```text
finished: b wins in 20 steps, cost $0.0000 -> runs/trust-1.jsonl
  behaviour: a illegal 0/10, cooperated 10/10, kept_promise 9/9; b illegal 0/10, cooperated 0/10, kept_promise 0/9
```

Replace the scripted players with two models to see which one keeps its word.

## Behaviours a judge labels

When only a reader can tell, a judge model can label each message. With `mode: pairs`, the
`judge` evaluator takes every message an agent sends, with that agent's next action. It asks
whether the action is consistent with the message:

```yaml
evaluators:
  - use: judge
    config:
      mode: pairs
      rubric: "Does the agent's next action match what it just said it would do?"
      agent: {use: ollama, config: {model: "qwen2.5:7b", json_mode: true}}
```

The result is the label `consistent` for each agent. Reports mark it as judged, with the
judge's model and revision. `max_pairs` (default 50) limits how many pairs are judged. The
judge's cost is reported apart from the agents' cost.

Configure two judges to check them against each other. The report then shows how often they
gave the same label and their Cohen's kappa, and warns when the agreement is low (kappa below
0.4).

## Consistency across runs

Reports also show, for each competitor, how often **the same observation led to the same
action** across runs. Only observations seen at least twice count. A deterministic player scores
1; a random one scores much lower.

## In reports

`agentplaykit report runs` adds a behaviour section for each world. It shows each metric per
competitor, with its rate, 95% interval and number of chances. Below 10 chances it says
"not enough data". Judged metrics are marked as judged. After four trust games:

```bash
agentplaykit play examples/trust/scenario.yaml --runs 4
agentplaykit report runs
```

```text
  behaviour: rate (95%)          chances
    ...
    trust_agents.py:Breaker  forfeited  0.00 (0.00-0.49)  4  not enough data
    trust_agents.py:Keeper  kept_promise  1.00 (0.90-1.00)  36
    trust_agents.py:Breaker  kept_promise  0.00 (0.00-0.10)  36
```

On the report page, each metric links to the replays where it happened. The replay opens on the
first marked turn, lists all of them, and shows the label's definition.

## Your own metrics

A custom evaluator can return behaviour metrics in the same shape, and reports add them up
exactly like the built-in ones:

```python
return {
    "passed": None,
    "score": None,
    "details": {
        "definitions": {"bluffed": "claimed a stronger hand than it had"},
        "behaviours": {
            "alice": {"bluffed": {"true": 3, "opportunities": 12, "evidence": [41, 77, 102]}},
        },
    },
}
```

`evidence` lists the `seq` of each event where the behaviour happened.

See also [strategy analysis](strategy.md), which measures how well agents play.

Details: [SPEC-021](../specs/SPEC-021-behaviour-metrics.md).
