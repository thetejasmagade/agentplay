# SPEC-015: Hugging Face models

- **Status:** Implemented
- **Milestone:** v0.8.0
- **Owners:** lead maintainer

## 1. Purpose
Let any of the open models on the Hugging Face Hub play in AgentPlay, in two ways:

1. **Hosted:** a `huggingface` preset for Hugging Face's Inference Providers router, so
   `use: huggingface` plus a model id is all a scenario needs (like `gemini` or `groq`).
2. **Local:** a `transformers` agent that loads a model into the same Python process with the
   Hugging Face `transformers` library, with no server, no tunnel and no API key. This is the
   simplest way to run a model on Colab or on a computer with a GPU.

Both use the same prompt and reply parser as every other model agent (ADP-003, ADP-009), so
results stay comparable.

## 2. Terms
Keywords MUST, SHOULD and MAY follow RFC 2119.
- **Hub:** huggingface.co, where models are published under ids like `Qwen/Qwen2.5-3B-Instruct`.
- **Inference Providers:** Hugging Face's hosted service that routes a chat request to a
  company that serves the model, through one OpenAI-compatible address.
- **Chat template:** the model's own rule, stored with its tokenizer, for turning a list of
  messages into the exact text the model was trained on.
- **Revision:** a branch, tag or commit of a model repository on the Hub. A commit hash pins
  the exact weights.
- **safetensors:** a weights file format that holds only numbers and cannot run code when
  loaded, unlike Python pickle files.

## 3. Requirements

### The `huggingface` preset
- **HFM-001** The framework MUST ship a preset `huggingface` (ADP-020) with default `base_url`
  `https://router.huggingface.co/v1` and default `api_key_env` `HF_TOKEN`. It is a hosted
  preset: its key is checked when the agent is created (ADP-021) and it never counts as a free
  local endpoint (ADP-011).
- **HFM-002** `model` MUST be passed to the router unchanged, so Hub ids and the router's
  suffixes work as Hugging Face documents them (for example `org/model`, `org/model:<provider>`,
  `org/model:fastest` or `org/model:cheapest`). The log records the model the response names
  (ADP-010).
- **HFM-003** Errors from the router MUST name the fix: a 401 or 403 says to create a token at
  huggingface.co/settings/tokens with permission to call Inference Providers and put it in
  `HF_TOKEN`; a model that no provider serves says to pick a model with Inference Providers
  available on its Hub page, or to use the `transformers` agent to run it locally.

### The `transformers` agent
- **HFM-004** The framework MUST ship an agent `transformers`, installed with the optional
  extra `agentplaykit[hf]` (ADP-005, ADP-007). The extra installs `transformers` and its
  loading helpers, but not PyTorch: PyTorch builds differ by computer (CPU, CUDA, Apple), so
  when it is missing the error MUST say how to install it (a link to pytorch.org's installer and
  the plain `pip install torch` for CPU). The agent needs Python 3.9 or newer, or the minimum
  that the supported `transformers` release requires if that is higher; on older Python the
  error MUST say so.
- **HFM-005** Its `config` MUST accept:
  - `model` (required): a Hub id or a path to a local folder;
  - `revision` (default `main`): the branch, tag or commit to load;
  - `device`: `auto` (the default: CUDA, then Apple MPS, then CPU), `cuda`, `mps` or `cpu`;
  - `dtype`: `auto` (the default), `float16`, `bfloat16` or `float32`;
  - `max_output_tokens` (default 512) and `temperature` (default 0, which means greedy decoding);
  - `offline` (default false): use only files already downloaded, never the network;
  - `api_key_env` (default `HF_TOKEN`, used only when the variable is set): for gated or private
    models;
  - `trust_remote_code` and `allow_pickle` (both default false; see HFM-012).
- **HFM-006** It MUST build the model's input from exactly the same system and user text as
  every other model agent (ADP-003), turned into model input with the model's own chat template.
  A model without a chat template MUST be rejected with an error saying to choose a chat or
  instruct model (ids often end in `-Instruct` or `-chat`).
- **HFM-007** It MUST parse the generated text with the shared plain-text parser (ADP-009), in
  text mode (`meta.mode: "text"`); it does not offer native tool calls in v0.8.
- **HFM-008** Replies MUST report exact `input_tokens` and `output_tokens` counted with the
  model's tokenizer, `cost_usd: 0` (the model runs on the user's own machine, ADP-011),
  `meta.provider: "transformers"`, and `meta.model` as the model id with the commit hash
  actually loaded, so a run can be repeated with the same weights.
- **HFM-009** With `temperature: 0` the agent MUST decode greedily, so the same model, weights,
  prompt and software versions on the same hardware give the same reply. With `temperature` above
  0 it MUST seed PyTorch's random generator before every call from the agent's seed (SPEC-004)
  and the number of calls so far, so a repeated run on the same setup repeats. Bitwise equality
  across different hardware is not promised.

### Loading and memory
- **HFM-010** A model MUST be loaded once and shared: agents in the same process that name the
  same `model`, `revision`, `device`, `dtype`, `trust_remote_code` and `allow_pickle` (for example both players, the judge,
  or every game of `--runs N` and a tournament) MUST use one loaded copy. Loading MUST happen
  when the agent is created, before `run_start`, so loading time never counts against a run's
  `max_seconds`. `agentplaykit check` MUST NOT import `transformers` or load a model (SCN-013).
