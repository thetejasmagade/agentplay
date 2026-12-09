# SPEC-033: Model containers

- **Status:** Implemented
- **Milestone:** v0.23 "Models in containers"
- **Owners:** lead maintainer

## 1. Purpose
Running an open model today takes steps outside AgentPlay:
1. install Ollama, vLLM or llama.cpp, or start one in Docker by hand;
2. download the model;
3. wait until the server answers;
4. point the agent's `base_url` at it;
5. remember to stop it afterwards.

Each step can go wrong in its own way. A scenario that names a local model does not say how its
server was set up, so a result cannot be repeated from the scenario alone.

This spec lets an agent's config say `serve:`, and AgentPlay then does those steps itself:
- it starts the model server in a Docker or Podman container, from a pinned image;
- it downloads the model into a cache that later runs reuse;
- it waits until the model answers, and points the agent at it;
- it removes the container when the work ends.

The run log records what served the model (engine, image digest, model, GPU), so others can
repeat it. Nothing changes for agents without `serve:`.

## 2. Terms
- **Engine:** a kind of model server AgentPlay knows how to start: `ollama`, `vllm`,
  `llamacpp`, or `custom`.
- **Model container:** a container AgentPlay starts to serve one model with one engine.
- **Serve block:** the `serve` mapping in an agent's config that asks for a model container.
- **Model cache:** a named volume (`agentplaykit-models`) where engines keep downloaded
  weights, so a model is downloaded once per machine.
- **Serving key:** a hash of everything that decides what the container serves (engine,
  image, model, engine options, GPUs). Agents with the same serving key share one container.

Keywords MUST, SHOULD and MAY follow RFC 2119.

## 3. Requirements

### Asking for a model container
- **SRV-001** The chat agents MUST accept a `serve` mapping in their config: `chat_api` and
  every preset built on it, including `ollama`. With `serve`, AgentPlay
  starts a model container before the agent's first request and sets the agent's `base_url` to
  it. A scenario that gives both `serve` and `base_url` MUST be refused by `check`, naming both
  fields. Other agents MUST refuse `serve` with an error that names the agents that take it.
- **SRV-002** `serve.engine` MUST be one of `ollama`, `vllm`, `llamacpp` or `custom`. The model
  served is the agent's `model`, unless `serve.model` names it differently (for example a
  Hugging Face repository for vLLM while the agent sends a short name). Unknown fields in
  `serve` MUST be reported by `check` with the closest known field, as elsewhere (SPEC-005).
- **SRV-003** Each built-in engine MUST have a default image, pinned to a version tag in the
  code. `serve.image` MAY replace it. An image given without a tag or digest, or with `latest`,
  MUST be refused, so a scenario always names one version.
- **SRV-004** `engine: custom` MUST take `image`, `command` (a list), `port` (the port inside
  the container) and `ready` (an HTTP path that answers 200 when the model is loaded). The server
  MUST speak the OpenAI-compatible chat API, which the agent then uses as usual.

### Starting, sharing and stopping
- **SRV-005** Before starting a container, AgentPlay MUST check that a container runtime is
  running (SPEC-014's runtime detection: Docker or Podman). Without one, no run MUST start, and
  the error (SPEC-023) MUST name the missing runtime and how to start it.
- **SRV-006** A model container MUST publish its port on `127.0.0.1` only, on a free port that
  AgentPlay picks. It MUST NOT be privileged, MUST NOT mount any host folder, and MUST carry the
  label `agentplaykit=model` and a label with its serving key.
- **SRV-007** AgentPlay MUST wait until the engine is ready before the run's first step:
  - the engine's ready check passes (`/api/version` and then the model pulled, for Ollama;
    `/v1/models` listing the model, for vLLM and llama.cpp; `ready` for custom);
  - for up to `serve.ready_s` seconds (default 600, since a first download can be large).
  Waiting MUST print progress at least every 10 seconds (download progress when the engine gives
  it). Time spent waiting MUST NOT count toward the run's `time_limit`.
- **SRV-008** Agents with the same serving key MUST share one container within one process:
  one `play`, `play --runs`, `experiment`, `bench run` or `model serve`. Runs played at the same
  time (`--workers`) share it too. Agents with different keys get different
  containers.
- **SRV-009** AgentPlay MUST remove each model container it started when the process that
  started it ends, whether the work finished, failed, or was interrupted (Ctrl+C). It MUST NOT
  remove a container it did not start. `doctor` MUST report leftover model containers, and
  `agentplaykit model prune` MUST remove them.
