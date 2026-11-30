# ADR-0006: The reference world is called tic-tac-toe
- Status: Accepted
- Date: 2026-11-30

## Context
The two-player reference world was called `ox`, a placeholder from the development plan. The
name is unclear to anyone who has not read the plan; "tic-tac-toe" is understood at once.

## Decision
- The world's registry name is `tic-tac-toe` (`use: tic-tac-toe`), its class `TicTacToe` in
  `agentplaykit.envs.tic_tac_toe`, and logs record `"world": {"name": "tic-tac-toe"}`.
- The scripted perfect player keeps its name `scripted/minimax`; its class is `MinimaxTicTacToe`.
- Examples, the built-in demo (`tic-tac-toe-demo`) and docs use the new name.
- No `ox` alias is kept: AgentPlay is pre-1.0 and has few users, so a clean break is simpler
  than carrying an old name. The release is a minor version bump (0.3.0) with a migration note.

## Consequences
Scenarios with `use: ox` stop working: `agentplaykit check` reports `unknown world "ox"` and
points to `agentplaykit env list`, which lists `tic-tac-toe`. Replace `use: ox` with
`use: tic-tac-toe`. Old logs keep their old
world name; the log format itself is unchanged.
