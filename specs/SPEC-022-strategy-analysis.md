# SPEC-022: Strategy analysis

- **Status:** Draft
- **Milestone:** v0.14 "Behaviour and strategy"
- **Owners:** lead maintainer

## 1. Purpose
Show **how well** an agent plays, move by move, not only the final result: how often it picks the
best move, how much each mistake costs, where its blunders are, how it opens, and whether it
learns over a series of games. A world that can judge its own positions provides an **analyst**,
and AgentPlay does the rest from the logs.

## 2. Terms
Keywords MUST, SHOULD and MAY follow RFC 2119.
- **Analyst:** a pure function, shipped with a world, that values each legal action in a given
  observation.
- **Move value:** the analyst's value of an action, from the acting agent's point of view.
- **Regret:** the best move value minus the chosen move's value (0 for a best move).
- **Blunder:** a move whose regret is at least the world's `blunder_threshold`.

## 3. Requirements

### Analysts
- **STR-001** A world MAY provide an analyst: a class with `values(observation, legal_actions)
  -> {action: value}`, deterministic and without side effects, named by the world's
  `analyst` attribute or registered under the entry-point group `agentplaykit.analysts` with
  the world's name and version.
- **STR-002** Analysts MUST be used only by evaluators reading logs, never during a run, and MUST
  NOT receive the running world (EVL-003): they get the logged observation and legal actions.
- **STR-003** A world with an analyst MUST state in `describe()` its `blunder_threshold` and what
  a value means (for example "1 win, 0 draw, -1 loss with perfect play").
- **STR-004** Tic-tac-toe MUST ship an analyst using minimax values, with a blunder being a move
  that turns a won or drawn position into a worse result with perfect play.

### The `strategy` evaluator
- **STR-005** The framework MUST ship an evaluator `strategy` that, for every move in a log of a
  world with an analyst, computes the move value, the best value and the regret, and returns per
  agent: accuracy (share of best moves), mean regret, blunders per move, and each blunder with
  its `seq`, the move played and the best moves.
- **STR-006** The evaluator MUST cache analyst results by observation, and MUST skip (and say so)
  moves whose analysis takes longer than `max_ms_per_move` (default 2000).

### Across games
- **STR-007** Reports MUST show each competitor's opening: the distribution of its first move per
  world and role, with counts.
- **STR-008** Reports MUST show learning for series of games between the same competitors
  (tournaments, `--runs`, experiments): the result in the first third of games against the
  last third, in game order, with intervals, and say "no clear change" when the intervals
  overlap.
- **STR-009** A world MAY declare the best response to an opponent with a known weakness (a
  scripted bot that favours one move); reports MUST then show how often the agent played it, by game
  third, as a measure of exploiting the weakness.

### Reports and viewer
- **STR-010** Reports MUST add a strategy section per world with an analyst: accuracy, mean regret
  and blunder rate per competitor with 95% intervals, and its five worst blunders linked to
  their replay turns.
- **STR-011** For grid views (ENV-019), the viewer MUST mark blunders on the turn list and, on a
  blunder's turn, highlight the best moves on the board.
- **STR-012** The docs MUST show how to write an analyst for a custom world, with the treasure
  hunt (distance to the treasure) as the worked example.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| STR-001..004 | `STR-001`..`STR-004` | analyst lookup; purity check; tic-tac-toe values against known positions |
| STR-005..006 | `STR-005`, `STR-006` | minimax scores accuracy 1 and regret 0; random play gives known blunders; cache and timeout |
| STR-007..009 | `STR-007`..`STR-009` | openings; a scripted agent that improves after game 5; exploiting a biased rock-paper-scissors bot |
| STR-010..012 | `STR-010`..`STR-012` | report section; viewer marks in a browser test; docs example runs |

## 5. Examples

```python
class TicTacToeAnalyst:
    def values(self, observation, legal_actions):
        board, me = observation["board"], observation["you"]
        return {a: minimax_value(play(board, a, me), me) for a in legal_actions}
```

```text
strategy: tic-tac-toe (60 runs)     accuracy   mean regret   blunders/move
minimax                             1.00       0.00          0.00
qwen2.5-3b                          0.71       0.18          0.09
llama3.2-3b                         0.58       0.31          0.16
```

## 6. Open questions
- Approximate analysts (search with a time limit) for worlds too big to solve exactly.
- Strategy summaries in words, produced by a judge from the analyst's numbers.

## 7. Change log
- 2026-12-01: Initial draft.

## Changes to other specs on acceptance
- **SPEC-001, new ENV-0xx:** the optional `analyst`, `blunder_threshold` and best responses.
- **SPEC-006:** the entry-point group `agentplaykit.analysts`.
- **SPEC-010, SPEC-012 and SPEC-013:** the `strategy` evaluator, viewer marks and report sections.
- 2026-12-02: Moved to v0.14, after the chess world (SPEC-024) in v0.13.
