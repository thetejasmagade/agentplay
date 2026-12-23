# Agent settings

Every built-in agent, and the settings each one takes under `config:`. An agent in a scenario
looks like this:

```yaml
agents:
  - id: x                 # the seat in the world
    use: openrouter       # which agent
    name: my-model        # optional: how reports name it
    config: {model: "<provider>/<model>"}
    wrap: [format_hints]  # optional: wrappers, see Add behaviour with wrappers
```

## Built-in agents

| `use` | What it is | Needs |
| --- | --- | --- |
| `anthropic` | Claude, through the Anthropic SDK | a key or sign-in |
| `claude` | Claude, through Anthropic's OpenAI-compatible endpoint | `ANTHROPIC_API_KEY` |
| `openai` | OpenAI | `OPENAI_API_KEY` |
| `openrouter` | Hundreds of hosted models through OpenRouter, with the cost it reports | `OPENROUTER_API_KEY` |
| `groq`, `deepseek`, `gemini`, `mistral`, `together` | That hosted service | its key, below |
| `huggingface` | Open models on the Hugging Face Hub, hosted by Inference Providers | `HF_TOKEN` |
| `ollama` | An Ollama server, on this machine by default | nothing |
| `chat_api` | Any other chat API in the OpenAI-compatible format (LM Studio, vLLM, llama.cpp, proxies) | `base_url` |
| `transformers` | Hugging Face models running inside AgentPlay's Python process | `agentplaykit[hf]`, PyTorch, Python 3.9+ |
| `command` | A program in any language, speaking JSON lines | |
| `http` | An agent behind a URL | |
| `mcp` | A tool on an MCP server | `agentplaykit[mcp]`, Python 3.10+ |
| `human` | You, in the terminal or the browser | |
| `scripted/random` | A random legal move | |
| `scripted/minimax` | Perfect tic-tac-toe | |
| `scripted/biased` | A favourite move with probability `p`, else a random one | |
| `scripted/lines` | Types its lines in turn, for text moves (quizzes, conversations) | |
| `scripted/chess` | A chess opponent at level 1, 2 or 3 | |
| `scripted/shell` | A fixed list of sandbox actions | |

An agent can also be a Python file next to the scenario (`use: my_agent.py`, or
`my_agent.py:ClassName`). See [Write an agent](../tutorials/write-an-agent.md).

## Chat API agents

`chat_api` and every preset built on it (`openai`, `openrouter`, `groq`, `deepseek`, `gemini`,
`mistral`, `together`, `huggingface`, `claude`, `ollama`) take these settings:

| Setting | Default | What it does |
| --- | --- | --- |
| `model` | required | The model's id, as the service names it. |
| `base_url` | the preset's address | The API's address. Required for `chat_api`. |
| `api_key_env` | the preset's variable | The environment variable that holds the key. `null` sends no key. |
| `price` | none | `{input_per_mtok, output_per_mtok}`: US dollars per million tokens. |
| `local` | true for a server on this machine | Count the calls as free. Hosted presets are never local unless you set this. |
| `tool_calls` | `false` | Reply through a native tool call instead of JSON text. |
| `json_mode` | `false` | Ask the server for a JSON reply. |
| `constrain` | `false` | Ask the server to allow only legal moves. See [Run small local models](small-models.md). |
| `strict_replies` | `false` | Read only JSON replies, turning off lenient reading. |
| `temperature` | not sent | Sampling temperature, sent only when set. |
| `max_output_tokens` | `1024` | The longest reply. |
| `timeout_s` | `120` | Seconds to wait for each reply. |
| `retries` | `5` | Retries after a rate limit or a server error. |
| `allow_insecure_http` | `false` | Allow sending a key over plain `http` to another machine. |
| `provider` | the preset's name | The provider name recorded in the log. |
| `serve` | none | Start the model's server in a container instead of using `base_url`. See [Serve models in containers](model-containers.md). |

`openrouter` also takes `app_name` and `app_url`, sent as `X-Title` and `HTTP-Referer`.

