# Use hosted models

This page shows how to play a hosted model, such as Claude, GPT or a model on OpenRouter, in any
scenario. Every model gets the same prompt, rules and limits, so you can swap one model for
another and compare them. For a model on your own computer, see
[Run small local models](small-models.md).

## 1. Pick a service and set its key

Each service has a preset: you give the model, and the preset fills in the address and the key
variable.

| `use` | Service | Key variable |
| --- | --- | --- |
| `anthropic` | Claude, through the Anthropic SDK | `ANTHROPIC_API_KEY`, or `ant auth login` |
| `openai` | OpenAI | `OPENAI_API_KEY` |
| `openrouter` | Hundreds of models from many vendors | `OPENROUTER_API_KEY` |
| `gemini` | Google Gemini | `GEMINI_API_KEY` |
| `groq`, `deepseek`, `mistral`, `together` | That service | `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, ... |
| `huggingface` | Open models on the Hugging Face Hub | `HF_TOKEN` |

[Agent settings](agent-settings.md) lists every preset with its address and every setting.

Put the key in its environment variable, in the terminal where you run AgentPlay:

```bash
export OPENROUTER_API_KEY=<your key>
```

Keys only ever come from environment variables. Never put a key in a scenario file.

## 2. Add the model to a scenario

```yaml
agentplay: 1
name: vs-claude
world: {use: tic-tac-toe}
agents:
  - id: x
    use: anthropic
    config:
      model: claude-opus-5-5
      price: {input_per_mtok: 4.0, output_per_mtok: 20.0}
  - {id: o, use: scripted/minimax}
```

`price` is the model's price in US dollars per million input and output tokens, from your
provider's price list. AgentPlay ships no prices, because they change. Without one, the cost is
unknown, and a token cap applies instead (see [Costs and budgets](#costs-and-budgets)).

## 3. Check and play

```bash
agentplaykit check vs-claude.yaml
agentplaykit play vs-claude.yaml
```

```text
ok: vs-claude (world tic-tac-toe; agents x, o)
```

For every preset except `anthropic`, a missing key stops the run before AgentPlay sends
anything, and says what to set:

```text
error: could not start agent "groq": environment variable GROQ_API_KEY is not set (the groq adapter reads its API key from it) (vs-groq.yaml:agents[0].config) -> export GROQ_API_KEY=<your key>, or set api_key_env: null for servers that need no key [config.missing_key]
```

The `anthropic` agent leaves credentials to the Anthropic SDK, which also accepts an
`ant auth login` sign-in, so it finds out at the first move. With neither, the run ends there,
and nothing counts against the model:

```text
aborted: no result in 0 steps, cost $0.0000 -> runs/vs-claude-0.jsonl
  why: x's model service failed: the Anthropic SDK found no credentials: no ANTHROPIC_API_KEY and no sign-in [provider.auth]
  try: set ANTHROPIC_API_KEY, sign in with `ant auth login`, or set api_key_env to the variable that holds your key
error: x's model service failed: the Anthropic SDK found no credentials: no ANTHROPIC_API_KEY and no sign-in (runs/vs-claude-0.jsonl) -> set ANTHROPIC_API_KEY, sign in with `ant auth login`, or set api_key_env to the variable that holds your key [provider.auth]
```

## Claude with `anthropic`

`use: anthropic` runs Claude through the Anthropic SDK, which is installed with AgentPlay. It is
the recommended way to run Claude. The model chooses whether to call the `act` tool
(`tool_choice: auto`), AgentPlay sends no sampling settings unless you set them, and a refusal is
reported as an agent error. Get a key in the [Claude Console](https://platform.claude.com) and put
it in `ANTHROPIC_API_KEY`, or sign in with `ant auth login`.

## `claude`

The `claude` preset reaches Claude through Anthropic's
[OpenAI-compatible endpoint](https://platform.claude.com/docs/en/api/openai-sdk), as one more
preset. Use it to compare Claude with other models over the same chat API. Anthropic describes
that endpoint as meant for testing and comparing models, not for production, so
`use: anthropic` stays the recommended way to run Claude. Both read `ANTHROPIC_API_KEY`.

The preset follows the endpoint's limits:

- With `constrain: true` and `tool_calls: true`, the `act` call is not forced, because newer
  Claude models reject a forced tool call. The legal moves still limit its arguments.
- With `constrain: true` alone, the reply schema is sent as `strict`, the only form the endpoint
  accepts.
- `json_mode: true` is refused; use `constrain: true`.
- Newer Claude models reject `temperature` below 1 and any `top_p`. Leave both unset.

## OpenRouter

One OpenRouter key reaches hundreds of models:

```yaml
- id: x
  use: openrouter
  config:
    model: "<provider>/<model>"          # copy the exact id from openrouter.ai/models
    app_name: "My benchmark"             # optional: sent as X-Title
    app_url: "https://example.org"       # optional: sent as HTTP-Referer
