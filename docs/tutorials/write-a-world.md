# Write a world

In this tutorial you read a complete world, play it, test it against AgentPlay's rules for
worlds, break it on purpose, and change one of its rules. The world is a number-guessing game in
under 50 lines of Python. You need AgentPlay [installed](../install.md); no API key.

## 1. Get the example

```bash
agentplaykit example guess
```

```text
copied examples/guess
next: agentplaykit play examples/guess/scenario.yaml
```

The folder holds the world (`guess_world.py`), an agent that plays it (`bisect_agent.py`) and a
scenario that puts them together (`scenario.yaml`).

## 2. Read the world

Open `examples/guess/guess_world.py`. A world is a class that subclasses `Environment`. The
class says who plays, what they see, which moves are legal, and what a move does. AgentPlay
does the rest: turns, illegal moves, limits and the log.

The class starts with its name, version, and the rules text that every agent reads:

```python
--8<-- "examples/guess/guess_world.py:10:12"
--8<-- "examples/guess/guess_world.py:15:15"
```

**Starting a game.** `reset` starts a new game. Every random choice comes from `seed`, so the
same seed always gives the same game:

```python
--8<-- "examples/guess/guess_world.py:17:20"
```

**Who plays, and when.** `agents` names the players for the whole game. `to_act` names who moves
now; it is empty once `done` is true:

```python
--8<-- "examples/guess/guess_world.py:22:29"
```

**What a player sees.** `observe` returns what one player may see, and `actions` describes the
legal moves, as a list or, as here, a JSON Schema:

```python
--8<-- "examples/guess/guess_world.py:31:35"
```

**Moves.** `check` returns `None` for a legal move, or an error that says what a legal move looks
like. AgentPlay shows that error to the agent. `apply` makes the move, and AgentPlay calls it
only for moves that passed `check`:

```python
--8<-- "examples/guess/guess_world.py:37:44"
```

**The result.** `outcome` names the winners and gives every player a score, once the game is
over:

```python
--8<-- "examples/guess/guess_world.py:46:47"
```

You never write the step that applies a move. AgentPlay calls `check` and `apply`, turns away a
player who moves out of turn, and makes sure an illegal move never changes the game. Everything
you return must be plain JSON data: numbers, strings, lists and dicts.

The file has two more lines after `version`, `analyst` and `analysis`. They are optional. They
let AgentPlay judge every guess after the game; see [Strategy analysis](../guides/strategy.md).

## 3. Play it

The scenario names the world and the agent by their file names, so nothing needs registering:

```yaml
--8<-- "examples/guess/scenario.yaml:4:"
```

```bash
agentplaykit play examples/guess/scenario.yaml
```

```text
note: running code from .../examples/guess/guess_world.py; it runs with your permissions
note: running code from .../examples/guess/bisect_agent.py; it runs with your permissions
finished: player wins in 4 steps, cost $0.0000 -> runs/guess-1.jsonl
```

The notes remind you that a `.py` file in a scenario runs as ordinary Python code. The agent
always guesses the middle of what is left, so it finds a number from 1 to 100 in a few guesses.

## 4. Test it

`agentplaykit test` plays the world many times and checks it against the rules every world
must follow:

```bash
agentplaykit test examples/guess/guess_world.py
```

```text
Guess (world) from guess_world.py
ok   ENV-001 can be created with no config and reset
ok   ENV-001 reset discards earlier state
ok   ENV-002 deterministic under 5 seeds
...
ok   ENV-012 an illegal action is rejected without change
ok   ENV-014 step never raises on odd agent input
ok   ENV-015 outcome names winners and scores every agent
ok   ENV-017 describe has name, version, rules, simultaneous
ok   LOG-004 episodes write logs that validate
all 13 checks passed
```

Each line names the rule it checks, from the specification linked at the end of this page.

## 5. Break it on purpose

In `reset`, remove `seed` from `random.Random(seed)`, so the secret no longer depends on the
seed:

```python
        self.secret = random.Random().randint(1, self.high)
```

Test again:

```bash
agentplaykit test examples/guess/guess_world.py
```

```text
FAIL ENV-002 deterministic under 5 seeds: seed 0: two episodes with the same actions differ
1 of 13 checks failed
```

A world that ignores its seed can't be replayed, and two agents can't be compared on the same
games. The test tells you which rule broke. Put `seed` back before you go on.

## 6. Change a rule

The world reads `high` from its config. Open `examples/guess/scenario.yaml` and change
`config: {high: 100}` to `config: {high: 10}`, then play again:

```bash
agentplaykit play examples/guess/scenario.yaml
```

```text
...
finished: player wins in 3 steps, cost $0.0000 -> runs/guess-1.jsonl
```

A smaller range takes fewer guesses.

## What you learned

- A world is one class with nine methods: `reset`, `agents`, `done`, `to_act`, `observe`,
  `actions`, `check`, `apply` and `outcome`.
- A scenario can use a world straight from its `.py` file.
- `agentplaykit test` checks a world against the rules and names the one it breaks.

## Next

- Start your own world from a working one: `agentplaykit new world my-game` writes a world, a
  scenario and a test.
- Turn-based worlds with text or list moves need less code with the
  [world helpers](../guides/world-helpers.md).
- A world without Python: [Worlds without code](../guides/worlds-without-code.md), or a server in
  any language: [Worlds over HTTP](../guides/http-worlds.md).
- Make an agent to play your world: [Write an agent](write-an-agent.md).

Details: [SPEC-001](../specs/SPEC-001-environment.md).
