# SPEC-034: Worlds over HTTP

- **Status:** Implemented
- **Milestone:** v0.24 "Worlds over HTTP"
- **Owners:** lead maintainer

## 1. Purpose
Today a world must be a Python class inside the AgentPlay process (SPEC-001), or a world file
(SPEC-029). A game written in JavaScript, a simulator in C#, a Unity or Godot scene, or a
company's own system cannot take part without being rewritten in Python.

This spec defines a small HTTP protocol for the SPEC-001 interface. A world can then be any
program, in any language, that answers a few JSON requests. AgentPlay speaks to it as a client,
and everything else works as before: the runner and its limits, the run log, the viewer,
evaluators, experiments, benchmarks and human play.

AgentPlay can also start the world's server itself, as a local command or a pinned container,
and stop it afterwards, as SPEC-033 does for model servers.

Out of scope: streaming (WebSocket) worlds, worlds that drive the agent instead of being stepped
by the runner, and Minecraft (a later spec, built on this one).

## 2. Terms
- **World server:** a program that answers the protocol below.
- **Client:** the `http` world inside AgentPlay that speaks to a world server and behaves to the
  runner like any other `Environment`.
- **Session:** one episode on a world server, from `reset` to its end. A server can hold many
  sessions at once.
- **Turn number:** an integer the server returns with every state, which grows by one on each
  accepted step. The client uses it to know when its copy of the state is current.
- **Loopback:** `127.0.0.1`, `::1` or `localhost`.

Keywords MUST, SHOULD and MAY follow RFC 2119.

## 3. Requirements

### The protocol
- **HTW-001** The protocol MUST map the SPEC-001 interface onto JSON over HTTP, with these
  requests (paths are relative to the world's `url`):

  | Request | Body | Answer |
  | --- | --- | --- |
  | `GET /agentplay` | | `{protocol, name, version, max_sessions?}` |
  | `POST /sessions` | `{seed, config, agents?}` | `{session, describe, agents, state}` |
  | `GET /sessions/{s}/observe?agent=A` | | `{turn, observation, actions}` |
  | `POST /sessions/{s}/step` | `{agent, action, turn}` | `{result, state}` |
  | `POST /sessions/{s}/forfeit` | `{agent}` | `{outcome}` |
  | `DELETE /sessions/{s}` | | `{}` |

  `state` is `{turn, done, to_act, outcome}`, with `outcome` set once `done` is true. `result`
  is a SPEC-001 StepResult. `describe` is SPEC-001's `describe()`.
- **HTW-002** The handshake (`GET /agentplay`) MUST name the protocol version (`protocol: 1`).
  The client MUST refuse a server with another major version, naming both versions, before it
  creates a session.
- **HTW-003** The protocol MUST be published as a JSON Schema
  (`specs/schemas/world-protocol.schema.json`, packaged with AgentPlay). The client MUST check
  every answer against it and report the first mismatch with the request and the field, as a
  `world.protocol` error (SPEC-023).
- **HTW-004** An illegal action MUST be answered as a normal step (`ok: false` and an `error`
  naming the legal choices when practical, ENV-012) with HTTP 200, not as an HTTP error. A
  `step` whose `turn` is not the session's current turn MUST be answered `ok: false` without
  changing the state, so a repeated request cannot apply a move twice.
- **HTW-005** `agents`, `to_act`, `observation`, `actions` and `outcome` MUST follow SPEC-001
  (ENV-003 to ENV-015) as seen through the protocol. `observe` MUST NOT change the state.
- **HTW-006** Every request and answer MUST be plain data (ENV-016) in UTF-8 JSON. The client
  MUST refuse an answer larger than `max_response_kb` (default 1024) and MUST stop waiting after
  `timeout_s` (default 30) per request.

### Using a world server
- **HTW-007** A scenario MUST be able to name a world server as
  `world: {use: http, config: {url: ..., config: {...}}}`. The inner `config` is passed to the
  server unchanged in `POST /sessions`. `check` MUST validate the outer fields offline, with the
  closest known field for a mistake (SPEC-005), and MUST NOT contact the server.
- **HTW-008** The client MUST behave to the runner exactly like a Python world:
  - it calls the server only when the turn number has changed, or for an agent's first
    `observe` in that turn;
  - it keeps `describe`, `agents` and `max_sessions` from the session;
  - `view`, `behaviours` and `decided_by` from `describe` work as they do for Python worlds
    (ENV-019 to ENV-021). `analyst` (ENV-022) is not available over the protocol.
- **HTW-009** The run MUST end as `world_error` (SPEC-004) when the server cannot be reached,
  answers an HTTP error, times out, or breaks the schema, with the code `world.unreachable` or
  `world.protocol`, the request, and the server's own error text (at most 300 characters).
  It MUST NOT count against an agent.
- **HTW-010** The client MUST end each session with `DELETE /sessions/{s}` when the run ends,
  also after an error or Ctrl+C. A failed `DELETE` MUST NOT change the run's result.

### Starting the server
- **HTW-011** Instead of a running server's `url`, the config MAY give `start`: a command list
  run from the scenario's folder. AgentPlay MUST pick a free loopback port, pass it in the
  variable `AGENTPLAY_PORT`, wait until `GET /agentplay` answers (up to `ready_s`, default 30),
  print progress at least every 10 seconds, and stop the process (and its children) when the
  command ends, also after an error or Ctrl+C. The command's output MUST be kept next to the run
  log (`<run>-files/world-server.log`, at most 1 MB) when the server fails.
- **HTW-012** The config MAY instead give `image` (pinned, as SPEC-033 SRV-003) and `port`, and
  AgentPlay MUST run the server in a container: published on loopback only, not privileged,
  with no host folder mounted and no network other than the published port. The container
  carries the label `agentplaykit=world` and is removed as SPEC-033 SRV-009 describes;
  `sandbox prune` and `doctor` include it.
- **HTW-013** One started server MUST be shared by every run with the same world config in one
  process, and by an experiment's workers, as SPEC-033 SRV-008 describes. When the handshake
  gives `max_sessions`, experiments and benchmarks MUST NOT run more sessions at once than that,
  and MUST say so when they lower `--workers`.
- **HTW-014** Waiting for a started server MUST NOT count toward a run's `time_limit` (as
  SRV-007).

