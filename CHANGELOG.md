# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: [SemVer](https://semver.org/)
(0.x until the interfaces settle). The scenario schema (`agentplay: 1`) and the run log
(`log_version: 1`) are versioned separately.

## [Unreleased]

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
