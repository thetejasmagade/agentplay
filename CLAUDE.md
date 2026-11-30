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
