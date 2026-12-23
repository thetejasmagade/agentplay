# Play it yourself

Take a seat in any world and play against a model, a scripted opponent or another agent, in
the terminal or in the browser. It is the quickest way to learn a world, to test a world you
are writing, and to feel how strong a model is.

## Tic-tac-toe in the terminal

```bash
agentplaykit play --human
```

This plays the built-in demo with you as `o` against `scripted/minimax`, a perfect player. Each
empty cell shows the number to type:

```text
demo: tic-tac-toe, you play o against a perfect player (scripted/minimax)
tic-tac-toe: you are o.
Tic-tac-toe on a 3x3 board. Cells are numbered 0-8, ...
type a move, ? to list the legal moves, rules, > text to send a message, or resign

   0 | 1 | 2
   3 | 4 | 5
   6 | 7 | x

you: o
turn: o
legal moves: 0 1 2 3 4 5 6 7
your move (o): 4
...
```

A move that is not legal is refused at once, and you type again:

```text
your move (o): 2
  2 is not a legal move; legal moves: 1 3 5 6
your move (o): 3

the game is over:
   o . x
   o o x
   . x x

you: o
turn: o
finished: x wins in 7 steps, cost $0.0000 -> runs/tic-tac-toe-demo-7.jsonl
```

A perfect player cannot be beaten: a draw is the best you can do.

## Take a seat in any scenario

`--human` replaces one agent of a scenario with you, keeping its id:

```bash
agentplaykit play my-scenario.yaml --human black
```

Without an id you play the first agent. A scenario can also seat you itself:

```yaml
agents:
  - {id: white, use: human, config: {name: sam}}
  - {id: black, use: scripted/chess, config: {level: 1}}
```

`name` (default `you`) is how reports list you: `human:sam`.

## Chess in the browser

```bash
agentplaykit example chess
agentplaykit play examples/chess/vs-level-1.yaml --human white --live
```

With `--live` you play in the run page. On your turn it shows **Your move**: click a piece and
then its square, or pick a move from the buttons. When a pawn promotes, it asks which piece. In
worlds whose moves are cell numbers, such as tic-tac-toe, click a cell. The page also has a
message box, sent with your next move, and a **Resign** button.

`scripted/chess` has three levels; see [Chess](chess.md#play-against-a-scripted-opponent) for
how strong each one is. Set `level: 2` or `3` in the example when level 1 is too easy.

In the terminal (leave out `--live`) the same game draws the board in letters, your side at
the bottom, and lists the rest of your observation below it:

```text
  8  r n b q k b n r
  7  p p p p . p p p
  6  . . . . p . . .
  5  . . . . . . . .
  4  . . . . P . . .
  3  . . . . . . . .
  2  P P P P . P P P
  1  R N B Q K B N R
     a b c d e f g h

...
legal moves: Nc3 Na3 Qe2 Qf3 Qg4 Qh5 Ke2 Be2 Bd3 Bc4 Bb5 Ba6 Nh3 Ne2 Nf3 a3 a4 b3 b4 c3 c4 d3 d4 f3 f4 g3 g4 h3 h4 e5
your move (white): Nf3
```

Typing `resign` ends the game at once:

```text
your move (white): resign
...
forfeit: black wins in 4 steps, cost $0.0000 -> runs/chess-vs-level-1-1.jsonl
  why: white resigned
```

## What you see, and what you do not

You get exactly what a model gets in your seat:
- the world's rules, once at the start;
- your observation (the board, drawn when the world declares one, otherwise as JSON);
- your legal moves;
- messages sent to you or to everyone, and notes such as a dropped message;
- why your last move was rejected, if it was.

You never see another agent's observation, its reasoning or a private message between others
while the game plays. In the browser the live server does not even send them to the page, so
they cannot be read in the browser's developer tools. When the game is over, the page shows the
whole replay, reasoning included.

## Terminal commands

| Type | What it does |
| --- | --- |
| a move | plays it: `4`, `e4`, `Nf3`, or a sentence such as `I play e4` |
| `?` | lists all legal moves (when there are more than 40) |
| `rules` | prints the rules again |
| `> text` | sends a message to everyone with your next move |
| `>@id text` | sends a message to one agent |
| `resign` | gives up: you lose by forfeit |
| Ctrl+C | stops the run |

A refused move is never sent to the world, so it does not count as an illegal move.

## Good to know

- A game with a person has no time limit, unless the scenario sets `limits.max_seconds`.
- `--runs 3` plays three games in a row, each with the next seed.
- The log records you like any agent (`kind: human`), so `view`, `report` and the evaluators
  work on your games: the [strategy](strategy.md) evaluator rates your moves too.
- Experiments, benchmark runs, tournaments and `model check` refuse a human player
  ([`human.not_here`](../troubleshooting.md#human.not_here)): they play many games and measure
  agents, not people.
- Without a terminal (input from a pipe or a script), use `--live`
  ([`human.no_terminal`](../troubleshooting.md#human.no_terminal)).

Details: [SPEC-027](../specs/SPEC-027-human-play.md).
