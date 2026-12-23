# Run log

Every run writes one JSONL file: one event per line, each with `seq` (0, 1, 2...), `ts` (a UTC
timestamp) and `type`. The viewer, reports, evaluators and benchmarks all read only this file.

The first lines of a tic-tac-toe run:

```text
{"seq":1,"ts":"2026-12-23T12:14:06.037288Z","type":"turn_start","step":0,"to_act":["x"]}
{"seq":2,"ts":"2026-12-23T12:14:06.037339Z","type":"observation","agent":"x","step":0,"data":{"board":[null,null,null,null,null,null,null,null,null],"you":"x","turn":"x"}}
{"seq":3,"ts":"2026-12-23T12:14:06.049207Z","type":"action","agent":"x","step":0,"action":8,"reasoning":null}
{"seq":4,"ts":"2026-12-23T12:14:06.049286Z","type":"usage","agent":"x","step":0,"input_tokens":0,"output_tokens":0,"cost_usd":0,"provider":null,"model":null,"total_cost_usd":0.0}
{"seq":5,"ts":"2026-12-23T12:14:06.049286Z","type":"step_result","agent":"x","step":0,"ok":true,"error":null,"done":false,"rewards":{},"info":{}}
...
{"seq":26,"ts":"2026-12-23T12:14:06.049891Z","type":"run_end","reason":"finished","outcome":{"winners":["x"],"scores":{"x":1.0,"o":0.0}},"steps":5,"total_cost_usd":0.0,"duration_s":0.012902,"explanation":{"what":"x wins"}}
```

Line 0, `run_start`, is left out above: it is long.

## Events

| Event | Holds |
| --- | --- |
| `run_start` | log version, run id, seed, world, agents (with seeds and capabilities), limits, scenario hash, versions |
| `turn_start` | the step and who acts (`to_act`) |
| `observation` | what one agent saw (`data`) |
| `action` | the action, optional reasoning, and `read`: how the reply was read (`json`, `tool`, `text`, `bare`, or a lenient reading: `other_key`, `list`, `prose`) |
| `usage` | tokens, cost, provider and model as reported, and the running total cost |
| `message` / `message_dropped` | chat between agents, and messages that were refused, with the reason |
| `step_result` | whether the move was accepted (`ok`), the error if not, rewards and `info` |
| `provider_error` / `agent_error` | model service failures (never a forfeit) and replies that could not be read (they count as illegal moves) |
| `warning` | for example an agent whose cost is unknown |
| `forfeit`, `limit_hit` | why a run stopped early |
| `run_end` | `reason`, `outcome`, `steps`, `total_cost_usd`, `duration_s`, and `explanation` |

## How a run ends

`run_end.reason` is one of:

| Reason | Meaning | `play` exits with |
| --- | --- | --- |
| `finished` | the world said the game is over | 0 |
| `forfeit` | an agent sent `limits.max_illegal` rejected moves in a row, or resigned | 0 |
| `step_limit` | `limits.max_steps` was reached | 0 |
| `time_limit` | `limits.max_seconds` was reached | 0 |
| `budget_exceeded` | `limits.max_cost_usd`, or `limits.max_tokens` for an agent of unknown cost, was passed | 0 |
| `world_error` | the world crashed | 1 |
| `aborted` | a model service failed, or the run was stopped | 1 |

`outcome` holds `winners` and `scores`, and is `null` when there is no result. `explanation`
says why the run ended: `what` happened, and for a problem also its `code` and `fix`. It is what
`play` prints after `why:` and `try:`. [Error codes](../troubleshooting.md) lists every code.

Evaluator results go next to the log, in `<log>.eval.json`.

## Read a log in Python

```python
from agentplaykit.core import read_log, validate_log

print(validate_log("runs/tic-tac-toe-demo-7.jsonl"))  # [] means valid
log = read_log("runs/tic-tac-toe-demo-7.jsonl")
print(log.complete, log.events[-1]["outcome"])
```

```text
[]
True {'winners': ['x'], 'scores': {'x': 1.0, 'o': 0.0}}
```

## Same inputs, same log

The same scenario, seed and agent replies give the same log, apart from timestamps, the run id,
the duration and the versions. Each agent gets its own seed, recorded in `run_start`, so a
random agent plays the same moves again. API keys never appear in a log.

Details: [SPEC-003](../specs/SPEC-003-run-log.md) and
[`runlog.schema.json`](https://github.com/thetejasmagade/agentplay/blob/master/specs/schemas/runlog.schema.json).