- **HFM-011** Before a model is downloaded for the first time, the CLI MUST print a notice naming
  the model and the download size when the Hub reports it. Problems MUST give an error that
  names the fix:
  - a gated model: accept its license on its Hub page and set `HF_TOKEN`;
  - a model that does not exist, or a misspelled id: say so, with the id as given;
  - no network with `offline: true` or the model not yet downloaded: say which;
  - out of memory: try a smaller model, `dtype: float16`, or `device: cpu`.

### Safety
- **HFM-012** The agent MUST load only safetensors weights by default, and MUST refuse a model
  that has only pickle weights, unless config sets `allow_pickle: true`. It MUST NOT run code
  from a model repository unless config sets `trust_remote_code: true`. When either option is
  true, the CLI MUST print a notice the first time that model loads, saying that loading it can
  run code from that repository with the user's permissions (like SEC-012).
- **HFM-013** The token MUST be read only from the environment and MUST NOT appear in logs,
  results or errors (SEC-001, SEC-002). Model output is untrusted text like any agent's (SEC-013).

### Tools and tests
- **HFM-014** `agentplaykit doctor` MUST report whether the `hf` extra and PyTorch are installed,
  their versions, and which devices are available (CUDA with the GPU name, Apple MPS, CPU),
  without loading a model. It MUST say "not installed (only the transformers agent needs it)"
  rather than fail when they are missing.
- **HFM-015** CI MUST test both agents without network or model downloads: the preset against a
  local fake server (ADP-016), and the `transformers` agent against a fake `transformers` module
  that records calls. An opt-in live test MUST run a very small instruct model end to end, and a
  CI job SHOULD run it with CPU-only PyTorch.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| HFM-001..003 | `HFM-001`..`HFM-003` | the preset against a local fake server with `base_url` overridden; 401 and unknown-model fixtures |
| HFM-004..009 | `HFM-004`..`HFM-009` | fake `transformers` module: missing extra and missing PyTorch errors, config, chat template use, token counts, revision in `meta.model`, greedy versus seeded sampling |
| HFM-010..011 | `HFM-010`, `HFM-011` | one load shared by two agents and by `--runs 3`; load before `run_start`; `check` imports nothing; download notice and error texts |
| HFM-012..013 | `HFM-012`, `HFM-013` | pickle-only model refused; remote code refused; notices when allowed; token never in the log |
| HFM-014..015 | `HFM-014`, `HFM-015` | doctor lines with and without the extra; live tiny-model test behind an environment flag |

## 5. Examples

Hosted, through Hugging Face's router (key in `HF_TOKEN`):

```yaml
agents:
  - id: x
    use: huggingface
    config:
      model: "meta-llama/Llama-3.1-8B-Instruct"
      price: {input_per_mtok: 0.0, output_per_mtok: 0.0}   # from the provider's current prices
  - {id: o, use: scripted/minimax}
```

Local, in the same Python process (for example on Colab with a GPU):

```bash
pip install "agentplaykit[hf]" torch
agentplaykit doctor
agentplaykit play scenario.yaml --runs 3
```

```yaml
agents:
  - id: x
    use: transformers
    config:
      model: "Qwen/Qwen2.5-3B-Instruct"
      revision: "main"          # pin a commit hash to repeat a result exactly
  - id: o
    use: transformers
    config: {model: "meta-llama/Llama-3.2-3B-Instruct"}   # gated: accept the license, set HF_TOKEN
```

What the log records for one move:

```json
{"type": "usage", "agent": "x", "input_tokens": 498, "output_tokens": 41, "cost_usd": 0.0,
 "provider": "transformers", "model": "Qwen/Qwen2.5-3B-Instruct@aa8e7238", "mode": "text"}
```

## 6. Open questions
- 4-bit and 8-bit loading (`bitsandbytes`) so 7B and 8B models fit a free Colab GPU.
- Constrained decoding that forces valid reply JSON, which would remove most small-model format
  mistakes; it would change the "same prompt for every model" rule (ADP-003) and needs its own
  decision.
- Vision models (image observations are deferred in SPEC-009 too).
- Pushing run logs and reports to the Hub, and exporting logs as fine-tuning data: separate
  specs.

## 7. Change log
- 2026-12-01: Initial draft.
- 2026-12-01: Accepted by the lead maintainer. HFM-009 seeds PyTorch's generator per call; HFM-010 shares a load per model, revision as written, device, dtype and safety options.
- 2026-12-03: Implemented in v0.8.0; every requirement has a test.

## Changes to other specs on acceptance
- **SPEC-009, ADP-005:** add `transformers` (`agentplaykit[hf]`) to the optional SDK-based
  adapters. **ADP-020:** add the `huggingface` row (`https://router.huggingface.co/v1`,
  `HF_TOKEN`).
- **SPEC-007, new CLI-016:** the `doctor` lines of HFM-014, and the download notice of HFM-011.
- **SPEC-011, new SEC-015:** safetensors-only loading and no remote code by default (HFM-012).
