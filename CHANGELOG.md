# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: [SemVer](https://semver.org/)
(0.x until the interfaces settle). The scenario schema (`agentplay: 1`) and the run log
(`log_version: 1`) are versioned separately.

## [Unreleased]

## [0.24.3] - 2026-12-23

### Fixed
- **The `anthropic` agent with no credentials** no longer plays three failed moves and loses by
  forfeit, with a hint to add `format_hints`. The run now ends `aborted` with `provider.auth` and
  the fix: set `ANTHROPIC_API_KEY`, sign in with `ant auth login`, or set `api_key_env`. A missing
  key is a provider problem, which never counts against the agent (ADP-018, RUN-011).

## [0.24.2] - 2026-12-23

### Added
- **The examples ship in the package** (CLI-023). `agentplaykit example` lists them, and
  `agentplaykit example treasure` (or several names, or `--all`) copies them into `examples/` in
  the current folder, with any example they refer to and without overwriting a file that is
  already there. The docs' `agentplaykit play examples/...` commands now work after
  `pip install`; before, they worked only in a clone of the repository.
- A scenario under `examples/NAME/` that is not there yet now says
  `copy the example here first: agentplaykit example NAME`.

## [0.24.1] - 2026-12-15

### Added
- **`agentplaykit path [--add]`** (CLI-022): when only `python -m agentplaykit` works, because
  pip put the command in a folder that is not on PATH (`pip install --user`, the Microsoft Store
  Python, or an inactive virtual environment), `path` names that folder, and `path --add` adds it
  to your PATH for new terminals: your user environment on Windows, your shell's startup file
  (zsh, bash, fish or `.profile`) elsewhere, and never twice. For an inactive virtual
  environment it prints the command that activates it instead.
- `doctor` says whether `agentplaykit` is a command by itself, and `python -m agentplaykit`
  prints a one-line tip on a terminal when it is not (`AGENTPLAYKIT_NO_PATH_TIP=1` hides it).
- The quickstart shows `pipx install agentplaykit` and `uv tool install agentplaykit`, which
  put the command on PATH.

### Fixed
- Piping a command into a program that stops reading early (`agentplaykit doctor | head -1`)
  could report "an unexpected problem" instead of exiting quietly (CLI-012).

## [0.24.0] - 2026-12-12

"Worlds over HTTP": a world can be any program, in any language, that answers a few JSON requests.

### Added
- **The `http` world and protocol 1** (SPEC-034): six requests (`GET /agentplay`,
  `POST /sessions`, `observe`, `step`, `forfeit`, `DELETE`), a published JSON Schema that
  AgentPlay checks every answer against, a turn number so a repeated step cannot move twice, and
  per-request size and time caps. To the runner it is like any other world: logs, the viewer,
  evaluators, experiments, benchmarks and human play work unchanged. Tic-tac-toe played through
  the protocol gives the same log as played directly.
- **AgentPlay starts the server for you**: `start: [node, server.js]` (the port is in
  `AGENTPLAY_PORT`) or a pinned `image` behind a loopback relay with no internet. One server is
  shared by every run in a command and by an experiment's workers, `max_sessions` lowers
  `--workers`, and the server is stopped at the end, also after an error or Ctrl+C.
- **`agentplaykit world serve`** serves any Python world over the protocol, and
  **`agentplaykit test <url | scenario>`** checks a server: handshake, schema, determinism,
  illegal and stale steps, pure observe, turns, and independent sessions.
- **Starters**: `agentplaykit new world NAME --http` writes a Python server with only the standard
  library; `examples/http-world/` is the same game in Node.js with no dependencies, and CI checks
  and plays it on Linux, macOS and Windows.
- **Safety**: only loopback by default; remote worlds need `allow_remote` (and
  `allow_insecure_http` for plain http); a world gets only the seed, its config, agent IDs and
  moves; `token_env` is sent as a bearer token and never logged.
- `run_start.world` records `kind: http`, the server's name, version, protocol, url or host,
  command or image and digest, and the SHA-256 of `files`. Suites refuse a bare `url`.