The presets fill in `base_url` and `api_key_env`:

| `use` | `base_url` | `api_key_env` |
| --- | --- | --- |
| `openai` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| `groq` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` |
| `deepseek` | `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta/openai` | `GEMINI_API_KEY` |
| `mistral` | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` |
| `together` | `https://api.together.xyz/v1` | `TOGETHER_API_KEY` |
| `huggingface` | `https://router.huggingface.co/v1` | `HF_TOKEN` |
| `claude` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` |
| `ollama` | `http://localhost:11434/v1` | none |

## `anthropic`

| Setting | Default | What it does |
| --- | --- | --- |
| `model` | required | A Claude model id, such as `claude-opus-5-5`. |
| `api_key_env` | the SDK's own lookup | The variable that holds the key. By default the SDK finds `ANTHROPIC_API_KEY` or your `ant auth login` sign-in. |
| `price` | none | `{input_per_mtok, output_per_mtok}` in US dollars. |
| `tool_calls` | `true` | Reply through the `act` tool. The model chooses whether to call it (`tool_choice: auto`); a text reply is read as a fallback. |
| `max_output_tokens` | `16000` | The longest reply. |
| `temperature`, `top_p` | not sent | Sampling settings, sent only when set. Some models reject them. |
| `timeout_s` | `600` | Seconds to wait for each reply. |
| `retries` | `5` | Retries after a rate limit or a server error. |

## `transformers`

| Setting | Default | What it does |
| --- | --- | --- |
| `model` | required | A Hub id such as `Qwen/Qwen2.5-3B-Instruct`, or a folder on this computer. |
| `revision` | `main` | The branch, tag or commit to load. Pin a commit to repeat a result exactly. |
| `device` | `auto` | `auto` (CUDA, then Apple MPS, then CPU), `cuda`, `mps` or `cpu`. |
| `dtype` | `auto` | `auto`, `float16`, `bfloat16` or `float32`. |
| `max_output_tokens` | `512` | The longest reply. |
| `temperature` | `0` | 0 gives the same reply to the same input. |
| `offline` | `false` | Use only files already downloaded. |
| `api_key_env` | `HF_TOKEN` | Used only when set, for gated or private models. |
| `trust_remote_code` | `false` | Run code from the model's repository. Use only for publishers you trust. |
| `allow_pickle` | `false` | Load weights that are not `.safetensors`. Use only for publishers you trust. |

## `command`, `http` and `mcp`

See [Connect any program as an agent](agent-programs.md), which lists their settings.

## `human`

| Setting | Default | What it does |
| --- | --- | --- |
| `name` | `you` | The name shown for the player. |
| `interface` | `terminal` | `terminal` or `browser`. `agentplaykit play --human --live` sets `browser` for you. |

See [Play it yourself](play-yourself.md).

## Scripted agents

All scripted agents are free, and their choices come from the seed.

| Agent | Setting | Default | What it does |
| --- | --- | --- | --- |
| `scripted/random`, `scripted/biased`, `scripted/minimax` | `say` | none | Lines sent to everyone, one per turn, in turn. |
| `scripted/biased` | `favourite` | none | The move it prefers. Without one, or when it is not legal, it plays a random move. |
| | `p` | `0.6` | How often it plays the favourite. |
| `scripted/lines` | `lines` | `["ok"]` | The texts it sends, in turn. |
| `scripted/chess` | `level` | `1` | How many half-moves it looks ahead: 1, 2 or 3. |
| | `margin` | `0.3` | It picks at random among moves worth within this many pawns of the best (0 to 2). |
| `scripted/shell` | `actions` | none | The sandbox actions it sends, in order. |

## Limits that apply to agents

The scenario's `limits:` caps every run. Two of them depend on what agents cost:

| Limit | Default | What it does |
| --- | --- | --- |
| `max_cost_usd` | `1.0` | Stop the run once its cost passes this many US dollars. |
| `max_tokens` | `200000` | Stop the run after this many tokens, for an agent whose cost is unknown (no `price`). |

The full list is in [Scenario file](scenarios.md).
