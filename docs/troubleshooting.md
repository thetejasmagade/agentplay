# Troubleshooting

Every problem AgentPlay shows has a **code**, such as `provider.rate_limited`, printed in square
brackets at the end of the message. Find the code below for what it means and what to do. The
terminal, the replay page, reports and experiment status all use the same codes. Here an
`anthropic` agent found no API key and no sign-in:

```text
aborted: no result in 0 steps, cost $0.0000 -> runs/vs-claude-0.jsonl
  why: x's model service failed: the Anthropic SDK found no credentials: no ANTHROPIC_API_KEY and no sign-in [provider.auth]
  try: set ANTHROPIC_API_KEY, sign in with `ant auth login`, or set api_key_env to the variable that holds your key
error: x's model service failed: the Anthropic SDK found no credentials: no ANTHROPIC_API_KEY and no sign-in (runs/vs-claude-0.jsonl) -> set ANTHROPIC_API_KEY, sign in with `ant auth login`, or set api_key_env to the variable that holds your key [provider.auth]
```

The replay page shows the same explanation in a yellow box under the result, with a link to the
section below.

Add `--debug` before a command to see the full technical details of an error.

## Before a run

### config.invalid {#config.invalid}

**A scenario, experiment or setting is not valid.** `agentplaykit check scenario.yaml` lists every problem with the file and field. Spelling mistakes get a "did you mean" hint.

Default fix: fix the field named.

### config.missing_key {#config.missing_key}

**An API key variable is not set.** Keys come only from environment variables. In PowerShell: `$env:OPENROUTER_API_KEY = "..."`; in bash: `export OPENROUTER_API_KEY=...`. Set it in the same terminal you run AgentPlay from. To send no key (local servers), set `api_key_env: null`.

Default fix: set the environment variable that holds the key, in the same terminal.

### config.missing_extra {#config.missing_extra}

**An optional extra is not installed.** Some agents need extra packages: `pip install "agentplaykit[mcp]"`, `"agentplaykit[hf]"` or `"agentplaykit[openspiel]"` (for OpenSpiel games) (plus PyTorch for the transformers agent). The Anthropic SDK is installed with AgentPlay; if it is missing (for example after `pip install --no-deps`), run `pip install anthropic`. `agentplaykit doctor` shows what is installed.

Default fix: install the extra the message names, such as pip install "agentplaykit[hf]".

## This computer

### environment.python {#environment.python}

**This Python is too old.** AgentPlay needs Python 3.8 or newer; the `transformers` agent needs 3.9 or newer.

Default fix: install Python 3.8 or newer.

### environment.runtime_missing {#environment.runtime_missing}

**No container runtime is available.** Sandbox worlds need Docker or Podman, running. On Windows and macOS, start Docker Desktop. `agentplaykit doctor` says whether it is ready.

Default fix: install Docker or Podman and start it; only sandbox worlds need it.

### environment.not_writable {#environment.not_writable}

**AgentPlay cannot write its files here.** Logs go to `runs/` by default. Run from a folder you can write to, or pass `--out`.

Default fix: run from a folder you can write to, or choose another one with --out.

### environment.no_gpu {#environment.no_gpu}

**The container runtime cannot use a GPU.** A served model asked for GPUs (`serve.gpus: all` or a list, or vLLM, which needs one), but Docker or Podman cannot pass NVIDIA GPUs into containers here. Install the NVIDIA Container Toolkit and restart the runtime, or serve on the CPU with `gpus: none` and engine `ollama` or `llamacpp`. On macOS, containers cannot use the Mac's GPU at all: install Ollama natively and use `base_url`. See [Models in containers](guides/model-containers.md).

Default fix: install the NVIDIA Container Toolkit and restart the runtime, or set serve.gpus: none.

## Model containers

### serving.failed {#serving.failed}

**A model container did not start or stopped.** AgentPlay started the model server for an agent's `serve:`, and it failed: the image could not be pulled, the model name is wrong, the download did not finish within `serve.ready_s`, or the server stopped. The server's own log is kept next to the run log, in `<run>-files/serving/<engine>.log`. `agentplaykit model serve` starts the same container and shows its progress.

Default fix: read the server's log under serving/ next to the run log, or watch it start with agentplaykit model serve.

### serving.out_of_memory {#serving.out_of_memory}