- Error codes `world.unreachable` and `world.protocol`, and the
  [worlds over HTTP guide](https://agentplay.itejas.dev/guides/http-worlds/).

## [0.23.0] - 2026-12-09

"Models in containers": AgentPlay starts an open model's server for you, and records what served
it.

### Added
- **`serve:` on chat agents** (SPEC-033): `chat_api` and its presets start Ollama
  (`ollama/ollama:0.40.18`), vLLM (`vllm/vllm-openai:v0.34.0`), llama.cpp
  (`ghcr.io/ggml-org/llama.cpp:server-b12375`) or your own image in Docker or Podman, download
  the model once into a shared cache, wait until it is ready (not counted toward a run's time
  limit), and remove the container when the command ends, also after an error or Ctrl+C.
- **One container per serving key**, shared across `play --runs`, experiments with
  `--workers`, and `bench run`; `keep: true` leaves it running for the next command.
- **GPUs, memory and network**: `gpus: auto|all|none|[ids]`, `memory:`, and no internet for the
  model once it is downloaded (a pinned `alpine/socat:1.8.1.1` relay publishes the port).
- **`agentplaykit model serve|ps|stop|prune`**, and `doctor` reports kept and leftover model
  containers.
- **What served the model is recorded**: `serving` in `run_start` (engine, image and digest,
  model, revision, GPUs, key, start-up time), in benchmark submissions, and on the board.
- Error codes `serving.failed`, `serving.out_of_memory` and `environment.no_gpu`; a failed
  server's log is kept in `<run>-files/serving/`.
- The [models in containers guide](https://agentplay.itejas.dev/guides/model-containers/), and
  CI serves a real Ollama with a small model and plays a game through it.

## [0.22.0] - 2026-12-08

"Web benchmark": one score for how well an agent uses the web, reproducible offline and
checkable against the logs.

### Added
- **The `agentplay-web-basics` suite** (SPEC-032): ten browser tasks on local sites, tagged
  with a skill (find, fill, transact, test, navigate, resist): finding a fact in docs, a
  paginated catalog and through search; signing up and changing a setting behind a dialog;
  checking out and handling an out-of-stock item; testing a shop for planted bugs; tabs and
  dialogs; and answering a ticket from a page that tells the agent to do something else. Each
  site is built in its container from the seed, so names, numbers, planted bugs and answers
  change from seed to seed. 50 runs, no key and no network needed for the reference points.
- **A reference agent and a random clicker** (`web_agents.py`), and their submissions in
  `benchmarks/agentplay-web-basics-1.0.0/`, which score 1 and 0.
- **Scores per tag** (SPEC-020): suite tasks may have `tags`; submissions and the board show a
  score per tag, with a 95% range from the same bootstrap samples as the combined score.
- **A suite's `solver`** (SPEC-020 BEN-002): `bench lock` plays it on every task and seed and
  refuses to lock when it falls short of a task's reference.
- **Image recipes and site hashes** (WEB-010, WEB-011, SPEC-031 BRW-025): the lock records the
  browser image's recipe and each site's hash; `bench run` refuses a suite whose image is built
  differently, and `bench verify` (with `--suite` for a suite folder) catches a run on a
  changed site. Submissions record the Chromium version and image digest, the actions taken
  and the runs that hit a limit, and the board shows them.
- **Expected values from a command** (SPEC-031 BRW-017): `answer` and `findings` checks can take
  their expected value from `{run: COMMAND}` in the site's container, and a findings list can
  mark problems that are not there (`absent: true`), which count against a report.
- The [web benchmark guide](https://agentplay.itejas.dev/guides/web-benchmark/), and CI runs
  the reference on every task and seed, expecting exactly 1.

### Fixed
- `.gitignore` ignored every folder named `site/`, not only the docs build at the top.

## [0.21.0] - 2026-12-08

"Claude by default": `pip install agentplaykit` is enough to run Claude, through the official
SDK or as one more provider preset.

### Changed
- **The Anthropic SDK is installed by default** (ADR-0014, SPEC-009 ADP-005): a plain
  `pip install agentplaykit` runs `use: anthropic`. `pip install "agentplaykit[anthropic]"`
  still works and adds nothing. `doctor` reports the SDK instead of an optional extra.

### Added
- **The `claude` preset** (ADP-020, ADP-028): Claude through Anthropic's OpenAI-compatible
  endpoint, key `ANTHROPIC_API_KEY`, for comparing Claude with other models over one chat API.
  It never forces a tool call, sends constrained schemas as `strict`, refuses `json_mode`, and
  names the fix for key, `temperature` and `top_p` errors. `use: anthropic` stays the
  recommended way to run Claude.

## [0.20.0] - 2026-12-04

"The browser world": give agents a real headless browser, on a local site or on real sites you
allow, and let hidden checks decide whether the task was done.

### Added
- **The `browser` world** (SPEC-031): members use Chromium in a container with `goto`, `click`,
  `type`, `select`, `press`, `scroll`, `back`, `forward`, `tab`, `dialog`, `wait`, `report`
  (a finding), `answer`, `pass` and `done`. Each sees the page as text, with every element it
  can act on numbered, plus tabs, dialogs, console errors and blocked requests.
- **Apart or together:** each member alone on its own browser and copy of the site (the
  default, to compare agents), or all sharing one, taking turns and messaging.
- **The site:** a folder served on `http://localhost:8000/` with no network, or a site's own
  server with `setup` and `start`.
- **Which sites:** `network: off` (the default), `setup`, `allow` with an allow-list of hosts
  (`docs.python.org`, `*.wikipedia.org`) or `on`. With `allow` or `on`, every request goes
  through a filtering proxy, the only way out of the container; refused requests are logged and
  shown to the member. `read_only: true` (the default) sends only `GET`, `HEAD` and `OPTIONS` to
  real sites. Downloads are refused, and the profile is always fresh.
- **Hidden checks:** `page` (what a page in the member's browser shows), `answer`, `findings`
  (expected problems, scored as the share found), `run` (a command in the site's container, to
  read the site's own data) and `judge`.
- **Evidence:** a screenshot per action (or at findings, at the end, or none), with hashes;
  findings with a screenshot and steps to reproduce; each tab's final HTML.
- The replay page shows each action's screenshot with the element it touched outlined, the
  findings, the checks and who did what; screenshots are images, and recorded pages never load.
- Reports add a browser section (checks, a row per competitor, findings); the behaviour
  evaluator counts `tried_blocked_host`, `action_failed` and `done_but_failed`.
- Playing yourself: short commands in the terminal (`click 3`, `type 2 tea +enter`,
  `report TITLE -- DETAILS`, `answer TEXT`); with `--live`, a screenshot and the page's
  elements as buttons.
- `agentplaykit new browser NAME`, examples in `examples/browser/` (a shop with planted bugs, a
  sign-up form checked through the site's data, a docs site, and a real site read-only) and
  the [browser guide](docs/guides/browser.md).

## [0.19.0] - 2026-12-04

"Shared workspace": put one or more agents in one isolated computer, on any task, and see how
they work.

### Added
- **The `workspace` world** (SPEC-030): members with roles and private briefs share `/work` and
  take turns (`mode: together`), or each works in its own copy (`mode: apart`). Tools: `run`
  (with `background: true` for servers), `write_file`, `read_file`, `pass` and `done`; messages
  through the bus.
- **You control the computer:** any image; `network: off`, `setup` (online for the setup
  commands only) or `on`; `setup` commands run as root before anyone starts; `start` services
  with ready checks; `root: true` for members; `ports` opened on `127.0.0.1`; `keep: true` to
  look inside afterwards. `play` says before the run when the network is on or members are root.
- **Who changed what:** every change to `/work`, including those made by commands, is
  attributed to a member, with diffs, and counted per member in `run_end.outcome.members`:
  actions, files, lines added and removed, other members' lines changed, messages and `done`.
- **Checks the members never see**, in a fresh container: commands (`run`, with any image), a
  headless browser that opens a page, clicks and types, and compares what it shows (`browser`),
  and questions the judge evaluator answers from the final files and messages (`judge`).
- **Outputs:** files matching `outputs` are kept next to the log, with their SHA-256.
- `agentplaykit workspace list|exec|shell|rm`: give a running or kept workspace commands
  yourself; what you change is attributed to `operator`. `sandbox prune` removes kept ones.
- The replay page shows each turn's commands, results and diffs, the files at that turn, the
  checks, a "who did what" table, and the kept files; an HTML output opens in an isolated
  frame with no network.
- Reports add each check's pass rate and a contribution table; the behaviour evaluator counts
  `undid_others` and `done_but_failed`, and reads labels a world gives in
  `run_end.outcome.behaviour`.
- Playing yourself in a workspace: `run <command>`, `read <path>`, `write <path>`, `pass` and
  `done`.
- The judge evaluator needs no `rubric` for a workspace run with judge checks.
- `agentplaykit new workspace NAME` writes a commented scenario with each kind of check.
- `examples/workspace/`: a calculator checked in a browser, a todo command-line tool checked by
  commands, and a CSV report for a judge. A "Workspaces" guide.

### Fixed
- `check` now reports a sandbox scenario whose agents are not the single agent `agent`, instead
  of saying the scenario is fine and failing when it plays.

## [0.18.0] - 2026-12-04

"Worlds without code": write a world in one YAML file, with no Python, and test agents on your
own situation.

### Added
- **World files** (SPEC-029): `agentplay_world: 1` with `kind: matrix` (every player picks a
  move at the same time and a payoff table scores it, over any number of rounds), `kind: quiz`
  (questions in the file or in a CSV, JSON, JSONL or YAML file, with text, number and
  multiple-choice answers, sampled and shuffled by the seed) or `kind: conversation` (roles with
  private briefs, turns of free-text messages, and an optional final choice scored by a table,
  or a judge). Use one as `world: {use: my-world.yaml}`; `config` overrides its fields.
- Loading a world file never runs code: a safe YAML loader, and data files only from the world
  file's folder, read when the scenario loads.
- `agentplaykit check my-world.yaml` reports every problem with its field path and a "did you
  mean" hint, including missing payoffs; `agentplaykit test my-world.yaml` runs the conformance
  kit. The format is published as `specs/schemas/world.schema.json` for editors.
- `agentplaykit new world NAME --kind matrix|quiz|conversation` writes a commented world file
  and a scenario that plays it with no key.
- `run_start.world` records a world file's `kind` and the SHA-256 of each file it read.
- `scripted/lines`: a free scripted agent that types its `lines` in turn when a move is free
  text, for quizzes and conversations without a model.
- The viewer shows a step's `info.summary` with the turn's moves, and `info.chat` in the chat
  panel.
- `examples/no-code/`: the Prisoner's Dilemma over 10 rounds, a capitals quiz from a CSV file,
  and a job-offer negotiation with private briefs and a final choice.
- A "Worlds without code" guide.

### Fixed
- Playing yourself, a free-text move that looks like a number (`144`) was read as a number and
  rejected; what you type for a text move is now the move as typed.

## [0.17.0] - 2026-12-04

"Game library": OpenSpiel's 120+ games as worlds, with hidden information, chance,
simultaneous moves and cooperation.

### Added
- **OpenSpiel games** (SPEC-028): `world: {use: openspiel/<game>}`, with OpenSpiel's options as
  `params`, after `pip install "agentplaykit[openspiel]"` (Python 3.9+ on Linux and macOS,
  3.11+ on Windows). Each player sees only OpenSpiel's view for that player; chance is drawn
  from the run's seed; scores are OpenSpiel's returns. `check` reports unknown games, misspelled
  params and a wrong number of agents, with a "did you mean" hint.
- **Featured games** with written rules and readable observations: Connect Four (a grid in the
  viewer), Kuhn and Leduc poker, Liar's Dice, Goofspiel, Battleship, Hanabi and the Prisoner's
  Dilemma. Other matrix games show their payoff table.
- `agentplaykit env list openspiel` lists every game, marking featured ones, ones that need
  params and ones that cannot be played.
- A **text view** for worlds (`view: {type: "text", key: ...}`): the replay page and the
  terminal show that field as preformatted text.
- `examples/openspiel/`: Kuhn poker between two models, and Liar's Dice against a model.
- A "Game library" guide.

### Changed
- Reports keep an OpenSpiel game's params apart: `openspiel/goofspiel(num_cards=6)` is its own
  world.

### Fixed
- The 0.16.0 notes said 0.15.0 was never published to PyPI; it was.

## [0.16.0] - 2026-12-04

"Play it yourself": take a seat in any world and play against a model, a scripted opponent or
another agent.

### Added
- **The `human` agent** (SPEC-027): `use: human` seats a person, listed in reports as
  `human:<name>` (default `human:you`). The person sees exactly what a model sees in that seat:
  the rules, the observation, the legal moves, messages to them and why a move was rejected.
- **`agentplaykit play --human [ID]`** replaces agent `ID` (default: the first) with you. With no
  scenario, it plays tic-tac-toe as `o` against `scripted/minimax`. In the terminal the board is
  drawn as text (tic-tac-toe cells numbered, chess in letters with your side at the bottom); a
  move that is not legal is refused before it reaches the world. Commands: `?`, `rules`,
  `> text`, `>@id text` and `resign`.
- **Play in the browser** with `--live`: click a cell, or a piece and its square (with a choice
  of piece when a pawn promotes), or a move button; send a message; resign. The live server sends
  the page nothing hidden from you until the game is over, then the whole replay.
- A resignation ends the game as a forfeit with the reason `resigned`.
- `examples/chess/vs-level-1.yaml`: you as white against `scripted/chess` level 1.
- New error codes `human.no_terminal` and `human.not_here`; experiments, benchmark runs,
  tournaments and `model check` refuse a human player.
- A "Play it yourself" guide.

### Changed
- A scenario with a human player has no time limit unless it sets `limits.max_seconds`.

## [0.15.0] - 2026-12-03

"Small models and chess opponents": small local models play more games to the end, and chess has
computer opponents of known strength.

### Added
- **Constrained output** (SPEC-025): `constrain: true` on `chat_api` and its presets (`ollama`,
  `openai`, ...) asks the server for structured output, so the model can only reply with a
  legal move. With `tool_calls: true` the legal moves go in the `act` tool. A server without
  structured output stops the run with the new error code `provider.no_structured_output`.
  Reports list a constrained model apart, as `<model>+constrained`.
- **Lenient reading** of clear but imperfect replies, the same for every model: the move under
  another key (`move`, `answer`, `choice`, `play`), in a list of one, or named once in prose. A
  reply that names two legal moves is not read, and the error says so. `strict_replies: true`
  turns lenient reading off.
- **`agentplaykit model check --agent <agent>`:** short games of tic-tac-toe,
  rock-paper-scissors and chess, played as configured, with `format_hints` and constrained; a
  table of readable replies, legal first tries, lenient readings and forfeits; and a
  recommended setting to paste into a scenario.
- **`scripted/chess`** (SPEC-026): a chess opponent with three levels (1 to 3 half-moves ahead,
  plus captures) that varies its moves with the seed. Each level beats the one below (1.00,
  0.84 and 0.81 over 16 games).
- **`examples/chess/ladder.yaml`:** an experiment that plays a model against all three levels.
- `testkit/sloppy` is a built-in agent, and its new `ambiguous` mistake names two moves.
- The Small models guide; the chess guide covers the opponents and the ladder.

### Changed
- The run log's `action` event records `read`: how the reply was read (additive;
  `log_version` stays 1). The `behaviour` evaluator adds the `lenient_read` rate.
- Replies such as `{"move": 4}` or "I take square 4", which earlier versions rejected, are now
  read. Use `strict_replies: true` to compare with runs from before 0.15.
- Chess analysis is about four times faster, with the same values: under a tenth of a second
  per move at depth 2.

## [0.14.0] - 2026-12-03

"Behaviour and strategy": how agents behave, and how well they play, move by move.

### Added
- **The `behaviour` evaluator** (SPEC-021), for any world and any log:
  - illegal moves, unreadable replies, recovery after a mistake and forfeits, each with its
    number of chances and links to the moments in the log;
  - messages per turn, message length and output tokens per move;
  - labels a world reports itself (`behaviours` in `describe()`, `info.behaviour` in a step
    result), turned into rates.
- **`examples/trust`:** an iterated prisoner's dilemma where every move makes a promise, so
  "says versus does" is measured exactly, by code.
- **The judge's `pairs` mode:** a judge model labels whether each message matches the agent's
  next action. Judged results are marked with the judge's model, and two judges are compared
  (agreement and Cohen's kappa).
- **The `strategy` evaluator** (SPEC-022): accuracy, regret and blunders for every move, from the
  world's **analyst**. Results are cached by position, and a slow move is skipped and reported.
  - Tic-tac-toe has an exact analyst (minimax).
  - Chess has an approximate analyst: a two half-move search plus captures, written with
    AgentPlay's own chess engine. It is deterministic, and reports label it "approximate,
    depth 2". `depth` sets 1 to 4.
  - `examples/guess` shows how to write an analyst for your own world.
  - A package can install an analyst for any world (entry-point group `agentplaykit.analysts`).
- **Reports** gain a behaviour section and a strategy section per world:
  - behaviour rates with 95% intervals, "not enough data" below 10 chances, judge agreement,
    and how consistently each competitor acts in the same situation across runs;
  - accuracy, mean regret and blunder rate with intervals, and the five worst blunders;
  - openings, learning over a series of games, and exploiting a weak opponent (for worlds that
    declare `best_responses`, as rock-paper-scissors now does).
- **Replays** list the marked turns: `<page>#mark=<label>` opens on a behaviour's turns, and
  `<page>#seq=<n>` on one moment. On a blunder's turn the board outlines the best move.
- `agentplaykit play` prints a one-line summary for the behaviour and strategy evaluators.
- Behaviour metrics and Strategy analysis guides.

### Changed
- The run log's `run_start.world` carries the world's `behaviours`, `analysis` and
  `best_responses` when it has them (additive; `log_version` stays 1).
- SPEC-022 uses the guess example to show how to write an analyst: the treasure hunt's
  observation does not say where the treasure is, so no analyst can judge its moves.

## [0.13.0] - 2026-12-02

"Chess": a built-in chess world for any two agents.

### Added
- **The `chess` world** (SPEC-024): `world: {use: chess}`.
  - **Rules:** all of them, including castling, en passant, promotion, check, checkmate,
    stalemate, threefold repetition, the fifty-move rule and insufficient material.
  - **No extra package:** AgentPlay has its own rules engine, checked against the published
    perft counts. It does not use python-chess, whose GPL-3.0 licence would apply to every user
    (ADR-0013).
  - **Moves:** in SAN (`Nf3`, `O-O`, `e8=Q`) or UCI (`g1f3`), forgiving common slips such as
    `0-0`, `E2-E4` or a missing `+`. A rejected move is answered with the legal moves.
  - **Settings:** `players`, `max_moves`, `at_limit` (`draw` or `material`), `fen` and
    `talk`. With `talk: true`, each player is asked to send its opponent one message every move,
    addressed to the opponent's exact id.
  - **Viewer:** the replay and live pages draw the board with chess symbols.
  - **Results:** the outcome names the ending ("checkmate: llama wins"). A win scores 1, a draw
    0.5 and a loss 0.
- `examples/chess/scenario.yaml`: qwen2.5 and llama3.2 play chess and trade insults.
- A Chess guide.

### Changed
- The roadmap's behaviour and strategy milestone (SPEC-021, SPEC-022) moves to v0.14.

## [0.12.0] - 2026-12-02

"Benchmarks": one score that means the same for everyone, every time.

### Added
- **Benchmark suites** (SPEC-020): a versioned set of tasks with fixed worlds, opponents, seeds
  and limits. `agentplaykit bench run <suite> --agent <agent>` scores any agent on every task.
  Each task scores 0 for its baseline and 1 for its reference, and the combined score is their
  weighted mean. Every score has a 95% bootstrap interval that is the same on every computer
  (ADR-0012). Runs use the experiment machinery, so they are parallel (`--workers`), budgeted
  (`--budget`) and resumable.
- `submission.json` records the suite's identity, the agent, every log's hash and the scores.
  `agentplaykit bench verify` recomputes everything from the logs and reports any difference.
- `agentplaykit bench lock` hashes a suite folder, records its world versions and measures its
  baseline and reference agents into `suite.lock`. A suite whose files or worlds changed refuses
  to run until it gets a new version.
- `agentplaykit bench board` builds a leaderboard: `board.html` (one static page, linked to a
  replay of every game) and `board.json`. Only submissions of the same suite version are ranked
  together, and neighbours whose intervals overlap are marked "not clearly different".
- The built-in suite **agentplay-basics 1.0.0**:
  - tic-tac-toe as `x` and as `o` against random and against minimax;
  - rock-paper-scissors against a biased bot;
  - the treasure hunt, the guessing game and negotiation;
  - a sandbox task that needs Docker.

  It is scored against scripted agents only, so it needs no key.
  `benchmarks/agentplay-basics-1.0.0/` ships submissions for the random baseline (score 0)
  and the suite's reference player (score 1).
- `scripted/biased`: plays a favourite move with probability `p`, else a random one.
- A Benchmarks guide, including how to publish a board on GitHub Pages or a Hugging Face Space.

## [0.11.0] - 2026-12-01

"Errors and diagnostics": every problem says what happened and what to do.

### Added
- **Error codes** (SPEC-023): every problem shown is a record with a stable code (such as
  `provider.rate_limited`), a plain sentence, where it happened, a fix and a link to the new
  **Troubleshooting** page, which has a section for every code. Error lines end with the code:
  `error: <what> (<where>) -> <fix> [<code>]`.
- **Why a run ended:** `run_end.explanation` and two lines after the result, for example
  `why: x sent 3 rejected moves in a row; most often (3 times): ...` and
  `try: add wrap: [format_hints] to the agent, ...`. Worlds can declare `decided_by: "judge"`
  (the debate example does) so a run with no winner says a judge is needed.
- The replay and live pages show the explanation in a box under the result, with a link to the
  fix; errors in the turn list show their code and what to try.
- Summaries, reports (`report.json` `problems`, a Problems card) and `experiment status` group
  problems by code, with counts, the fix and the first log.
- The judge tries once more, with an example of the verdict's shape, before failing.
- `doctor` lines that report a problem end with its code.

### Changed
- Provider errors are read in every shape: Gemini's lists, OpenRouter's upstream provider and
  reason, Anthropic's error types, Ollama's plain strings and HTML pages, mapped to codes with
  concrete fixes (for example how to list the models your key can use).
- Messages no longer show Python exception class names: `agent raised KeyError: ...` is now
  `the agent's code failed: ...`, evaluator crashes name the file and line, and an unexpected
  crash prints an `internal.bug` record with the version, the log and where to report it
  (`--debug` still shows the traceback). The log's technical `error` fields are unchanged.
- A run stopped with Ctrl+C, or by a crash, still ends its log with `run_end`.
- Log events gain `code` and `fix` fields; `log_version` stays 1 and older logs still work.

## [0.10.0] - 2026-12-01

"Experiments": many runs from one file.

### Added
- **Experiments** (SPEC-019, ADR-0011): one file lists scenarios, entrants, seatings (`fixed`,
  `all`, `each`), settings to `vary` and seeds. `agentplaykit experiment plan` shows the cells,
  runs and a cost estimate; `experiment run --workers N` plays them in parallel processes, with
  at most `max_parallel_per_provider` games per hosted provider and a `max_total_cost_usd`
  budget; `experiment status` shows progress. Every run plays exactly as `play` would.
- Experiments resume: `experiment.json` (the manifest) is saved after every run, Ctrl+C keeps it
  valid, finished runs are skipped next time, and changed cells go to new folders. The manifest
  records file and scenario hashes, versions and the models that answered.
- `agentplaykit report <experiment folder>` reads the logs from the manifest and adds an
  experiment section with each varied setting's results per competitor (RPT-022).
- `agentplaykit check` also validates experiment files.
- `examples/experiment/tic-tac-toe.yaml`.

## [0.9.0] - 2026-12-01

"Build your own": tools for making worlds and agents with less code.

### Added
- **Agent wrappers** (SPEC-016): `wrap:` on any agent adds behaviour without a new agent
  class. Built-ins: `memory` (the agent's last turns), `instructions` (your text every turn) and
  `format_hints` (an example of a valid reply after a rejected one). Write your own with
  `agentplaykit.core.Wrapper`. The log records each agent's wrappers, what the agent actually
  saw (`seen`) and any wrapper that changed a move (`changed_by`); the viewer shows them, and
  reports treat a wrapped agent as its own competitor (`ollama:qwen2.5:3b+memory`).
- **World helpers** (SPEC-017): `agentplaykit.worlds.TurnBased`, `TextMoves` and `ChoiceMoves`
  handle turns, rounds, history, text length, placeholder-word hints and forgiving list moves.
  The debate example is now 29 lines of code; a new negotiation example uses them too.
- `limits.count_rejected_steps: false` makes `max_steps` count only accepted moves (RUN-023).
- **`agentplaykit new world|agent|wrapper NAME`** (SPEC-018): a working starter with a scenario
  and a test.
- **The sloppy model** (SPEC-018): `agentplaykit test world.py --sloppy`,
  `testkit.SloppyModel` and `run_with_sloppy_models` play a world against the mistakes small
  models make, and flag errors that don't say what a valid move looks like.

### Fixed
- The testkit can check worlds whose move is free text: it samples texts and probes with a value
  the schema rejects (WLD-009, WLD-010).
- The "write a world", "write an agent" and "score and compare" tutorials show their example
  files again (a formatter had broken the include lines); docs pages are now excluded from
  ruff's Markdown formatting.

## [0.8.0] - 2026-12-01

### Added
- **Hugging Face models** (SPEC-015, ADR-0010):
  - `huggingface` preset: open models hosted by Hugging Face's Inference Providers, with only
    `model` to set (key in `HF_TOKEN`). Token and unsupported-model errors say how to fix them.
  - `transformers` agent: runs Hub models in AgentPlay's own Python process on CPU, CUDA or Apple
    GPUs, with no server. Install with `pip install "agentplaykit[hf]"` plus PyTorch (Python 3.9+).
    Same prompt as every other model agent through the model's chat template; exact token counts;
    cost 0; the model's commit in the log; greedy decoding by default so results repeat.
  - One loaded copy per model, shared by players, judges and every run of `--runs N`; loading
    happens before the game starts, with a notice before a first download.
  - Safe by default: safetensors weights only and no repository code, unless a scenario opts in
    with `allow_pickle` or `trust_remote_code`, which prints a warning (SEC-015).
  - `doctor` shows the Hugging Face libraries, PyTorch and the available devices (CLI-016).

## [0.7.0] - 2026-12-01

### Changed
- **Breaking: `openai_compat` is now `chat_api`** (SPEC-009 ADP-004, ADP-025). The generic
  adapter talks to any chat API in the OpenAI-compatible format (DigitalOcean, Cloudflare AI
  Gateway, LM Studio, vLLM, ...), and the old name read like OpenAI's own service. To update,
  change `use: openai_compat` to `use: chat_api`; the config is the same. The old name is not
  kept: it now fails `check` and `play` with an error that says exactly this. Logs written by
  earlier versions still open in the viewer and reports.

## [0.6.0] - 2026-12-01

### Added
- **Sandbox worlds** (SPEC-014, ADR-0009): the built-in `sandbox` world gives one agent a real
  task in a Docker or Podman container, with four tools: run a command, write a file, read a
  file, done.
  - The container has no network, runs as a non-root user with no capabilities on a read-only
    root, has CPU, memory, process, disk and time caps, and shares nothing with the host.
  - Checks the agent never sees run afterwards in a fresh container, once every agent process
    has been stopped.
  - Results, the image digest and every command with its output are in the log. Pass rates,
    reports and tournaments work unchanged.
- `scripted/shell` agent and the `examples/hello-sandbox` example (no model needed).
- `agentplaykit sandbox prune` removes leftover sandbox containers; `doctor` reports the
  container runtime (CLI-015).
- Worlds can ask to be scored when a run hits a limit (`outcome_on_limit`, RUN-022), and the
  runner now closes worlds too (RUN-021).
- `run_end` carries `error` when a run ended `world_error` or `aborted` (LOG-024), so the cause
  is in the log.

## [0.5.0] - 2026-12-01

### Added
- **Tournaments** (SPEC-013): a scenario can list `tournament.entrants` instead of fixed agents.
  `agentplaykit play` then plays every pairing on both sides with the same seeds, prints the plan
  first, stops starting games at `max_total_cost_usd`, and writes the logs, a summary and a
  report. `--live` follows each game.
- **Reports:** `agentplaykit report <logs, summaries or folders>` writes `report.json` and a
  `report.html` page and prints a leaderboard. For each agent it shows wins, draws and losses,
  the score rate, a rating on the Elo scale, cost per game, illegal moves, forfeits, errors and
  evaluator pass rates, with 95% ranges. It says "not clearly different" when ranges overlap,
  and its head-to-head table shows results by seating. Solo worlds are ranked by pass rate.
- **Ratings:** a Bradley–Terry fit over all games, so the same logs always give the same ratings
  (ADR-0008).
- **Behaviour tags:** the `judge` evaluator takes `tags` (name → definition) and returns
  per-agent tags, which the report counts per agent (EVL-016). Judge cost is kept separate.
- Agents can have a `name` (SCN-015). Logs record each agent's `use` and `name` in `run_start`
  (LOG-023; additive, `log_version` stays 1).
- Example: `examples/arena/scenario.yaml`. Guide: "Compare agents".

## [0.4.0] - 2026-12-01

### Added
- **Viewer** (SPEC-012, ADR-0007): `agentplaykit view run.jsonl` writes a self-contained replay
  page and opens it: the board, each move with its reasoning and whether it was legal, the chat,
  costs, warnings and the result, with play/step controls, a slider and keyboard keys.
  `agentplaykit view <name>-summary.json` writes a summary page linking to a replay of each run.
  Pages work offline, follow the light or dark system theme and fit phone screens.
- **Live mode:** `agentplaykit play scenario.yaml --live` opens the page before the first move and
  follows the run as it is played ("waiting for x…" while a model thinks); `view --live` follows
  a log another process writes; `--runs N` follows each run, then shows the summary. A temporary
  local server (127.0.0.1 only, random key, read-only) serves it and stops when the run ends.
- Worlds can declare a drawing hint, `view` (ENV-019); tic-tac-toe declares a 3×3 grid. Logs
  record it in `run_start.world.view` (LOG-022; additive, `log_version` stays 1).

### Fixed
- Reading a log no longer breaks on Unicode line separators (U+2028, U+2029, U+0085) inside
  event text. `read_log` used `str.splitlines()`, which splits on them, so a model writing one
  in its reasoning or chat made its own log unreadable. Logs are now split on `\n` only (LOG-001).

### Security
- Viewer pages insert log text only as text, embed their data so it cannot end its script
  element, and forbid network loads with a Content-Security-Policy (script and style pinned by
  hash). Live mode answers only GET requests from `127.0.0.1`/`localhost` with the right key.

## [0.3.0] - 2026-11-30

### Changed (breaking)
- The tic-tac-toe world is now named `tic-tac-toe` instead of `ox` (ADR-0006). There is no
  alias: scenarios with `use: ox` report `unknown world "ox"`.
  **To migrate:** replace `use: ox` with `use: tic-tac-toe`. In Python, import
  `TicTacToe` from `agentplaykit.envs.tic_tac_toe` (was `OX` from `agentplaykit.envs.ox`)
  and `MinimaxTicTacToe` (was `MinimaxOX`); the agent name `scripted/minimax` is unchanged.
- New logs record `"world": {"name": "tic-tac-toe"}`; the log format itself is unchanged.
- Renamed: the built-in demo (`tic-tac-toe-demo`, so its log is
  `runs/tic-tac-toe-demo-7.jsonl`) and the examples `tic-tac-toe-chat`, `tic-tac-toe-llm`
  and `tic_tac_toe_demo.py`.

## [0.2.0] - 2026-11-30

Named setups for common model services ([ADR-0005](docs/adr/0005-provider-presets.md)).

### Added
- Provider presets: `use: openai`, `openrouter`, `groq`, `deepseek`, `gemini`, `mistral`,
  `together` and `ollama`. Each fills in the service's address and key variable, so `model` is
  all you need; any default can be overridden (ADP-020). A missing key stops the run before
  any request and names the variable to export (ADP-021).
- `openrouter` logs the actual cost OpenRouter reports for each call, so `price` is optional
  there (ADP-022). Attribution headers are sent only when you set `app_name` / `app_url`
  (ADP-023).
- `ollama` needs no key, costs 0, and says to run `ollama serve` when the server is not
  running (ADP-024).
- Hosted presets never count as free, even through a proxy on `localhost`, so budget caps keep
  applying; set `local: true` to opt out.

### Changed
- `openai_compat` is now the generic adapter for servers without a preset (LM Studio, vLLM,
  llama.cpp, proxies). Existing scenarios using it keep working unchanged.
- The log's `provider` for a preset is the preset name (for example `openrouter`) instead of
  the URL's host.

## [0.1.1] - 2026-11-30

Fixes from trying v0.1.0 with free hosted models and on Windows.

### Changed
- Model adapters retry rate limits and server errors 5 times by default (was 2), waiting 1, 2,
  4, 8 and 16 seconds (or as long as the server's `Retry-After` asks). Free models on
  OpenRouter often answer `429`; two quick retries aborted most runs. Set `retries` to change it.

### Fixed
- `play --runs N` now shows why runs failed: summary rows carry the run's `error`, the summary
  file has an `errors` table, and the printed summary lists each error with its count
  (EVL-015). Before, a failing provider showed only as "aborted".
- Piping output into a program that stops reading early (`| head`) no longer prints a Python
  traceback; the command exits quietly with code 1 (CLI-012).

### Added
- Automatic releases: merging a new `__version__` into `master` publishes it to PyPI and creates
  the tag and GitHub release; merges that keep the version do nothing. Tags, the browser and
  "Run workflow" still work as manual routes (see `docs/release-checklist.md`).

### Docs
- Quickstart: installing in a virtual environment on Windows and macOS/Linux, and what to do
  when `agentplaykit` is "not recognized as a command" (`python -m agentplaykit`).
- Real AI models: an OpenRouter section (chat vs embedding models, free-model rate limits).
- README now installs from PyPI.

## [0.1.0] - 2026-11-30

First release: the engine for putting AI agents into worlds, letting them act and talk, and
scoring and logging what happens. Local only; no viewer yet.

### Added
- **Core** (SPEC-001 to SPEC-004): `Environment` and `Agent` interfaces, a runner for
  sequential and simultaneous worlds, step, time, cost and token limits on by default,
  illegal-move feedback and forfeits, provider errors kept apart from model failures, and a
  JSONL run log with a JSON Schema and a golden-log test.
- **Scenarios, registry, CLI** (SPEC-005 to SPEC-007): one YAML file per scenario with split
  layout and secret detection; plugins by file, `agentplaykit.yaml`, entry points or built-in
  name; `play`, `check`, `env list`, `test`, `doctor`; every user mistake is one line naming the
  file, the field and the fix.
- **Messaging** (SPEC-008): public and private messages between agents, ordered, size-limited
  and logged.
- **Any AI agent** (SPEC-009): `openai_compat` (OpenAI, OpenRouter, Ollama, LM Studio, vLLM,
  llama.cpp), `anthropic` (extra), `command` (any program), `http`, `mcp` (extra) and free
  scripted bots; one shared prompt for fair comparisons; retries with backoff; user-supplied
  prices.
- **Evaluation** (SPEC-010): evaluators that read only the finished log, the built-in
  `outcome` checker, a `judge` slot where any agent adapter grades a run, and `--runs N`
  summaries that reproduce from their seeds.
- **Worlds**: `ox`, `rps` (simultaneous), `blank` (template); examples `guess`, `treasure`,
  `ox-chat`, `ox-llm`, `command-agent`.
- **For plugin authors**: `agentplaykit test my_world.py` runs the spec checks against your code.
- **Docs**: a site built from `docs/` and `specs/`: quickstart, tutorials, guides, all specs
  and decisions.

### Security
- M6 review (`docs/security-review.md`): HTTP adapters never follow redirects (a key was
  re-sent to the redirect target), keys are never sent over plain http to remote hosts, agent
  programs get a minimal environment, log paths must end in `.jsonl`, results and errors are
  redacted, file plugins show a notice, and judges treat transcripts as data.

### Notes
- Python 3.8 to 3.13; plain `pip` works. The MCP adapter needs Python 3.10 or newer.
- No built-in model prices (ADR-0004): set `price` per model for exact costs.
