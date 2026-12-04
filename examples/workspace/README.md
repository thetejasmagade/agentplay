# Workspace examples

Agents share one isolated computer and work on a task; checks they never see decide the result
([SPEC-030](../../specs/SPEC-030-shared-workspace.md), guide:
[docs/guides/workspaces.md](../../docs/guides/workspaces.md)). Each needs Docker or Podman, and
runs with scripted stand-ins and no key:

```bash
agentplaykit play examples/workspace/calculator.yaml   # a web page, checked in a headless browser
agentplaykit play examples/workspace/todo-cli.yaml     # a command-line tool, checked by commands
agentplaykit play examples/workspace/csv-report.yaml   # a report from a CSV file, for a judge
agentplaykit view runs/calculator-1.jsonl               # every turn, every diff, and the page
```

Put models in place of the scripted agents to watch models work together.
