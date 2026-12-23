# World settings

Every built-in world, and the settings it takes under `world.config`. Worlds with many
settings have a full table in their own guide.

```yaml
world: {use: rps, config: {rounds: 5}}
```

| World | Settings | Full table |
| --- | --- | --- |
| `tic-tac-toe` | none | |
| `rps` | `rounds` | [below](#rps) |
| `blank` | `agents`, `turns` | [below](#blank) |
| `chess` | `players`, `max_moves`, `at_limit`, `fen`, `talk` | [Chess](chess.md#settings) |
| `openspiel/<game>` | `params`, and `game` with plain `openspiel` | [below](#openspiel) |
| `sandbox` | `task`, `checks`, `image`, `files`, `setup`, `check_files`, `resources`, `timeouts`, `max_output_chars`, `pull`, `runtime` | [Sandbox tasks](sandbox.md#write-a-task) |
| `workspace` | `task`, `members`, `mode`, `turns`, `network`, `checks` and more | [Workspaces](workspaces.md#every-field) |
| `browser` | `task`, `site`, `network`, `allow`, `read_only`, `checks` and more | [Browser tasks](browser.md#every-field) |
| `http` | `url`, `start` or `image`, and more | [below](#http) |
| a world file (`.yaml`) | depends on its `kind` | [Worlds without code](worlds-without-code.md#every-field) |

## `rps`

Rock-paper-scissors. Both agents choose each round without seeing the other's choice.

| Setting | Default | What it does |
| --- | --- | --- |
| `rounds` | `3` | rounds to play |

## `blank`

The smallest complete world, and a template for new ones: each move is accepted, and the run
ends after `turns` moves.

| Setting | Default | What it does |
| --- | --- | --- |
| `agents` | `["a"]` | the agent IDs |
| `turns` | `3` | moves before the run ends |

## `openspiel`

Any [OpenSpiel game](game-library.md), named in `use`:

```yaml
world: {use: openspiel/goofspiel, config: {params: {num_cards: 6}}}
```

| Setting | What it does |
| --- | --- |
| `params` | OpenSpiel's options for the game; `check` lists them, with their defaults, when one is misspelled |
| `game` | the game's name, when `use` is plain `openspiel` |

## `http`

A world that runs as its own server ([Worlds over HTTP](http-worlds.md)). Give exactly one of
`url`, `start` or `image`.

| Setting | Default | What it does |
| --- | --- | --- |
| `url` | | the address of a running server |
| `start` | | a command that starts the server |
| `image` | | a container image that runs the server |
| `port` | | with `image`: the port inside the container |
| `config` | | passed to the server unchanged when a session starts |
| `files` | | files, relative to the scenario, recorded by SHA-256 in the log |
| `timeout_s` | `30` | seconds per request |
| `max_response_kb` | `1024` | the largest answer accepted |
| `ready_s` | `30` | how long to wait for a started server |
| `allow_remote` | `false` | allow a `url` that is not on this machine |
| `allow_insecure_http` | `false` | allow plain `http` to another machine |
| `token_env` | | a variable holding a token, sent as `Authorization: Bearer` |

## A misspelled setting

`check` reports a setting it does not know for `workspace`, `browser`, `http` and world files,
and for OpenSpiel's `params`:

```text
error: unknown field "typo_key" (h.yaml:world.config.typo_key) -> known fields: url, start, image, port, config, files, timeout_s, max_response_kb, ready_s, allow_remote, allow_insecure_http, token_env [config.invalid]
```

`tic-tac-toe`, `rps`, `blank`, `chess` and `sandbox` ignore a setting they do not know, so
`rounds` spelled `roundz` plays the default 3 rounds without a word. Check the spelling
against the tables above.

## Your own world's settings

A Python world reads its settings from `self.config`, a plain dict. List them, with their
defaults, in the class's docstring, as the built-in worlds do.

`check` never imports your code, so it cannot check your world's settings. Check them when the
world starts instead, and raise `ValueError` with a message that names the setting. Chess does
this for `at_limit`, which `check` does not see:

```text
$ agentplaykit check c.yaml
ok: c (world chess; agents white, black)
$ agentplaykit play c.yaml
error: could not start world "chess": chess "at_limit" must be "draw" or "material" (c.yaml:world.config) -> fix its config, or run with --debug for details [config.invalid]
```

[Write a world](../tutorials/write-a-world.md) shows the rest of a world's methods.