**A model container ran out of memory.** The model server was stopped for lack of memory while loading or serving the model. Serve a smaller model or a smaller quantisation (for example `qwen2.5:3b` instead of `qwen2.5:14b`), raise `serve.memory`, or give Docker more memory (Docker Desktop: Settings, Resources).

Default fix: serve a smaller model or quantisation, or give it more memory with serve.memory.

## Model services

### provider.auth {#provider.auth}

**The model service rejected the API key.** The service rejected the key: it is wrong, expired, or lacks permission (for Hugging Face, a token with "Make calls to Inference Providers"). Check the variable named by `api_key_env`. The `anthropic` agent also reports this code when it finds no credentials at all: set `ANTHROPIC_API_KEY`, or sign in with `ant auth login`.

Default fix: check that the key variable holds a valid key for this service, with the access needed.

### provider.model_not_found {#provider.model_not_found}

**The model does not exist, or is no longer available.** Model ids change, and services retire models (Gemini retired `gemini-2.5-flash` for new users). List the models your key can use, for an OpenAI-compatible service: `GET <base_url>/models` with your key, for example in PowerShell: `(Invoke-RestMethod -Uri "https://generativelanguage.googleapis.com/v1beta/openai/models" -Headers @{Authorization = "Bearer $env:GEMINI_API_KEY"}).data.id`. For Ollama, `ollama pull <model>` first.

Default fix: use a model id your key can use, copied from the service's model list.

### provider.rate_limited {#provider.rate_limited}

**The model service is limiting how fast you can send requests.** Free models have tight limits. OpenRouter's "Provider returned error" with 429 usually means the upstream provider (named in the message) is rate-limiting a `:free` model. Wait a minute, try another `:free` model, add credits to raise free limits, raise the agent's `retries`, or run fewer games at once (`max_parallel_per_provider` in experiments).

Default fix: wait a minute and try again, run fewer games at once, or raise the agent's retries.

### provider.quota {#provider.quota}

**Your quota or credits at the model service are used up.** Your credits or daily quota are used up. Add credits, wait for the quota to reset, or switch to a local model (Ollama, or the `transformers` agent on Colab).

Default fix: add credits or wait for the quota to reset, or use another model.

### provider.bad_request {#provider.bad_request}

**The model service rejected the request.** The service did not accept the request: often an option the model does not support (for example `json_mode` or `tool_calls`), or a `base_url` that is not the API address (it usually ends in `/v1`).

Default fix: check the agent's config (model id and options) against the service's documentation.

### provider.no_structured_output {#provider.no_structured_output}

**The model service cannot limit replies to the legal moves.** The agent has `constrain: true`, but the server rejected the structured output request (`response_format` with a JSON Schema). Older servers, and some models behind a gateway, do not support it; for Ollama, you need version 0.5 or later.

Default fix: remove "constrain: true" from the agent's config, or update the server to a version that supports structured output.

### provider.unavailable {#provider.unavailable}

**The model service had an error on its side.** The service had an error (5xx) or is overloaded. AgentPlay retries; if it still fails, run it again later.

Default fix: wait and run it again later; the service may be down or overloaded.

### provider.unreachable {#provider.unreachable}

**AgentPlay cannot reach the model service.** AgentPlay could not connect. Check `base_url`; for local servers, start them (`ollama serve`). A Colab tunnel address changes every time the notebook restarts.

Default fix: check the address (base_url), the network, and that a local server is running.

### provider.timeout {#provider.timeout}

**The model service did not answer in time.** No answer in time. Large or local models can be slow, especially on CPU: raise the agent's `timeout_s`, or `limits.max_seconds` for the whole run.

Default fix: run it again, or raise the agent's timeout_s; large or local models can be slow.

## Agents

### agent.format {#agent.format}

**The agent's reply could not be read.** The model's reply had no readable JSON with an `"action"`. Small models often do this. Set `json_mode: true`, add `wrap: [format_hints]`, lower `temperature`, or use a larger model. `agentplaykit test world.py --sloppy` shows how your world copes with these mistakes.

Default fix: set json_mode: true, add wrap: [format_hints], or use a larger model; the reply needs an "action".

### agent.crashed {#agent.crashed}

**The agent's code failed.** Code in the agent (or a wrapper) raised an error. The message names the agent or wrapper; `agentplaykit test my_agent.py` checks an agent file.

Default fix: fix the agent's (or wrapper's) code; run agentplaykit test on its file.

## Playing yourself

### human.no_terminal {#human.no_terminal}

