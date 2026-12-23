# Worlds over HTTP

A world does not have to be written in Python. Any program that answers a few JSON requests over
HTTP can be an AgentPlay world: a game in JavaScript, a simulator in C# or Go, a Unity or Godot
scene, or your company's own system. AgentPlay is the client. The runner, its limits,
the run log, the viewer, evaluators, experiments, benchmarks and human play all work as they do
for Python worlds.

```yaml
world:
  use: http
  config:
    start: [node, server.js]   # AgentPlay starts the server, and stops it afterwards
```

## The protocol

Protocol 1 has six requests. Every body and answer is UTF-8 JSON, made of plain data.
[World protocol](world-protocol.md) has every field, with real answers.

| Request | Body | Answer |
| --- | --- | --- |
| `GET /agentplay` | | `{protocol: 1, name, version, max_sessions?}` |
| `POST /sessions` | `{seed, config, agents?}` | `{session, describe, agents, state}` |
| `GET /sessions/{s}/observe?agent=A` | | `{turn, observation, actions}` |
| `POST /sessions/{s}/step` | `{agent, action, turn}` | `{result, state}` |
| `POST /sessions/{s}/forfeit` | `{agent}` | `{outcome}` |
| `DELETE /sessions/{s}` | | `{}` |

- **`state`** is `{turn, done, to_act, outcome}`. `turn` starts at 0 and grows by one with each
  accepted move. `outcome` is `null` until `done` is true, then `{winners, scores}`.
- **`describe`** is what a Python world's `describe()` returns: `name`, `version`, `rules` (the
  text agents read), `simultaneous`, and optionally `view`, `behaviours` and `decided_by`.
- **`actions`** is a list of legal actions, or a JSON Schema describing them.
- **`result`** is a step result: `{ok, error, done, rewards, info}`.

Two rules matter most:

- **An illegal move is a normal answer.** Reply with HTTP 200, `ok: false`, and an `error` that
  names the legal choices. HTTP errors mean the server itself failed.
- **A step names the turn it was made for.** If `turn` is not the session's current turn, refuse
  it with `ok: false` and change nothing, so a repeated request can never move twice.

The server must be deterministic: the same seed and moves give the same game. The full schema is
[`world-protocol.schema.json`](https://github.com/thetejasmagade/agentplay/blob/master/specs/schemas/world-protocol.schema.json),
and AgentPlay checks every answer against it.

```text
POST /sessions          {"seed": 3, "config": {}}
-> {"session": "s1", "agents": ["a", "b"],
    "describe": {"name": "race-to-target", "version": "1", "rules": "...", "simultaneous": false},
    "state": {"turn": 0, "done": false, "to_act": ["a"], "outcome": null}}

GET /sessions/s1/observe?agent=a
-> {"turn": 0, "observation": {"total": 0, "target": 18, "you": "a"}, "actions": [1, 2, 3]}

POST /sessions/s1/step  {"agent": "a", "action": 5, "turn": 0}
-> {"result": {"ok": false, "error": "5 is not legal; legal: 1,2,3", "done": false,
               "rewards": {}, "info": {}},
    "state": {"turn": 0, "done": false, "to_act": ["a"], "outcome": null}}
```

## A server in Python

```bash
agentplaykit new world race --http
cd race
agentplaykit test scenario.yaml    # checks the server against the protocol
agentplaykit play scenario.yaml
```

`server.py` uses only Python's standard library and does not import AgentPlay, so it shows the
whole protocol. Change the rules in its `Game` class.

To serve one of AgentPlay's own Python worlds, for another tool or to try the protocol with
curl:

```bash
agentplaykit world serve tic-tac-toe --port 8765
agentplaykit world serve my_world.py:MyWorld --config '{"size": 5}'
curl http://127.0.0.1:8765/agentplay
```

## A server in JavaScript

[`examples/http-world/server.js`](https://github.com/thetejasmagade/agentplay/tree/master/examples/http-world)
is the same game in Node.js, with no dependencies:

```bash
agentplaykit example http-world
agentplaykit test examples/http-world/scenario.yaml
agentplaykit play examples/http-world/scenario.yaml
```

## Where the server is: url, start or image

Give exactly one:

```yaml
# A server you run yourself
world: {use: http, config: {url: "http://127.0.0.1:8765", config: {size: 5}}}

# A command AgentPlay starts, from the scenario's folder, and stops at the end
world:
  use: http
  config:
    start: [node, server.js]   # the port to listen on is in AGENTPLAY_PORT
    files: [server.js]         # recorded by SHA-256 in the run log
    ready_s: 30                # how long to wait for GET /agentplay to answer

# A container, pinned to a version
world: {use: http, config: {image: "ghcr.io/example/my-sim:2.1.0", port: 8080}}
```

- `config:` inside is passed to the server unchanged.
- `start: [python, ...]` uses the same Python AgentPlay runs on.
- A started server's output is kept in `<run>-files/world-server.log` when it fails.
- A container listens on 127.0.0.1 only. It is not privileged, mounts no host folder, and has no
  internet. It is removed afterwards, and `agentplaykit sandbox prune` removes any left over.
- Waiting for a started server does not count toward a run's time limit.

Other settings: `timeout_s` (per request, default 30) and `max_response_kb` (default 1024).

## Checking a server

```bash
agentplaykit test http://127.0.0.1:8765        # a running server
agentplaykit test scenario.yaml                # starts the scenario's server first
```

It checks the handshake and the schema, that the same seed gives the same game, that illegal and
stale steps change nothing, that `observe` does not change the state, that only the agents in
`to_act` can move, and that sessions do not affect each other. One line per check, and exit code 0
only if every check passes.

## Sharing one server

Every run in one command shares one started server: `play --runs 20`, an `experiment` with
`--workers 4`, and a `bench run`. Each run is its own session. If the server can only hold a few
sessions at once, give `max_sessions` in its `GET /agentplay` answer, and experiments and
benchmarks lower `--workers` to match (they say so).

## Remote worlds and safety

By default `url` must be on this machine. For a simulator on another machine:

```yaml
world:
  use: http
  config:
    url: https://sim.example.com
    allow_remote: true
    token_env: SIM_TOKEN       # sent as Authorization: Bearer; never logged
```

- Plain `http` to another machine also needs `allow_insecure_http: true`.
- AgentPlay sends a world server only the seed, the world's config, the agent IDs and the moves.
  It never sends API keys, agent settings, the agents' messages to each other, or anything else
  the model said.
- A world's text is shown in the viewer and reports as text, never as HTML.

## Benchmarks

A suite task can use an `http` world with `image` (pinned; its digest is in every run log) or with
`start` and `files` inside the suite folder, so the suite's hash covers the server's code. A bare
`url` is refused, since nobody can check which version answered.

## When something goes wrong

- [`world.unreachable`](../troubleshooting.md#world.unreachable): the server is not running, its
  url is wrong, it took too long, or a started server did not come up.
- [`world.protocol`](../troubleshooting.md#world.protocol): an answer broke the protocol; the
  message names the request and the field. Run `agentplaykit test` on the server.

Either way, the run ends as `world_error` and is never counted against an agent.

Details: [SPEC-034](../specs/SPEC-034-worlds-over-http.md).
