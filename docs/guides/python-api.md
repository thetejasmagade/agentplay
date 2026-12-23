# Python API

Everything the command line does, you can do from Python: load and run a scenario, run one
episode with objects you built yourself, score a log, test a world, or serve one over HTTP.
These are the functions to use; the base classes for your own worlds, agents and evaluators
are in [Write a world](../tutorials/write-a-world.md) and
[Write an agent](../tutorials/write-an-agent.md).

| Import from | For |
| --- | --- |
| `agentplaykit.scenario` | loading, checking and running scenario files |
| `agentplaykit.core` | base classes, single episodes, logs, evaluators, limits |
| `agentplaykit.testkit` | conformance checks for your own worlds and agents |
| `agentplaykit.experiments` | experiment files |
| `agentplaykit.bench` | benchmark suites |
| `agentplaykit.envs.http_server` | serving a world over HTTP |
| `agentplaykit.registry` | `register`, to give your classes short names |

## Run a scenario

```python
from agentplaykit.scenario import check_scenario, load_scenario, run_scenario

print(check_scenario("examples/tic-tac-toe-chat/scenario.yaml"))
result = run_scenario(load_scenario("examples/tic-tac-toe-chat/scenario.yaml"))
print(result.reason, result.outcome, result.steps, result.log_path)
```

```text
[]
finished {'winners': ['x'], 'scores': {'x': 1.0, 'o': 0.0}} 5 runs/tic-tac-toe-chat-7.jsonl
```

- `check_scenario(path)` returns a list of problems, empty when the file is fine. Like
  `agentplaykit check`, it never imports plugin code.
- `load_scenario(path)` returns a `Scenario`, or raises `ScenarioError` listing every problem.
- `run_scenario(scenario)` plays it, runs its evaluators on the finished log and returns a
  `RunResult`.

## Run one episode

`run_episode` plays a world you built with agents you built, with no scenario file:

```python
from agentplaykit.agents.scripted import MinimaxTicTacToe, RandomAgent
from agentplaykit.core import Limits, read_log, run_episode, run_evaluators
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.evals.outcome import OutcomeChecker

result = run_episode(
    TicTacToe(),
    {"x": MinimaxTicTacToe(), "o": RandomAgent()},
    seed=3,
    log_path="runs/episode.jsonl",
    limits=Limits(max_steps=20),
)
print(result.reason, result.outcome, result.steps)

log = read_log(result.log_path)
print(log.complete, len(log.events), log.events[-1]["type"])

for score in run_evaluators(result.log_path, [OutcomeChecker({"agent": "x"})]):
    print(score["name"], score["passed"], score["score"])
```

```text
finished {'winners': ['x'], 'scores': {'x': 1.0, 'o': 0.0}} 5
True 27 run_end
outcome True 1.0
```

It writes `runs/episode.jsonl`, and `run_evaluators` writes `runs/episode.eval.json` next to it.

`run_episode(world, agents, *, seed=0, log_path, limits=None, secrets=(), hooks=None)`, plus
a few keywords the command line uses:
- `agents` maps each of the world's agent IDs to an `Agent`.
- `log_path` must end in `.jsonl`.
- `secrets` lists values to scrub from the log, such as keys your own agents use.
- `hooks` is a `Hooks(wrap_world, wrap_agent)`, to wrap the world or each agent before the
  run.

### RunResult

| Field | What it holds |
| --- | --- |
| `reason` | how the run ended: `finished`, `forfeit`, `step_limit` and the others in [Run log](run-log.md#how-a-run-ends) |
| `outcome` | the world's outcome, with `winners` and `scores`; `None` if it did not finish |
| `steps` | steps taken |
| `total_cost_usd` | what the run cost |
| `log_path` | where the log is |
| `error` | the error message, when the run ended in an error |
| `evals` | the evaluators' results |
| `explanation` | why the run ended, in words |

### Limits

`Limits` has the same limits as a scenario's `limits:` block, on by default. `None` turns off
`max_steps`, `max_seconds`, `max_cost_usd` or `max_tokens`.

| Field | Default |
| --- | --- |
| `max_steps` | `200` |
| `max_seconds` | `600.0` |
| `max_cost_usd` | `1.0` |
| `max_illegal` | `3` |
| `max_message_chars` | `500` |
| `max_messages_per_turn` | `3` |
| `max_tokens` | `200000` |
| `count_rejected_steps` | `True` |

## Read a log

- `read_log(path)` returns a `LogRead` with `events` (a list of dicts) and `complete`, which is
  `False` when the run never wrote `run_end`.
- `validate_log(path)` returns a list of problems, empty when the log matches the schema.

The [Run log](run-log.md) page describes every event.

## Test your world or agent

`agentplaykit.testkit` runs the same conformance checks as `agentplaykit test`:

```python
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.testkit import check_world

for check in check_world(TicTacToe):
    print(check)
```

```text
ok   ENV-001 can be created with no config and reset
ok   ENV-001 reset discards earlier state
ok   ENV-002 deterministic under 5 seeds
ok   ENV-003 agents are fixed, unique, non-empty
ok   ENV-005 to_act is empty exactly when done; turn mode respected
...
```

- `check_world(world_cls, seeds=5)` checks a world class.
- `check_agent(agent_cls, world_cls, seeds=3)` checks an agent class against a world.
- `run_with_sloppy_models(world)` plays the world against models that make the mistakes small
  models make, and reports what happened; see
  [Write a world with helpers](world-helpers.md).

## Serve a world over HTTP

```python
import json
import urllib.request

from agentplaykit.envs.http_server import serve_class, start_in_thread
from agentplaykit.envs.tic_tac_toe import TicTacToe

server = serve_class(TicTacToe)
url = start_in_thread(server)
with urllib.request.urlopen(url + "/agentplay") as reply:
    print(json.load(reply))
server.shutdown()
```

```text
{'protocol': 1, 'name': 'tic-tac-toe', 'version': '1'}
```

`serve_class(cls, *, config=None, host="127.0.0.1", port=0, max_sessions=None)` serves a world
class; `port=0` picks a free port. Call `serve_forever()` on the result, or
`start_in_thread(server)`, which returns its URL. [Worlds over HTTP](http-worlds.md) covers the
protocol and other languages.

## Experiments and benchmarks

- `run_experiment(path, out="runs", workers=1)` plays every run of an experiment file that
  has not finished yet, and returns its manifest. See [Run experiments](experiments.md).
- `run_bench(target, agent, *, out="runs", workers=1)` runs every task of a suite for one agent
  and writes `submission.json`; `verify(path)` returns every difference between a submission
  and its logs. See [Run a benchmark](benchmarks.md).

## Give your classes short names

```python
from agentplaykit.core import Environment
from agentplaykit.registry import register

@register("env", "my-world")
class MyWorld(Environment):
    ...
```

A scenario can then say `use: my-world` once the module is imported. The kinds are `env`,
`agent`, `wrapper` and `evaluator`. Names are lowercase letters, digits, `-` and `_`, with `/`
between parts (`myteam/my-world`). To make names available without importing anything, list
them in `agentplaykit.yaml` or as package entry points; see
[Scenario file](scenarios.md#how-use-is-found).

Details: [SPEC-001](../specs/SPEC-001-environment.md), [SPEC-002](../specs/SPEC-002-agent.md),
[SPEC-004](../specs/SPEC-004-runner.md), [SPEC-006](../specs/SPEC-006-registry.md).
