# Real AI models

AgentPlay is model-neutral ([ADR-0003](../adr/0003-model-neutral.md)): no vendor is built
into the core, and every model gets the same prompt.

| `use` | Connects to | Install |
| --- | --- | --- |
| `openai_compat` | OpenAI, OpenRouter, and local servers: Ollama, LM Studio, vLLM, llama.cpp | included |
| `anthropic` | Claude, through the official SDK | `pip install "agentplaykit[anthropic]"` |
| `command` | Any program speaking JSON lines | included |
| `http` | Any agent behind a URL | included |
| `mcp` | A tool on an MCP server | `pip install "agentplaykit[mcp]"` (Python 3.10+) |

## `openai_compat`

```yaml
- id: x
  use: openai_compat
  config:
    base_url: "http://localhost:11434/v1"   # required
    model: "llama3.2"                        # required
    api_key_env: OPENROUTER_API_KEY          # only for hosted APIs
    price: {input_per_mtok: 0.5, output_per_mtok: 1.5}
    tool_calls: false     # default: the model answers with JSON text, which every server supports
    json_mode: false
    temperature: 0.2      # sent only if set
    max_output_tokens: 1024
    timeout_s: 120
    retries: 5          # default; about 30 s of backoff for rate limits
```

## OpenRouter

OpenRouter gives one key for hundreds of hosted models and speaks the OpenAI format:

```yaml
- id: x
  use: openai_compat
  config:
    base_url: "https://openrouter.ai/api/v1"
    model: "<provider>/<model>"          # copy the exact id from openrouter.ai/models
    api_key_env: OPENROUTER_API_KEY
    price: {input_per_mtok: 0.0, output_per_mtok: 0.0}   # the model's listed prices
```

- Pick a **chat (text to text)** model. Embedding models (often with `embed` in the name)
  cannot play: every request is refused and runs end as `aborted`.
- Models ending in `:free` cost nothing but have tight rate limits. Many games in a row hit
  `429` errors; the multi-run summary lists them under `errors:`. Run fewer games, wait
  between batches, or raise `retries`.
- `usage` events record the model OpenRouter actually served, so you can see if it routed you
  elsewhere.

## `anthropic`

```yaml
- id: x
  use: anthropic
  config:
    model: claude-opus-5-5
    api_key_env: ANTHROPIC_API_KEY
    price: {input_per_mtok: 4.0, output_per_mtok: 20.0}
```

It lets the model choose to call the `act` tool (`tool_choice: auto`), sends no sampling
parameters unless you set them, and reports a refusal as an agent error.

## Costs and budgets

- Every call's tokens and cost are logged, and runs stop at `limits.max_cost_usd`
  (default $1).
- AgentPlay ships no price list ([ADR-0004](../adr/0004-no-built-in-prices.md)): set `price`
  from your provider's current price list.
- Local servers cost $0. Without a price, cost is unknown: the log gets a warning and
  `limits.max_tokens` applies instead.

## Keys and safety

- Keys come only from environment variables (`api_key_env`), never from scenario files.
- Keys are redacted from logs, results and errors.
- Keys are never sent over plain `http://` to a remote host (override:
  `allow_insecure_http: true`).
- Redirects are never followed, so a key only goes to the host you named.
- Agent programs (`command`, `mcp`) do not inherit your environment; forward variables with
  `pass_env`.

## Retries

Rate limits and server errors are retried with backoff (`retries`, default 5: waits of 1, 2, 4, 8
and 16 seconds), honoring
`Retry-After`. Each retry is logged as a `provider_error`. If the provider stays down, the
run ends as `aborted`; this never counts as a forfeit.
