# AgentPlay

Spec-driven Python framework (package `agentplaykit`). See [CONTRIBUTING.md](CONTRIBUTING.md) for rules; the spec in `specs/` is the source of truth.

## Setup
- Local: `python -m venv .venv`, activate it (`.venv\Scripts\activate` on Windows), then `pip install -e ".[dev]"` and `pre-commit install`.
- Claude Code on the web: dependencies are installed automatically by `.claude/hooks/session-start.sh`.

## Checks (same as CI)
```bash
python scripts/check_spdx.py && python scripts/check_boundaries.py
ruff check . && ruff format --check . && mypy && pytest
```

## Conventions
- Development branch: `claude/laughing-clarke-wakxes`.
- Python 3.8-compatible runtime code; every Python file starts with `# SPDX-License-Identifier: MIT`.
- `core` must not import `agents`, `envs` or `evals`.
- Sign off commits (`git commit -s`).

## Docs rewrite
- Docs live in `docs/` and build with MkDocs Material (`mkdocs.yml`, `scripts/mkdocs_hooks.py`). Don't change `mkdocs.yml`, the theme, `docs/assets/` styling or the hooks unless asked; adding a new page to `nav` is fine. `docs/specs/` is generated from `specs/` at build time, so edit `specs/` (under the spec rules), never `docs/specs/`. Check with `python -m mkdocs build --strict`.
- Skills (in `.claude/skills/`): `documentation` to write pages, `documentation-writer` for structure (tutorial / how-to / reference / explanation; `docs/tutorials/` and `docs/guides/` already split this way), and `stop-slop` for a final wording pass. Skip stop-slop's rules where they would change meaning: RFC 2119 keywords (MUST, SHOULD, MAY), error codes and messages, CLI output and code, which stay verbatim.
- Every `agentplaykit` command in the docs must be run (in a fresh virtual environment from `pip install -e .`) and its real output checked before it is documented. Show real output, trimmed with `...` if long, never typed by hand.
- Never invent flags, config keys, scenario fields, API endpoints or error codes. Check them in the source first: CLI flags in `src/agentplaykit/cli/main.py`, agent config in `src/agentplaykit/agents/`, world config in `src/agentplaykit/envs/`, scenario and log fields in `specs/schemas/`, error codes in `src/agentplaykit/core/errors.py` (each needs its section in `docs/troubleshooting.md`), and the HTTP world protocol in `specs/schemas/world-protocol.schema.json`. Where the docs and a spec disagree, the spec wins.
