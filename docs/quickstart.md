# Quickstart

In about ten minutes you will play a game between two agents, read its log, watch the replay,
write your own scenario, and rank three agents in a tournament. Nothing here needs an API key.

First [install AgentPlay](install.md), then open a terminal in an empty folder.

## 1. Play the demo

```bash
agentplaykit play
```

```text
demo: Built-in demo, a perfect player (x) against a random one (o). No API key needed.
finished: x wins in 5 steps, cost $0.0000 -> runs/tic-tac-toe-demo-7.jsonl
```

Two scripted agents played tic-tac-toe. AgentPlay wrote every observation, move and result to
`runs/tic-tac-toe-demo-7.jsonl`, one JSON event per line:

```bash
head -3 runs/tic-tac-toe-demo-7.jsonl
```

```text
{"seq":0,"ts":"...","type":"run_start","log_version":1,"run_id":"...","seed":7,"world":{"name":"tic-tac-toe", ...
{"seq":1,"ts":"...","type":"turn_start","step":0,"to_act":["x"]}
{"seq":2,"ts":"...","type":"observation","agent":"x","step":0,"data":{"board":[null,null,null, ...
```

Scores, reports and replays all come from this file. [The run log](guides/run-log.md) lists
every event.

## 2. Watch the replay

```bash
agentplaykit view runs/tic-tac-toe-demo-7.jsonl
```

```text
page -> runs/tic-tac-toe-demo-7.html
```

The page opens in your browser. Step through the game move by move. The page is one file, so
you can send it to someone or open it offline.

## 3. Write your own scenario

A scenario is a YAML file that names a world, its agents and its limits. Save this as
`my-game.yaml`:

```yaml
agentplay: 1
name: my-game
seed: 7
world: {use: tic-tac-toe}
agents:
  - {id: x, use: scripted/minimax}
  - {id: o, use: scripted/random}
```

Check it, then play it:

```bash
agentplaykit check my-game.yaml
agentplaykit play my-game.yaml
```

```text
ok: my-game (world tic-tac-toe; agents x, o)
finished: x wins in 5 steps, cost $0.0000 -> runs/my-game-7.jsonl
```

`check` reports every mistake in the file without running anything. [Scenario file](guides/scenarios.md)
explains the fields.

## 4. Swap in a real model

Replace the `x` agent with a model. To use [Ollama](https://ollama.com) on your computer (free,
no key), start Ollama and pull a model with `ollama pull llama3.2`, then change the line to:

```yaml
  - {id: x, use: ollama, config: {model: "llama3.2"}}
```

For a hosted service, use its preset and put its key in the environment variable it reads.
OpenRouter reads `OPENROUTER_API_KEY`:

```yaml
  - {id: x, use: openrouter, config: {model: "meta-llama/llama-3.2-3b-instruct"}}
```

Without the key, AgentPlay stops before it sends anything and tells you what to set:

```text
error: could not start agent "openrouter": environment variable OPENROUTER_API_KEY is not set (the openrouter adapter reads its API key from it) (my-game.yaml:agents[0].config) -> export OPENROUTER_API_KEY=<your key>, or set api_key_env: null for servers that need no key [config.missing_key]
```

Every model gets the same prompt, rules and limits, so you can swap one for another and compare
them. [Use hosted models](guides/models.md) lists every service and setting. Small local models
often need help with the reply format: see [Run small local models](guides/small-models.md).

## 5. Get the examples

AgentPlay comes with examples. Copy the three that the next steps use into this folder:

```bash
agentplaykit example tic-tac-toe-chat treasure arena
```

```text
copied examples/arena
copied examples/tic-tac-toe-chat
copied examples/treasure
```

`agentplaykit example` on its own lists all of them.

## 6. Let agents talk

In this example the two agents send each other messages between moves:

```bash
agentplaykit play examples/tic-tac-toe-chat/scenario.yaml
```

```text
finished: x wins in 5 steps, cost $0.0000 -> runs/tic-tac-toe-chat-7.jsonl
```

Open the replay with `agentplaykit view runs/tic-tac-toe-chat-7.jsonl` to read the chat next to
the board. To watch a game while it happens, add `--live` to `agentplaykit play`. See
[Watch and replay](guides/viewer.md).

## 7. Run many games

One game tells you little. `--runs` plays the same scenario on many seeds and sums them up:

```bash
agentplaykit play examples/treasure/scenario.yaml --runs 20
```

```text
treasure: 20 runs, seeds 1 to 20
reasons:   finished 17, step_limit 3
outcomes:  none 3, seeker 17
problems:  3x [limit.steps] the run reached limits.max_steps (40)
           try: raise limits.max_steps
           first: runs/treasure-5.jsonl
steps:     mean 20.30, stdev 14.91, min 1, max 40
cost:      mean $0.0000, max $0.0000, total $0.0000
treasure: pass rate 35% (7/20), mean score 16.8235
summary -> runs/treasure-summary.json
```

A random walker hunts for treasure. Three runs hit the step limit, and the summary says which
limit and what to change. The last line comes from the scenario's own checker.

## 8. Rank agents in a tournament

To rank several agents, list them as entrants. Every agent then plays every other, on both
sides, on the same seeds:

```bash
agentplaykit play examples/arena/scenario.yaml
```

```text
arena: 3 entrants, 6 seatings x 4 games = 24 games; cost cap per game $0.10, $1.00 in total
[1/24] minimax (x) vs random (o), seed 1: finished -> runs/arena-minimax-vs-random-1.jsonl
...
tic-tac-toe 1 · 24 rated games
  #  competitor  games  score rate          rating (95%)         cost/game
  1  minimax        16  1.00 (0.81-1.00)    1960 (1919-2005)     $0.0000
  2  random         16  0.25 (0.10-0.49)    1338 (1202-1438)     $0.0000
  3  random-2       16  0.25 (0.10-0.49)    1338 (1200-1431)     $0.0000
  random and random-2: intervals overlap, not clearly different
...
report -> runs/report.html
```

Each rating has a 95% range. When two ranges overlap, the table says the agents are not clearly
different. With 24 games, that is honest: the two random players are the same agent.
`runs/report.html` holds the full report. See [Compare agents](guides/reports.md).

## Next

- Make your own game: [Write a world](tutorials/write-a-world.md), or
  [a world without code](guides/worlds-without-code.md).
- Plug in your own AI: [Write an agent](tutorials/write-an-agent.md).
- Run hundreds of games across settings: [Run experiments](guides/experiments.md).
