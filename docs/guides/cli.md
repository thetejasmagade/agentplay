# Command line

| Command | Does |
| --- | --- |
| `agentplaykit play [scenario]` | Run a scenario; with no argument, a built-in demo |
| `agentplaykit play s.yaml --runs 20` | Run 20 seeds and print a summary |
| `agentplaykit play s.yaml --live` | Run it and watch live in your browser |
| `agentplaykit play s.yaml --human [ID]` | Play agent `ID` (default: the first) yourself, in the terminal, or in the browser with `--live`; with no scenario, tic-tac-toe against a perfect player. See [Play it yourself](play-yourself.md) |
| `agentplaykit view run.jsonl` | Write and open a replay page (a `-summary.json` gives the summary page) |
| `agentplaykit view --live run.jsonl` | Follow a run another process is writing |
| `agentplaykit play arena.yaml` | Play a tournament (a scenario with `tournament:`), then write the report |
| `agentplaykit report runs/` | Compare agents across logs, summaries or folders: leaderboard, ratings, costs |
| `agentplaykit experiment plan\|run\|status ...` | Plan, run (`--workers N`, `--fresh`, `--stop-on-error`) or check on an experiment file |
| `agentplaykit bench run <suite> --agent <agent>` | Score an agent on a benchmark suite (`--name`, `--workers N`, `--budget USD`, `--out DIR`); see [Benchmarks](benchmarks.md) |
| `agentplaykit bench verify <submission>` | Recompute a submission's scores from its logs; exits 1 on any difference |
| `agentplaykit bench board <submissions...> --out DIR` | Build a leaderboard page (`board.html`, `board.json`, replays) |
| `agentplaykit bench lock <suite>` | Hash a suite and measure its baseline and reference agents into `suite.lock` |
| `agentplaykit model check --agent <agent>` | Play short games three ways (as configured, `+format_hints`, `+constrained`) and recommend a setting (`--games N`, `--worlds`, `--out DIR`, `--workers N`, `--budget USD`); exits 1 if none plays reliably. See [Small models](small-models.md) |
| `agentplaykit example [NAME...] [--all] [--dir DIR]` | List the examples that come with AgentPlay, or copy them into `examples/` here (with any example they refer to; nothing is overwritten), so the docs' `examples/...` commands work after `pip install` |
| `agentplaykit path [--add]` | Show where the `agentplaykit` command is and whether it is on PATH; `--add` puts it on PATH for new terminals (run it as `python -m agentplaykit path --add` when the command is not found) |
| `agentplaykit sandbox prune` | Remove leftover sandbox containers and kept workspaces (only AgentPlay's) |
| `agentplaykit workspace list` | List the workspaces on this machine ([Workspaces](workspaces.md)) |
| `agentplaykit workspace exec RUN [--root] [--member M] -- COMMAND` | Run one command in a running workspace; what it changes is attributed to `operator` |
| `agentplaykit workspace shell RUN [--root] [--member M]` | Open a shell in a running workspace |
| `agentplaykit workspace rm RUN` | Remove a kept workspace |
| `agentplaykit check s.yaml` | Report every problem in a scenario without running or importing code |
| `agentplaykit check my-world.yaml` | Report every problem in a world file, with the field and a hint ([worlds without code](worlds-without-code.md)) |
| `agentplaykit env list` | List available worlds |
| `agentplaykit env list openspiel` | List every OpenSpiel game, featured ones marked (needs the `openspiel` extra); see [Game library](game-library.md) |
| `agentplaykit test file.py [--world tic-tac-toe]` | Check a world or agent against the specs |
| `agentplaykit test my-world.yaml` | Check a world file against the specs |
| `agentplaykit test http://127.0.0.1:8765` | Check a world server against the protocol; a scenario with an `http` world starts its server first ([Worlds over HTTP](http-worlds.md)) |
| `agentplaykit world serve tic-tac-toe [--port N] [--config JSON]` | Serve a Python world (a name, `MODULE:Class` or `file.py:Class`) over the HTTP world protocol |
| `agentplaykit test world.py --sloppy` | Play a world against models that make small-model mistakes, and report how it copes |
| `agentplaykit new world\|agent\|wrapper NAME [--dir DIR]` | Create a working starter: code, a scenario and a test |
| `agentplaykit new world NAME --kind matrix\|quiz\|conversation` | Create a world file with no code, and a scenario that plays it |
| `agentplaykit new workspace NAME` | Create a scenario where agents share a computer for a task, with each kind of check ([Workspaces](workspaces.md)) |
| `agentplaykit new browser NAME` | Create a scenario where agents use a headless browser on a local site, with each kind of check ([The browser world](browser.md)) |
| `agentplaykit doctor` | Check the installation (never prints key values) |

`play` options: `--seed N`, `--out PATH` (a directory with `--runs`), `--max-steps N`,
`--max-cost USD`, `--runs N`, `--live`, `--human [ID]`, `--no-open`. `report` options: `--out DIR`, `--no-open`,
`--no-pages`. Add `--debug` before the command to see tracebacks.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The run ended and its log was written (also for forfeits and limits) |
| 1 | Run problem: the world crashed or a provider failed |
| 2 | Usage or scenario error |
| 3 | Environment problem (see `doctor`) |

## Error messages

Every user mistake is one line that names the file, the field and the fix:

```text
error: unknown world "tic-tac-tow": not a file, or a local, installed or built-in name (s.yaml:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list`
```