### Safety
- **HTW-015** By default `url` MUST be a loopback address. Any other host MUST need
  `allow_remote: true`, and plain `http` to another host MUST also need
  `allow_insecure_http: true` (as SEC-009). A remote world's answers are untrusted text: the
  viewer and reports MUST show them as text, never as HTML (SPEC-011).
- **HTW-016** The client MUST send only the seed, the world config, agent IDs and the agents'
  actions. It MUST NOT send API keys, agent configs, model replies other than the action,
  messages between agents, or anything from the environment. A server that needs a token MAY
  name its variable (`token_env`); the client sends it as `Authorization: Bearer` and the value
  MUST NOT appear in the log, errors or reports (SEC-002).

### What is recorded
- **HTW-017** `run_start.world` MUST record `kind: http` and:
  - the server's `name` and `version` from the handshake and the protocol version;
  - the URL for a loopback server; for a remote one, its host only;
  - `start` (the command) or `image` with its digest.

  A world file's `files` (LOG-022) MAY be given as `files` in the config: paths whose SHA-256
  is recorded, so a server's code can be pinned.
- **HTW-018** A benchmark suite (SPEC-020) MAY use an `http` world only with `image` (pinned,
  with its digest recorded in every run log, HTW-017) or with `start` and `files` inside the
  suite folder (covered by the suite hash). A `url` to a server AgentPlay did not start MUST be
  refused in a suite, since its version cannot be checked.

### Tools, docs and tests
- **HTW-019** `agentplaykit world serve MODULE:Class [--port N] [--config JSON]` MUST serve any
  Python world over the protocol, so the protocol can be tried and tested from AgentPlay's own
  worlds, and other tools can use them.
- **HTW-020** `agentplaykit test <url | scenario>` MUST check a world server against the
  protocol and SPEC-001 over HTTP, as CLI-009 does for Python worlds:
  - the handshake and schema;
  - same seed, same states;
  - illegal and stale steps leave the state unchanged;
  - `observe` does not change the state;
  - sessions do not affect each other.

  It prints one line per check with the requirement ID, and exits 0 only if all pass.
- **HTW-021** AgentPlay MUST ship starters and examples:
  - `agentplaykit new world NAME --http` writes a server in Python with only the standard
    library;
  - `examples/http-world/` has the same game as a Node.js server with no dependencies, and a
    scenario that plays it.
- **HTW-022** A guide MUST show:
  - the protocol, with every request and answer;
  - writing a server in Python and in JavaScript;
  - `url`, `start` and `image`;
  - checking a server with `agentplaykit test`;
  - sharing a server across runs and workers;
  - remote worlds and their safety settings.
- **HTW-023** Tests MUST cover the client against a fake server that can answer wrongly (bad
  schema, HTTP errors, slow answers, oversize answers, stale turns), with no network beyond
  loopback. CI MUST run the Node.js example with `agentplaykit test` and one scenario, on every
  operating system in the test matrix.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| HTW-001..006 | `HTW-001`..`HTW-006` | every request against `world serve`; wrong major version refused; schema errors name the field; illegal and stale steps are 200 with `ok: false`; size and time caps |
