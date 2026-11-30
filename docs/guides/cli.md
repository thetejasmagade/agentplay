# Command line

| Command | Does |
| --- | --- |
| `agentplaykit play [scenario]` | Run a scenario; with no argument, a built-in demo |
| `agentplaykit play s.yaml --runs 20` | Run 20 seeds and print a summary |
| `agentplaykit check s.yaml` | Report every problem in a scenario without running or importing code |
| `agentplaykit env list` | List available worlds |
| `agentplaykit test file.py [--world ox]` | Check a world or agent against the specs |
| `agentplaykit doctor` | Check the installation (never prints key values) |

`play` options: `--seed N`, `--out PATH` (a directory with `--runs`), `--max-steps N`,
`--max-cost USD`, `--runs N`. Add `--debug` before the command to see tracebacks.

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
error: unknown world "oxx": not a file, or a local, installed or built-in name (s.yaml:world.use) -> did you mean "ox"? run `agentplaykit env list`
```