**A human player has no terminal to type moves in.** A scenario seats a person (`use: human` or `--human`), but standard input is not a terminal: the command's input comes from a pipe, a file or a script. Run it in a terminal window, or add `--live` to play in the browser instead. See [Play it yourself](guides/play-yourself.md).

Default fix: run it in a terminal, or add --live to play in the browser.

### human.not_here {#human.not_here}

**A human player cannot be seated here.** Experiments, benchmark runs, tournaments and `model check` play many games, often in parallel, and measure agents, not people, so they refuse an agent with `use: human`. Play a game yourself with `agentplaykit play`.

Default fix: use `agentplaykit play <scenario> --human` to play a game yourself.

## Worlds

### world.rejected {#world.rejected}

**The world rejected a move.** The world said the move was illegal, and the agent got the reason. Several in a row end in a forfeit (`limits.max_illegal`, default 3). The world's message says what a valid move is; `wrap: [format_hints]` shows the model an example; `limits.count_rejected_steps: false` stops rejected replies from using up `max_steps`.

Default fix: add wrap: [format_hints] to the agent, set json_mode: true, or raise limits.max_illegal.

### world.bug {#world.bug}

**The world's code failed.** The world's code raised an error; the message names the file and line. `agentplaykit test my_world.py` checks a world against the rules.

Default fix: fix the world's code at the file and line shown; run agentplaykit test on its file.

### world.unreachable {#world.unreachable}

**AgentPlay cannot reach the world server.** An `http` world's server did not answer: it is not running, its `url` is wrong, it stopped, it took longer than `timeout_s`, or a `start` command or `image` did not come up within `ready_s`. When AgentPlay started it, the server's own output is kept next to the run log, in `<run>-files/world-server.log`. See [Worlds over HTTP](guides/http-worlds.md).

Default fix: start the world server (or check its url and start command), then try again.

### world.protocol {#world.protocol}

**The world server's answer does not follow the protocol.** The server answered with an HTTP error, with something that is not JSON, with an answer larger than `max_response_kb`, or with a field the protocol does not allow; the message names the request and the field. An illegal move is not an error: answer it with HTTP 200 and `ok: false`. `agentplaykit test http://127.0.0.1:PORT` checks every request against the protocol.

Default fix: fix the server; agentplaykit test <url> checks every answer.

## Evaluators and judges

### evaluator.invalid_result {#evaluator.invalid_result}

**An evaluator gave a result that is not valid.** For the judge: the judge model did not give a verdict in the right shape, even after a second try with an example. Use a larger judge model than the players, and `json_mode: true`.

Default fix: for the judge: use a larger model or json_mode: true; for your own: return eval_result().

### evaluator.bug {#evaluator.bug}

**An evaluator's code failed.** An evaluator's code raised an error; the message names the file and line. The run itself is not affected.

Default fix: fix the evaluator's code; the run itself is not affected.

## Limits

### limit.steps {#limit.steps}

**The run reached max_steps.** The run used up `limits.max_steps`. Raise it; if many steps were rejected replies, set `limits.count_rejected_steps: false`.

Default fix: raise limits.max_steps.

### limit.time {#limit.time}

**The run reached max_seconds.** The run took longer than `limits.max_seconds`. Raise it for slow or local models.

Default fix: raise limits.max_seconds.

### limit.cost {#limit.cost}

**The run reached max_cost_usd.** The run spent `limits.max_cost_usd`. Raise it if you expect a longer run.

Default fix: raise limits.max_cost_usd.

### limit.tokens {#limit.tokens}

**The run reached max_tokens.** An agent reports no cost (no `price` set), so the token cap applied instead. Set the agent's `price` from the provider's price list, or raise `limits.max_tokens`.

Default fix: set the agent's price so the cost limit applies, or raise limits.max_tokens.

## Runs

### run.interrupted {#run.interrupted}

**The run was stopped.** The run was stopped (Ctrl+C). The log ends with `run_end`; run it again to play to the end. Experiments resume where they stopped.

Default fix: run it again to play it to the end.

## Bugs

### internal.bug {#internal.bug}

**AgentPlay hit an unexpected problem.** Something unexpected happened inside AgentPlay. Please report it at https://github.com/thetejasmagade/agentplay/issues with the command you ran and the output of `agentplaykit --debug <same command>`.

Default fix: please report it at https://github.com/thetejasmagade/agentplay/issues with the command you ran; add --debug to see the details.

Details: [SPEC-023](specs/SPEC-023-errors-and-diagnostics.md).
