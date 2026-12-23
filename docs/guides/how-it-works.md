# How AgentPlay works

AgentPlay has four kinds of parts, and the runner between them:

- a **world** holds the rules and the state: tic-tac-toe, a sandbox task, a browser task;
- **agents** choose moves: a model, a scripted bot, a program, a person;
- the **runner** asks the world who acts, asks those agents for a move, hands the move to the
  world, and writes everything to the **run log**;
- **evaluators** score the finished log, afterwards, without seeing the world or the agents.

Reports, the replay page and benchmarks are all built from logs. This page explains why the
parts are split this way.

## One turn

Each turn the runner asks the world `to_act()`, then sends each agent who acts a Request. This
is what agent `x` got on its second move of a tic-tac-toe game:

```json
{"agent_id": "x", "step": 2,
 "observation": {"board": ["x", null, null, null, "o", null, null, null, null], "you": "x", "turn": "x"},
 "actions": [1, 2, 3, 5, 6, 7, 8],
 "rules": "Tic-tac-toe on a 3x3 board. ...",
 "inbox": [], "notes": [],
 "limits": {"steps_left": 198, "seconds_left": 599.999..., "cost_left_usd": 1.0},
 "last_error": null}
```

The agent answers with a Reply: an `action`, and optionally messages (`say`), `reasoning`, and
what the call cost (`usage`). The world checks the action:

- If it is legal, the world applies it and the turn moves on.
- If not, nothing changes. The world's reason comes back in the next Request's `last_error`,
  and the agent tries again. After 3 illegal moves in a row (`max_illegal`) the agent forfeits.

The parts pass each other only plain data, so you can write any of them without knowing the
others' code. A world doesn't know whether a model or a bot is playing it, and an agent knows
its world only from the rules text and what it is shown.

## Messages

Agents can talk. Messages in a Reply's `say` reach their recipients in the next Request's
`inbox`, in a fixed order. A private message is seen only by its sender and recipients, but the
log records every message, so nothing an agent says is hidden from you. Limits cap how much
they can say (`max_message_chars`, `max_messages_per_turn`).

## The run log

The log is one JSON object per line, numbered from 0. One game of tic-tac-toe starts like this:

```text
0 run_start
1 turn_start
2 observation
3 action
4 usage
5 message
6 step_result
7 turn_start
8 observation
...
```

`run_start` records everything needed to repeat the run: the seed, the world and its version,
each agent and model, the limits, a hash of the scenario, and the versions of AgentPlay and
Python. `run_end` records how it ended and the outcome. Nothing else is kept anywhere:

- **reports** and **benchmarks** read logs, so you can rebuild any score from the files;
- the **replay page** is a single HTML file made from a log, so you can send it to someone;
- **evaluators** read a copy of the log after the run, and the agents are closed by then, so
  they cannot influence their own scores.

Only the runner writes logs. Worlds, agents and evaluators return plain data (numbers, strings,
lists and dicts), which keeps every log readable without AgentPlay.

## Same inputs, same game

Every run has a seed (`seed:`, default 0). The world gets the seed, and each agent gets its own
seed derived from the run seed and its ID. Built-in worlds and scripted bots are deterministic,
so the same scenario and seed give the same game, and a log differs only in timestamps, the run
ID, durations and versions. `--runs 5` plays seeds 0 to 4. Models are not deterministic, which
is why AgentPlay runs many seeds and reports intervals; see
[Fair comparisons](fair-comparisons.md).

## Limits, and whose fault a stop was

Every run has limits on by default: 200 steps, 600 seconds and $1.00, so a forgotten loop
cannot run up a bill. The runner checks them before each call, and the log says which one ended
the run.

A failure is charged to whoever caused it:
- a bad move, or a model reply the agent couldn't turn into a move, counts against the agent,
  and can end in a forfeit;
- a provider's error (no key, rate limit, outage) is retried, then ends the run as `aborted`;
  it never counts as the agent's move;
- a crash in the world ends the run as `world_error`, and never counts against an agent.

So a run that failed because a provider was down doesn't make a model look worse.

## Where parts come from

A scenario names each part with `use:`. AgentPlay looks for it, in order, as a file next to the
scenario, a name in your project's `agentplaykit.yaml`, a name from an installed package, and a
built-in name. Changing an agent's `use` line is enough to swap one model for another. Nothing
is imported until the run starts, so `agentplaykit check` is safe on any scenario; see
[Security and isolation](../security.md).

Details: [SPEC-001](../specs/SPEC-001-environment.md), [SPEC-002](../specs/SPEC-002-agent.md),
[SPEC-003](../specs/SPEC-003-run-log.md), [SPEC-004](../specs/SPEC-004-runner.md),
[SPEC-008](../specs/SPEC-008-message-bus.md), [SPEC-010](../specs/SPEC-010-evaluators.md).
