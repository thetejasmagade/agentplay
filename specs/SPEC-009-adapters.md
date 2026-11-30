# SPEC-009: Adapters

- **Status:** Draft
- **Milestone:** M4
- **Owners:** lead maintainer

## 1. Purpose
Built-in agents that connect to real models: Claude API, OpenAI-compatible endpoints (OpenRouter, local servers), MCP, and scripted bots. Adapters implement SPEC-002 and add usage, cost and key handling.

## 2. Terms
- **Adapter:** an agent plugin that wraps a provider SDK. **Fixture:** a recorded provider response used offline in tests.

## 3. Requirements
- **ADP-001** Provider SDKs MUST be imported only inside their adapter and installed as extras (`agentplaykit[claude]`, `[openai]`, `[mcp]`); missing extras MUST give an error naming the extra to install.
- **ADP-002** The framework MUST ship these adapters: `claude` (Claude API), `openai_compat` (any OpenAI-compatible base URL, covering OpenRouter and local servers), `mcp` (an MCP server exposing the move as a tool) and `scripted/*`.
- **ADP-003** Config MUST accept `model`, `api_key_env` (the env var name), `base_url` (openai_compat), `temperature`, `max_output_tokens`, `timeout_s`, `retries`.
- **ADP-004** Adapters MUST declare capabilities (AGT-006) and use tool calls where supported, plain-text with a strict parser otherwise; the log records which mode was used.
- **ADP-005** Every reply MUST report `usage` and `meta.model`/`meta.provider` as the provider returns them (AGT-004, AGT-005).
- **ADP-006** Cost MUST be computed from a price table in the repo (per model, dated); unknown models report `cost_usd: null` and the runner warns that cost caps cannot apply, and counts tokens instead (`max_tokens` cap).
- **ADP-007** Retries MUST use exponential backoff with jitter and MUST honor `Retry-After`; each attempt MUST be reported (AGT-010).
- **ADP-008** API keys MUST be read from the environment only, never logged, never included in error text (SEC-001, SEC-002).
- **ADP-009** Adapters MUST tell models the rules, the legal actions and the reply format, identically for all models (fair comparison).
- **ADP-010** Adapters MUST ship recorded fixtures so CI needs no keys or network; live tests are opt-in via an environment flag.
- **ADP-011** Scripted bots (`scripted/random`, `scripted/minimax`) MUST be deterministic from the seed and cost nothing.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| ADP-001..003 | `ADP-001`..`ADP-003` | |
| ADP-004..007 | `ADP-004`..`ADP-007` | replay recorded Claude and OpenRouter responses |
| ADP-008..011 | `ADP-008`..`ADP-011` | fake key never leaks |

## 5. Open questions
- Where the price table lives and how it is updated (data file with a date vs. fetched).
- Image observations for vision models: deferred.

## 6. Change log
- 2026-11-30: Initial draft.