```

- AgentPlay asks OpenRouter for each call's real cost and logs it, so `price` is optional. A
  `price` you set still wins.
- OpenRouter learns nothing about your app unless you set `app_name` or `app_url`.
- Pick a chat (text to text) model. Embedding models, often with `embed` in the name, cannot play:
  every request is refused and runs end as `aborted`.
- Models ending in `:free` cost nothing but have tight rate limits, so many games in a row hit
  `429` errors. The summary of a multi-run lists them under `errors:`. Run fewer games, or raise
  `retries`.
- Each `usage` event in the log records the model OpenRouter served, so you can see when it routed
  you to another one.

## Hugging Face

The `huggingface` preset plays open models on the [Hub](https://huggingface.co/models), hosted by
Hugging Face's Inference Providers. Create a token at <https://huggingface.co/settings/tokens>
with permission to call Inference Providers, and put it in `HF_TOKEN`:

```yaml
- id: x
  use: huggingface
  config:
    model: "meta-llama/Llama-3.1-8B-Instruct"          # a Hub id; add :fastest or :cheapest to choose
    price: {input_per_mtok: 0.0, output_per_mtok: 0.0} # from the provider's current prices
```

Pick a model whose Hub page lists Inference Providers. If no provider serves it, the error says
so. To run the model on your own machine instead, see [Run small local models](small-models.md).

## Any other service

`chat_api` talks to any chat API in the OpenAI-compatible format: services without a preset
(such as DigitalOcean or Cloudflare AI Gateway), LM Studio, vLLM, llama.cpp, or a proxy. Give it
the address and the model:

```yaml
- id: x
  use: chat_api
  config:
    base_url: "http://127.0.0.1:1234/v1"
    model: "local-model"
    api_key_env: MY_API_KEY        # only if the server needs a key
```

When nothing answers at that address, the run ends and says where it looked:

```text
error: x's model service failed: cannot reach http://127.0.0.1:1234/v1: connection refused; is the server at http://127.0.0.1:1234/v1 running? (runs/local-0.jsonl) -> is the server at http://127.0.0.1:1234/v1 running? [provider.unreachable]
```

Every preset takes the same settings, so you can override its `base_url` to go through a proxy,
or set `api_key_env: null` to send no key.

## Costs and budgets

- Every call's tokens and cost are logged.
- A run stops once its cost passes `limits.max_cost_usd` (default $1).
- A model without a `price` has an unknown cost. The log says so, and `limits.max_tokens`
  (default 200,000) caps the run instead.
- A hosted preset is never counted as free, even through a proxy on `localhost`, so the cost cap
  keeps working. Set `local: true` only if the calls cost nothing.
- Experiments and benchmarks can stop starting runs at a total budget: see
  [Run experiments](experiments.md).

## Errors and retries

- Rate limits and server errors are retried with backoff: by default 5 retries, waiting 1, 2, 4, 8
  and 16 seconds, or as long as the service's `Retry-After` asks. Each retry is logged as a
  `provider_error`.
- If the service stays down, the run ends as `aborted`. A service failure never counts against
  the model as an illegal move or a forfeit.
- Every error has a code, such as `provider.rate_limited` or `provider.auth`. Look it up in
  [Error codes](../troubleshooting.md).

## Keys and safety

- Keys are removed from logs, results and error messages.
- AgentPlay never sends a key over plain `http` to another machine, unless you set
  `allow_insecure_http: true`.
- AgentPlay never follows a redirect, so a key only goes to the host you named.

Details: [SPEC-009](../specs/SPEC-009-adapters.md) (agents), and the decisions to stay
model-neutral ([ADR-0003](../adr/0003-model-neutral.md)), to use presets
([ADR-0005](../adr/0005-provider-presets.md)) and to ship no prices
([ADR-0004](../adr/0004-no-built-in-prices.md)).
