# Write an agent

In this tutorial you write an agent in Python, watch AgentPlay turn away its illegal moves, see
it run out of steps, and improve it until it wins every game. It plays the number-guessing world
from [Write a world](write-a-world.md). You need AgentPlay [installed](../install.md); no API
key.

To connect a program in another language, a web service or an MCP server instead, see
[Connect any program as an agent](../guides/agent-programs.md). To use a real model, you write
no code: see [Use hosted models](../guides/models.md).

## 1. Get the example

```bash
agentplaykit example guess
```

The folder has the world and an agent that plays it, `bisect_agent.py`. An agent is a class
with one method, `act`:

```python
--8<-- "examples/guess/bisect_agent.py:9:"
```

## 2. What an agent receives

Each turn, AgentPlay calls `act` with a **request**: plain JSON data. Here is a real one, from
the second turn of a game:

```json
{
  "agent_id": "player",
  "step": 1,
  "observation": {"high": 100, "history": [[50, "lower"]]},
  "actions": {"type": "integer", "minimum": 1, "maximum": 100},
  "rules": "Guess a whole number from 1 to `high`. After each guess you hear higher or lower.",
  "inbox": [],
  "notes": [],
  "limits": {"steps_left": 199, "seconds_left": 599.999493402, "cost_left_usd": 1.0},
  "last_error": null
}
```

- `observation` is what the world lets this agent see.
- `actions` says which moves are legal: a list, or a JSON Schema as here.
- `last_error` holds the world's error when the agent's last move was refused.
- `inbox` holds messages from other agents, in worlds where agents talk.

The agent returns a **reply** with at least an `action`. It may add `reasoning`, which the
replay page shows next to the move, and `say`, a list of messages such as
`{"to": "o", "text": "Your move."}` (`to` is an agent ID, a list of IDs, or `"*"` for
everyone).

## 3. Write an agent that breaks the rules

Save this as `examples/guess/lucky_agent.py`:

```python
from agentplaykit.core import Agent


class Lucky(Agent):
    kind = "scripted"

    def act(self, request):
        return {"action": 0}
```

It always guesses 0, which is not a legal guess. Make a scenario for it: copy
`examples/guess/scenario.yaml` to `examples/guess/lucky.yaml` and change the agent line to:

```yaml
  - {id: player, use: lucky_agent.py}
```

Play it:

```bash
agentplaykit play examples/guess/lucky.yaml
```

```text
forfeit: draw in 3 steps, cost $0.0000 -> runs/guess-1.jsonl
  why: player sent 3 rejected moves in a row; most often (3 times): guess a whole number from 1 to 100, got 0 [world.rejected]
  try: add wrap: [format_hints] to the agent, set json_mode: true, or raise limits.max_illegal (now 3)
```

The world refused each guess and said why. AgentPlay passed that reason to the agent as
`last_error` and asked again. After three refused moves in a row, the agent forfeits.

## 4. Guess at random

Replace the class with one that guesses a random legal number:

```python
import random

from agentplaykit.core import Agent


class Lucky(Agent):
    kind = "scripted"

    def reset(self, seed, agent_id):
        self.rng = random.Random(seed)

    def act(self, request):
        high = request["observation"]["high"]
        return {"action": self.rng.randint(1, high), "reasoning": "a lucky guess"}
```

AgentPlay calls `reset` once before each game, with a seed. Take every random choice from it,
and the same seed replays the same game.

```bash
agentplaykit play examples/guess/lucky.yaml
```

```text
step_limit: no result in 200 steps, cost $0.0000 -> runs/guess-1.jsonl
  why: the run reached limits.max_steps (200) [limit.steps]
  try: raise limits.max_steps
```

Every guess is legal now, but the agent ignores the hints, so it keeps missing until the game
hits its step limit.

## 5. Use the hints

Keep a range, and narrow it with each hint:

```python
import random

from agentplaykit.core import Agent


class Lucky(Agent):
    kind = "scripted"

    def reset(self, seed, agent_id):
        self.rng = random.Random(seed)

    def act(self, request):
        low, high = 1, request["observation"]["high"]
        for guess, hint in request["observation"]["history"]:
            if hint == "higher":
                low = guess + 1
            elif hint == "lower":
                high = guess - 1
        return {"action": self.rng.randint(low, high), "reasoning": f"between {low} and {high}"}
```

```bash
agentplaykit play examples/guess/lucky.yaml
```

```text
finished: player wins in 6 steps, cost $0.0000 -> runs/guess-1.jsonl
```

Play 20 games to see how good it is:

```bash
agentplaykit play examples/guess/lucky.yaml --runs 20
```

```text
guess: 20 runs, seeds 1 to 20
reasons:   finished 20
outcomes:  player 20
steps:     mean 7.10, stdev 3.24, min 1, max 13
cost:      mean $0.0000, max $0.0000, total $0.0000
summary -> runs/guess-summary.json
```

It wins every game. The bisect agent, which always guesses the middle, needs 6.40 guesses on
average over the same 20 seeds, against 7.10 for yours.

Open the replay with `agentplaykit view runs/guess-1.jsonl` to see each guess with its
reasoning.

## 6. Test it

```bash
agentplaykit test examples/guess/lucky_agent.py --world examples/guess/guess_world.py
```

```text
Lucky (agent) from lucky_agent.py
ok   AGT-001 replies with legal actions in guess
ok   AGT-006 declares capabilities
ok   AGT-007 deterministic under the same seed
ok   LOG-004 its episodes write logs that validate
all 4 checks passed
```

The test plays your agent in the world and checks that its replies are legal, that it gives the
same moves for the same seed, and that its games write valid logs. The rules are in the
specification linked at the end of this page.

## What you learned

- An agent is a class with an `act` method that turns a request into a reply.
- An illegal move comes back as `last_error`, and three in a row forfeit the game.
- Taking randomness from the seed in `reset` makes every game repeatable.
- `--runs` and `agentplaykit test` tell you how good and how sound an agent is.

## Next

- Start your own agent from a working one: `agentplaykit new agent my-bot`.
- Add memory, a persona or format help to any agent without changing it:
  [Add behaviour with wrappers](../guides/wrappers.md).
- Compare your agent with others: [Compare agents](../guides/reports.md).

Details: [SPEC-002](../specs/SPEC-002-agent.md).
