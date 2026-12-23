# World protocol

The JSON-over-HTTP protocol a [world server](http-worlds.md) speaks, version 1. AgentPlay is
the client; your server answers. The schema for every answer is
[`specs/schemas/world-protocol.schema.json`](https://github.com/thetejasmagade/agentplay/blob/master/specs/schemas/world-protocol.schema.json),
and AgentPlay checks each answer against it.

The examples on this page are real answers from tic-tac-toe served with
`agentplaykit.envs.http_server.serve_class`.

## Requests

Paths are relative to the world's `url`. Bodies and answers are UTF-8 JSON.

| Request | Body | Answer |
| --- | --- | --- |
| `GET /agentplay` | | `{protocol, name, version, max_sessions?}` |
| `POST /sessions` | `{seed, config, agents?}` | `{session, describe, agents, state}` |
| `GET /sessions/{s}/observe?agent=A` | | `{turn, observation, actions}` |
| `POST /sessions/{s}/step` | `{agent, action, turn}` | `{result, state}` |
| `POST /sessions/{s}/forfeit` | `{agent}` | `{outcome}` |
| `DELETE /sessions/{s}` | | `{}` |

## `GET /agentplay`

The handshake. AgentPlay calls it first, and refuses a server whose `protocol` is not 1.

```json
{"protocol": 1, "name": "tic-tac-toe", "version": "1"}
```

| Field | Required | What it holds |
| --- | --- | --- |
| `protocol` | yes | the protocol version: `1` |
| `name` | yes | the world's name, recorded in the run log |
| `version` | yes | the world's version, recorded in the run log |
| `max_sessions` | no | how many sessions the server can run at once; experiments and benchmarks lower `--workers` to match, and say so |

## `POST /sessions`

Starts one run. The body:

| Field | What it holds |
| --- | --- |
| `seed` | the run's seed; the same seed and config must give the same game |
| `config` | the scenario's inner `world.config.config`, unchanged |
| `agents` | the scenario's agent IDs, when the world takes its players from the scenario |

The answer, for `{"seed": 0, "config": {}}`:

```json
{"session": "f8e1e0f1a04b",
 "describe": {"name": "tic-tac-toe", "version": "1", "rules": "Tic-tac-toe on a 3x3 board. ...",
              "simultaneous": false, "chat": true,
              "view": {"type": "grid", "key": "board", "rows": 3, "cols": 3}, ...},
 "agents": ["x", "o"],
 "state": {"turn": 0, "done": false, "to_act": ["x"], "outcome": null}}
```

| Field | Required | What it holds |
| --- | --- | --- |
| `session` | yes | the session's ID: letters, digits, `_`, `.` and `-` |
| `describe` | yes | what a Python world's `describe()` returns; needs `name`, and may have `version`, `rules`, `simultaneous`, `view`, `behaviours` and `decided_by` |
| `agents` | yes | the agent IDs, at least one |
| `state` | yes | the [state](#state) |

A config the world cannot start with is answered with an HTTP error: 400, with
`{"error": "..."}`.

## `GET /sessions/{s}/observe?agent=A`

What agent `A` sees now, and what it may do. It must not change the session.

```json
{"turn": 0,
 "observation": {"board": [null, null, null, null, null, null, null, null, null], "you": "x", "turn": "x"},
 "actions": [0, 1, 2, 3, 4, 5, 6, 7, 8]}
```

| Field | What it holds |
| --- | --- |
| `turn` | the session's turn number |
| `observation` | an object; what the agent is shown |
| `actions` | the legal actions: a list, or a JSON Schema describing them |

AgentPlay asks again only when the turn number changes, or for an agent's first look in a turn.

## `POST /sessions/{s}/step`

One agent's action. `turn` is the turn number the agent saw.

```json
{"agent": "x", "action": 4, "turn": 0}
```

```json
{"result": {"ok": true, "error": null, "done": false, "rewards": {}, "info": {}},
 "state": {"turn": 1, "done": false, "to_act": ["o"], "outcome": null}}
```

An illegal action is a normal answer, HTTP 200, with `ok: false` and an `error` that names
the legal choices when it can. The state does not change:

```json
{"result": {"ok": false, "error": "cell 4 is taken; legal cells: [0, 1, 2, 3, 5, 6, 7, 8]",
            "done": false, "rewards": {}, "info": {}},
 "state": {"turn": 1, "done": false, "to_act": ["o"], "outcome": null}}
```

A step for a turn that has passed gets `ok: false` and changes nothing, so a repeated request
can never apply a move twice:

```json
{"result": {"ok": false, "error": "stale step: turn is 1, not 0", "done": false, "rewards": {}, "info": {}},
 "state": {"turn": 1, "done": false, "to_act": ["o"], "outcome": null}}
```

### `result`

| Field | What it holds |
| --- | --- |
| `ok` | whether the action was accepted |
| `error` | why not, or `null` |
| `done` | whether the run is over |
| `rewards` | numbers by agent ID; may be empty |
| `info` | anything else, as an object |

## `POST /sessions/{s}/forfeit`

Ends the run because an agent left: too many illegal moves, a crash or a resignation. The
answer is the outcome:

```json
{"outcome": {"winners": ["x"], "scores": {"x": 1.0, "o": 0.0}}}
```

## `DELETE /sessions/{s}`

Ends the session. AgentPlay sends it when every run ends, after an error or Ctrl+C too. Answer
`{}`. A failed `DELETE` does not change the run's result.

## `state`

Part of the answers to `POST /sessions` and `step`.

| Field | What it holds |
| --- | --- |
| `turn` | the turn number, from 0; it goes up by one with each accepted move |
| `done` | whether the run is over |
| `to_act` | the agents who act next; empty once `done` is true |
| `outcome` | `null` until `done` is true, then `{winners, scores}` |

## Errors

An answer that breaks the schema, an HTTP error, a timeout or a server that cannot be reached
ends the run as `world_error`. It never counts against an agent. The error names the request
and up to 300 characters of the server's own text, taken from an `error` field when the answer
has one:

- [`world.unreachable`](../troubleshooting.md#world.unreachable): no answer, or none in time;
- [`world.protocol`](../troubleshooting.md#world.protocol): an answer that breaks the schema,
  or an HTTP error.

AgentPlay waits `timeout_s` (default 30) per request, and refuses an answer larger than
`max_response_kb` (default 1024).

## What the client sends

Only the seed, the world's config, the agent IDs and the agents' actions. Never API keys,
agent settings, messages between agents, or anything from your environment. If the server
needs a token, the scenario names its variable with `token_env`, and AgentPlay sends it as
`Authorization: Bearer`.

Details: [SPEC-034](../specs/SPEC-034-worlds-over-http.md).
