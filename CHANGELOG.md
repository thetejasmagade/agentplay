# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: [SemVer](https://semver.org/) (0.x until interfaces settle).

## [Unreleased]
### Changed
- `run_start.limits` also records `max_tokens`.
- Model-neutral adapters (any hosted or local agent, ADR-0003); package and import name set to `agentplaykit`; minimum Python lowered to 3.8; pip documented and tested in CI (ADR-0001, ADR-0002).

### Added
- M5: `Evaluator` interface and `<log>.eval.json` results; built-in `outcome` checker and `judge` (any agent adapter grades the run); `play --runs N` with a reproducible summary; `agentplaykit test` conformance kit for plugin authors; treasure-hunt example with a custom checker (SPEC-010, CLI-009).
- M4: model-neutral adapters `openai_compat` (stdlib HTTP), `anthropic` (SDK extra), `command`, `http`, `mcp` (SDK extra); one shared prompt and reply parser; retries with backoff and Retry-After; user-supplied prices (ADR-0004); token cap when cost is unknown; agent `close()` and `secrets()`; examples for local and hosted models (SPEC-009).
- M3: message bus (public and private messages, ordering, size and count limits, `message_dropped` events, `notes` feedback), simultaneous rounds, `rps` world, scripted table talk (`say` config), OX chat example (SPEC-008).

### Changed
- `run_start.limits` now also records `max_message_chars` and `max_messages_per_turn` (golden log regenerated).
- M2: YAML scenarios with split layout and secret detection; registry with `@register`, entry points and `agentplaykit.yaml` project file; CLI `play`, `check`, `env list`, `doctor`; `blank` world; built-in demo; guess example (SPEC-005 to SPEC-007).
- M1 core: `Environment` and `Agent` base classes, JSONL run-log writer/reader/validator, sequential runner with step/time/cost limits, illegal-move forfeits and provider-error handling (SPEC-001 to SPEC-004).
- OX reference world; `RandomAgent` and `MinimaxOX` scripted agents; golden-log test.
- M0 foundation: package skeleton, CI, spec process (SPEC-000), draft security spec (SPEC-011).