| HTW-007..010 | `HTW-007`..`HTW-010` | `check` offline; the same log as the Python world played directly, except `run_start.world`; errors end as `world_error` with the right code; sessions deleted on success, error and Ctrl+C |
| HTW-011..014 | `HTW-011`..`HTW-014` | started and stopped; log kept on failure; container settings; one server per config across workers; `max_sessions` lowers workers; waiting not timed |
| HTW-015..016 | `HTW-015`, `HTW-016` | remote refused by default; what the client sends, captured by the fake server; token never logged |
| HTW-017..018 | `HTW-017`, `HTW-018` | `run_start.world`; suites refuse a bare `url` |
| HTW-019..023 | `HTW-019`..`HTW-023` | `world serve`; `test` catches each planted fault; starters run; the guide's sections; the CI step |

The key test (HTW-008): tic-tac-toe played through `world serve` gives the same actions, outcome
and step results as tic-tac-toe played directly, for the same seeds and agents.

## 5. Examples

```yaml
# A world server you run yourself
agentplay: 1
name: my-game
world:
  use: http
  config:
    url: http://127.0.0.1:8765
    config: {size: 5}            # passed to the server as-is
agents:
  - {id: a, use: ollama, config: {model: qwen2.5:7b}}
  - {id: b, use: scripted/random}
```

```yaml
# AgentPlay starts and stops it
world:
  use: http
  config:
    start: [node, server.js]     # reads the port from AGENTPLAY_PORT
    files: [server.js]           # recorded by SHA-256
```

```yaml
# In a container, pinned
world:
  use: http
  config: {image: "ghcr.io/example/my-sim:2.1.0", port: 8080}
```

```text
POST /sessions          {"seed": 3, "config": {"size": 5}}
-> {"session": "s1", "agents": ["a", "b"],
    "describe": {"name": "grid-race", "version": "1.0", "rules": "...", "simultaneous": false},
    "state": {"turn": 0, "done": false, "to_act": ["a"], "outcome": null}}

GET /sessions/s1/observe?agent=a
-> {"turn": 0, "observation": {"you": [0, 0], "goal": [4, 4]}, "actions": ["up", "right"]}

POST /sessions/s1/step  {"agent": "a", "action": "left", "turn": 0}
-> {"result": {"ok": false, "error": "left is not legal; legal: up, right", "done": false,
               "rewards": {}, "info": {}},
    "state": {"turn": 0, "done": false, "to_act": ["a"], "outcome": null}}
```

```bash
agentplaykit world serve agentplaykit.envs.tic_tac_toe:TicTacToe --port 8765   # any Python world
agentplaykit test http://127.0.0.1:8765                                        # check a server
agentplaykit new world grid-race --http                                        # a starter
```

## 6. Open questions
None open. Settled on acceptance:
- **REST paths**, as drafted: they read well with curl and in any web framework.
- **Round trips:** `step` does not return the next observation in protocol 1. A later minor
  version MAY add it as an optional field that old clients ignore.
- **Remote worlds** are allowed behind `allow_remote` (and `allow_insecure_http` for plain
  http), as drafted.
- **Messages between agents** are never sent to the world in protocol 1.
- **Determinism:** checked by `agentplaykit test`; `bench lock` does not replay seeds through the
  server.

## 7. Change log
- 2026-12-12: Initial draft.
- 2026-12-12: Accepted by the lead maintainer for v0.24, with the open questions settled in
  section 6. Started servers are shared with an experiment's workers through the environment the
  workers inherit; `world serve` runs a server for any Python world in the same process for
  tests.
- 2026-12-12: Implemented in v0.24.0; every requirement has a test. HTW-018: an image's digest is
  recorded in each run log; comparing it between `bench lock` and `bench run` is left for later.

## Changes to other specs on acceptance
- **SPEC-001, ENV-018:** the `http` world uses the network (to its server) and may start a
  process or container, as this spec describes.
- **SPEC-003, LOG-022:** `run_start.world` for `kind: http` (HTW-017).
- **SPEC-005:** the `http` world's config fields (HTW-007).
- **SPEC-007:** `world serve` (HTW-019), `test` on a URL (HTW-020, CLI-009), and `new world
  --http` (HTW-021, CLI-017).
- **SPEC-011:** remote worlds and what the client sends (HTW-015, HTW-016).
- **SPEC-020:** `http` worlds in suites (HTW-018).
- **SPEC-023, ERR-004:** `world.unreachable` and `world.protocol`.