- **SRV-010** `serve.keep: true` MUST leave the container running after the process ends, and
  a later process with the same serving key MUST reuse a running container with that key
  instead of starting another. `agentplaykit model ps` MUST list running model containers (engine,
  model, port, key, started by AgentPlay or kept), and `agentplaykit model stop [KEY|--all]`
  MUST stop them.

### Weights, GPUs and network
- **SRV-011** Engines MUST keep downloaded weights in the model cache volume, mounted at the
  engine's cache path, so a second run downloads nothing. `serve.cache` MAY name another volume.
  `agentplaykit model prune --cache` MUST remove the cache volume only after asking, and MUST say
  how much space it frees.
- **SRV-012** `serve.gpus` MUST take `auto` (the default), `all`, `none`, or a list of device
  numbers. `auto` uses all NVIDIA GPUs when the runtime can pass them through and none
  otherwise, and MUST say which it chose. `all` or a list on a machine where the runtime cannot
  pass GPUs through MUST fail with an error that names the missing piece (for example the NVIDIA
  Container Toolkit) and suggests `gpus: none`. vLLM with `gpus: none` MUST be refused, since it
  needs a GPU.
- **SRV-013** `serve.memory` MAY cap the container's memory (for example `16g`). When the engine
  is killed for lack of memory, the error MUST say so and suggest a smaller model or more memory,
  rather than reporting a failed request.
- **SRV-014** The container MUST have network access only while it downloads the model, unless
  `serve.network: on`. After the model is ready, AgentPlay MUST disconnect it from every network
  except the port it publishes, so a served model cannot reach the internet during a run.
  `serve.network: off` MUST start it with no network at all, for a model already in the cache,
  and fail clearly if the model is not there.
- **SRV-015** Secrets an engine needs (for example `HF_TOKEN` for a gated model) MUST be passed
  by environment variable name only (`serve.env_from: [HF_TOKEN]`), read from AgentPlay's own
  environment. Their values MUST NOT appear in the run log, the scenario, error messages, or
  `model ps` output (SPEC-011).

### What is recorded
- **SRV-016** `run_start` MUST record, for each served agent, `serving`: the engine, the image
  and its digest, the model as served, the model's revision or digest when the engine reports
  one, the GPUs used (model names, not serial numbers), and the serving key. A benchmark
  submission (SPEC-020) MUST carry the same for the tested agent, and the board MUST show the
  engine and image.
- **SRV-017** A served model MUST count as local: its cost is 0 and the token cap applies as for
  any local model (SPEC-009). The time spent starting and loading MUST be recorded once per
  container, not added to any run's duration.
- **SRV-018** The container's own log MUST be kept next to the run log
  (`<run>-files/serving/<engine>.log`, at most 1 MB, start and end kept) when the server fails,
  so a failure can be read after the container is gone.

### Commands, docs and tests
- **SRV-019** `agentplaykit model serve AGENT` MUST start the container for an agent given as for
  `bench run --agent` (a mapping or a YAML file), wait until it is ready, print its `base_url`,
  and keep it running until Ctrl+C. It is for trying a model by hand and for other tools.
- **SRV-020** A guide MUST show:
  - serving a model with each built-in engine;
  - GPUs, memory and the cache;
  - sharing one container across `--runs`, experiments and benchmarks;
  - `model serve`, `model ps`, `model stop` and `model prune`;
  - what to do when the model is too large or no GPU is found.
- **SRV-021** Tests MUST cover the behaviour with a fake runtime and a fake engine, with no
  download, everywhere. CI's `sandbox` job MUST start a real `ollama` container with a model
  small enough for a CI runner, play one game through it, and check that no model container is
  left afterwards.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| SRV-001..004 | `SRV-001`..`SRV-004` | `serve` on chat agents only; both `serve` and `base_url` refused; engines and fields; unpinned images refused; custom engine fields |
