# Write a world with helpers

Most worlds share the same bookkeeping: whose turn it is, how many rounds are left, and whether a
move is valid. The helpers in `agentplaykit.worlds` do that for you, so you write only what makes
your world different. A world built with them is an ordinary world: the runner, logs, viewer and
reports treat it like any other.

| Helper | Gives you |
| --- | --- |
| `TurnBased` | Turn order, rounds, `self.history` of accepted moves, `self.rng`, `finish()`, a default outcome |
| `TextMoves` | Free-text moves: a length limit, `too_long: cut`, and a hint when a model sends a placeholder word |
| `ChoiceMoves` | One move from a list, with forgiving matching (`"4"` for `4`, `"Rock "` for `"rock"`) |

Combine `TurnBased` with one of the two move helpers.

## Start from a working world

```bash
agentplaykit new world auction
```

```text
wrote auction/auction_world.py
wrote auction/scenario.yaml
wrote auction/test_auction.py
```

`auction_world.py` is a complete world built with the helpers: each player picks a number from
1 to 5, and after 3 rounds the higher total wins. Play it, and check it against the rules for
worlds:

```bash
cd auction
agentplaykit play scenario.yaml
agentplaykit test auction_world.py
```

```text
finished: a wins in 6 steps, cost $0.0000 -> runs/auction.jsonl
...
all 13 checks passed
```

`test_auction.py` runs the same checks with pytest (`pip install pytest`, then `pytest`). Change
the world's `observe`, `legal` and `play` to make it your own.

## A text world: a debate

Each move is one argument, as free text. `TextMoves` checks the length and gives a clear hint when
a model sends only a placeholder word:

```python
--8<-- "examples/debate/debate_world.py:28:59"
```

The whole file, with the rules text, is
[`examples/debate/debate_world.py`](https://github.com/thetejasmagade/agentplay/blob/master/examples/debate/debate_world.py)
(`agentplaykit example debate` copies it).

## A choice world: negotiation

Each move is one choice from a list:

```python
--8<-- "examples/negotiation/negotiation_world.py:37:69"
```

The whole file is
[`examples/negotiation/negotiation_world.py`](https://github.com/thetejasmagade/agentplay/blob/master/examples/negotiation/negotiation_world.py)
(`agentplaykit example negotiation` copies it).

## What to write

| Method or attribute | When |
| --- | --- |
| `observe(agent)` | Always: what this agent sees |
| `legal(agent)` | With `ChoiceMoves`: the moves allowed now |
| `play(agent, move)` | When a move changes state; return a dict to add to the step's `info` |
| `setup(seed)` | When a game needs state, such as private values or a hidden target |
| `outcome()` | When the result is not "the agents in `self.winners` win" |
| `players`, `rounds` | To set the agents and the number of moves each. Config `players` and `rounds` override them, and `rounds: null` means no limit. |
| `move_name`, `max_chars`, `too_long` | With `TextMoves`. Config overrides `max_chars` and `too_long`. |

Call `self.finish(winners)` to end a game early.

## Every error says what a valid move looks like

Small models recover when a refused move tells them what to send. The helpers write errors like
these for you:

```text
your action was just the word "argument"; write the argument itself as the action,
for example {"action": "<your argument as plain text>"}, not only in "say"

"scissors" is not a legal move; legal moves: 1, 2, 3, "rock", "paper". Reply like {"action": 1}
```

If you write your own `check`, do the same.

## Test it against sloppy models

Small models make the same mistakes again and again: a placeholder word such as "argument" as the
move, text far too long, prose with no JSON, the move under the wrong key, a number sent as text.
The **sloppy model** makes those mistakes on purpose, so you can see how your world copes before
real models play it:

```bash
agentplaykit test auction_world.py --sloppy
```

```text
sloppy models vs Auction from auction_world.py (5 seeds per mistake)
word_only   5 finished, 0 forfeits
too_long    5 finished, 0 forfeits
prose       5 finished, 0 forfeits
wrong_key   5 finished, 0 forfeits
fenced      5 finished, 0 forfeits
wrong_type  5 finished, 0 forfeits
empty       5 finished, 0 forfeits
repeat      5 finished, 0 forfeits
ambiguous   5 finished, 0 forfeits
```

The starter copes with every mistake. Here is a text world whose own `check` returns only
`"too long"`:

```text
sloppy models vs Pitch from pitch_world.py (5 seeds per mistake)
word_only   4 finished, 1 forfeits
            error: "too long"  <- does not say what a valid move looks like
too_long    5 finished, 0 forfeits
            error: "too long"  <- does not say what a valid move looks like
...
```

A model can't learn from that error. Changing it to
`too long: 120 characters; send at most 80, like {"action": "Buy it: it saves you an hour a day."}`
clears every flag. The check counts an error as helpful when it shows an example, such as
`{"action": ...}`, or uses words such as "legal", "valid", "like" or "must be".

In pytest, use `run_with_sloppy_models` from `agentplaykit.testkit`, as the starter's test does:

```python
from agentplaykit.testkit import run_with_sloppy_models


def test_small_model_mistakes_do_not_break_it():
    for result in run_with_sloppy_models(Auction, seeds=3):
        assert result.failed == 0, result
        assert result.forfeits == 0, result
        assert result.unhelpful == [], result
```

The mistakes are `word_only`, `too_long`, `prose`, `wrong_key`, `fenced`, `wrong_type`, `empty`,
`repeat` and `ambiguous`. `SloppyModel({"mistakes": [...], "rate": 0.5, "recover_after": 2})` is
also an ordinary agent you can put in a scenario.

## Rejected replies and `max_steps`

Every rejected reply uses up a step. For worlds where small models often need a second try, count
only accepted moves:

```yaml
limits:
  max_steps: 16
  count_rejected_steps: false   # rejected replies don't count toward max_steps
  max_illegal: 5                # but 5 rejected replies in a row still forfeit
```

Details: [SPEC-017](../specs/SPEC-017-world-helpers.md) (world helpers) and
[SPEC-018](../specs/SPEC-018-scaffolding-and-sloppy-model.md) (starters and the sloppy model).
