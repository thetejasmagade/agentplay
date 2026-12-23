# Models in containers

Without AgentPlay, to play an open model you start a model server yourself, download the model, wait for
it, set `base_url`, and stop the server afterwards. With `serve:` in an agent's config,
AgentPlay does all of that in a Docker or Podman container:

- it starts the model server from an image pinned in AgentPlay;
- it downloads the model once into a cache that later runs reuse;
- it waits until the model answers, then points the agent at it;
- it removes the container when the command ends, even after an error or Ctrl+C.

The run log records what served the model (engine, image and digest, model, GPUs), so someone
else can repeat the result from the scenario alone.

You need Docker or Podman, running. `agentplaykit doctor` says whether it is ready.

## Serving a model

`serve` works on `chat_api` and every preset built on it (`ollama`, `openai`, ...). Give
`serve` *instead of* `base_url`: AgentPlay sets the URL itself, and `check` refuses both.

### Ollama

```yaml
agents:
  - id: x
    use: ollama
    config:
      model: qwen2.5:3b
      serve: {engine: ollama}
```

The model is pulled from the Ollama library on first use, with download progress.
`serve.model` can pull one name while the agent sends another.

### vLLM

vLLM needs an NVIDIA GPU. `serve.model` is the Hugging Face repository vLLM loads; the agent's
`model` is the name it sends.

```yaml
    use: chat_api
    config:
      model: qwen-small
      serve:
        engine: vllm
        model: Qwen/Qwen2.5-1.5B-Instruct
        env_from: [HF_TOKEN]          # only for gated models: passed by name, never logged
```

### llama.cpp

llama.cpp serves GGUF files on CPU or GPU. `serve.model` names a Hugging Face repository and a
quantisation, as llama.cpp's `-hf` takes it:

```yaml
    use: chat_api
    config:
      model: qwen
      serve: {engine: llamacpp, model: "Qwen/Qwen2.5-1.5B-Instruct-GGUF:Q4_K_M"}
```

### Your own server

Any image that speaks the OpenAI-compatible chat API can be served with `engine: custom`:

```yaml
      serve:
        engine: custom
        image: ghcr.io/example/my-server:1.2.0     # a version tag or a digest; never latest
        command: [serve, --port, "9000", --model, my-model]
        port: 9000                                 # the port inside the container
        ready: /health                             # answers 200 when the model is loaded
```

### Images and versions

Each engine's image is pinned in AgentPlay (`ollama/ollama:0.40.18`,
`vllm/vllm-openai:v0.34.0`, `ghcr.io/ggml-org/llama.cpp:server-b12375`). `serve.image` may name
another version; an image without a tag or with `latest` is refused, so a scenario always names
one version. A new AgentPlay release that updates a pin says so in the changelog.

## Check the serve block first

A first download can take minutes, so check the scenario before you play. `check` reads the
`serve` block without starting anything, and names each mistake with the closest field it knows:

```bash
agentplaykit check bad.yaml
```

```text
error: give "serve" or "base_url", not both: serve sets the agent's base_url (bad.yaml:agents[0].config.serve) -> remove base_url to let AgentPlay start the server, or remove serve [config.invalid]
error: unknown field "gpu" (bad.yaml:agents[0].config.serve.gpu) -> did you mean "gpus"? [config.invalid]
```

## GPUs, memory and the cache

| Field | Default | What it does |
| --- | --- | --- |
| `gpus:` | `auto` | `auto` uses all NVIDIA GPUs when the runtime can pass them through, and the CPU otherwise (it says which). `all`, a list such as `[0, 1]`, or `none`. |
| `memory:` | no cap | A memory cap for the container, such as `16g`. |
| `cache:` | `agentplaykit-models` | The volume where weights are kept, so the second run downloads nothing. |
| `ready_s:` | `600` | How long to wait for the server and the download. |
| `network:` | cut after ready | The container can reach the internet only while it downloads. `on` keeps it; `off` starts it with no network, for a model already in the cache. |
| `keep:` | `false` | Leave the container running after the command, for the next command to reuse. |
| `env_from:` | none | Names of variables (such as `HF_TOKEN`) passed from your environment. |

Waiting for the server does not count toward a run's `time_limit`, and a served model costs
nothing (it counts as local, so the token cap applies as for any local model).

On macOS, containers cannot use the Mac's GPU, so a served model runs on the CPU. For speed,
install Ollama on the Mac itself and use `base_url` instead; AgentPlay says so when it starts one there.

## Sharing one container

Agents with the same serving key (engine, image, model and options) share one container within
a command:

- `agentplaykit play scenario.yaml --runs 20` starts the server once for all 20 runs;
- `agentplaykit experiment run ... --workers 4` starts it before the first run, and all four
  workers use it;
- `agentplaykit bench run SUITE --agent agent.yaml` does the same for a benchmark, and the
  submission and the board show the engine and image.

With `keep: true`, the next command finds the running container by its key and reuses it.

## Commands

```bash
# Start a model by hand: prints base_url, serves until Ctrl+C
agentplaykit model serve '{use: ollama, config: {model: llama3.2, serve: {engine: ollama, keep: true}}}'

# Running model containers: key, engine, model, URL, kept or not
agentplaykit model ps

# Stop one by its key (or the start of it), or all
agentplaykit model stop 28e4a1
agentplaykit model stop --all

# Remove leftover model containers; --cache also removes downloaded weights (it asks first)
agentplaykit model prune
agentplaykit model prune --cache
```

`agentplaykit doctor` reports kept and leftover model containers. `sandbox prune` and
`model prune` each remove only their own containers.

## When something goes wrong

- **The model is too large.** The container is stopped for lack of memory and the error says so
  ([`serving.out_of_memory`](../troubleshooting.md#serving.out_of_memory)). Serve a smaller model
  or a smaller quantisation (for example `qwen2.5:3b` instead of `qwen2.5:14b`), raise `memory:`,
  or give Docker more memory.
- **No GPU is found** (no GPU the runtime can use). `gpus: all` or a list, or vLLM, on a machine where the runtime cannot
  pass GPUs through fails with [`environment.no_gpu`](../troubleshooting.md#environment.no_gpu).
  Install the NVIDIA Container Toolkit and restart Docker, or set `gpus: none` and use Ollama or
  llama.cpp on the CPU.
- **The server does not start.** The error names the step that failed
  ([`serving.failed`](../troubleshooting.md#serving.failed)), and the server's own log is kept
  next to the run log, in `<run>-files/serving/<engine>.log`. `agentplaykit model serve` starts
  the same container and shows its progress.
- **No container runtime.** Nothing starts, and the error says how to start Docker or Podman
  ([`environment.runtime_missing`](../troubleshooting.md#environment.runtime_missing)).

## How it is built

Each served model is two containers and a private network:

- the engine, on an internal network with no route to the internet once the model is ready;
- a small relay (`alpine/socat`, pinned) that publishes `127.0.0.1:<port>` and forwards to the
  engine.

Neither is privileged, neither mounts a host folder, and both carry the label
`agentplaykit=model`, which is how `model ps`, `doctor` and `prune` find them.

Details: [SPEC-033](../specs/SPEC-033-model-containers.md).