| SRV-005..010 | `SRV-005`..`SRV-010` | no runtime: a clear error and no request; 127.0.0.1, no host mounts, labels; ready waits and does not count toward the time limit; one container per serving key across workers; removed on success, failure and Ctrl+C; keep and reuse; `model ps`, `stop`, `prune` |
| SRV-011..015 | `SRV-011`..`SRV-015` | cache volume mounted and reused; GPU choices and errors; memory cap and its error; network cut after ready, `network: off`; secrets by name never logged |
| SRV-016..018 | `SRV-016`..`SRV-018` | `serving` in run_start and submissions; cost 0; container log kept on failure |
| SRV-019..021 | `SRV-019`..`SRV-021` | `model serve` prints the URL; the guide's sections; the CI job's steps |

Tests that start real containers skip without a container runtime, and run in CI's `sandbox` job.

## 5. Examples

```yaml
# Two local models play each other; AgentPlay starts and stops their servers.
agentplay: 1
name: ttt-local
world: {use: tic-tac-toe}
agents:
  - id: x
    use: ollama
    config:
      model: qwen2.5:7b
      serve: {engine: ollama, gpus: auto}         # ollama/ollama, pinned in AgentPlay
  - id: o
    use: chat_api
    config:
      model: qwen-small
      serve:
        engine: vllm
        model: Qwen/Qwen2.5-1.5B-Instruct          # what vLLM loads; the agent sends "qwen-small"
        gpus: [0]
        memory: 24g
        env_from: [HF_TOKEN]
```

```text
$ agentplaykit play examples/ttt-local.yaml --runs 10
model x: starting ollama (ollama/ollama, pinned) with qwen2.5:7b on GPU 0 (NVIDIA L4)
model x: downloading qwen2.5:7b  1.2 GB of 4.7 GB ...
model x: ready on http://127.0.0.1:49731/v1 after 94 s (the model is cached for next time)
model o: starting vllm (vllm/vllm-openai, pinned) with Qwen/Qwen2.5-1.5B-Instruct on GPU 0
model o: ready on http://127.0.0.1:49744/v1 after 61 s
10 runs ...
removed 2 model containers
```

```bash
# Serve a model by hand, for another tool or for several commands in a row
agentplaykit model serve '{use: ollama, config: {model: "llama3.2", serve: {engine: ollama, keep: true}}}'
agentplaykit model ps
agentplaykit model stop --all
```

```yaml
# A custom server that speaks the OpenAI-compatible API
serve:
  engine: custom
  image: ghcr.io/example/my-server@sha256:0123...
  command: [serve, --port, "9000", --model, /models/my-model]
  port: 9000
  ready: /health
```

## 6. Open questions
None open. Settled on acceptance:
- **Apple silicon:** containers on macOS cannot use the Mac's GPU. With `gpus: auto` on macOS,
  AgentPlay MUST warn that the model runs on the CPU and suggest installing Ollama natively and
  using `base_url`; it still starts the container.
- **AMD GPUs and remote machines:** later, in their own spec.
- **Pinned model digests:** recorded when the engine reports them (SRV-016), not required.
- **Images per release:** updating a pinned image is a minor version change, with a changelog
  line naming the new tags.

## 7. Change log
- 2026-12-09: Initial draft.
- 2026-12-09: Accepted by the lead maintainer for v0.23, with details settled for the build:
  - the pinned images are `ollama/ollama:0.40.18`, `vllm/vllm-openai:v0.34.0` and
    `ghcr.io/ggml-org/llama.cpp:server-b12375`;
  - for `llamacpp`, `serve.model` names a GGUF file as `<huggingface repo>:<quant>`
    (llama.cpp's `-hf`), downloaded into the cache;
  - workers of an experiment find the container by its serving-key label; only the process that
    started it removes it;
  - the new error codes are `serving.failed`, `serving.out_of_memory` and `environment.no_gpu`;
  - the open questions are settled in section 6.
- 2026-12-09: Implemented in v0.23.0; every requirement has a test. The port of SRV-006 is
  published by a small relay container (`alpine/socat:1.8.1.1`, pinned, with the same labels),
  so the engine itself can sit on an internal network with no route to the internet (SRV-014).

## Changes to other specs on acceptance
- **SPEC-003, LOG-023:** `run_start.agents[]` MAY carry `serving` (SRV-016).
- **SPEC-007, CLI-020:** `model serve|ps|stop|prune`; CLI-015: `doctor` reports leftover model
  containers.
- **SPEC-009, ADP-024:** chat agents take `serve` (SRV-001).
- **SPEC-020, BEN-004 and BEN-011:** submissions carry `serving`; the board shows engine and image.
- **SPEC-023, ERR-004:** the `serving` codes and `environment.no_gpu`.
