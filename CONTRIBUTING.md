# Contributing to AgentPlay

Thanks for helping! AgentPlay is **spec-driven**: the spec in `specs/` is the source of truth.

## Dev setup
Python 3.8+ with plain pip:
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```
`uv` also works (`uv venv && uv pip install -e ".[dev]"`).

## Checks (same as CI)
```bash
python scripts/check_spdx.py && python scripts/check_boundaries.py
ruff check . && ruff format --check . && mypy && pytest
```

## Workflow
1. Open an issue (or pick `good first issue` / `world-request`).
2. If behavior changes, open a **spec PR first** (`specs/TEMPLATE.md`, see SPEC-000). Public-interface changes get a 3-day comment window.
3. Add conformance tests (`tests/conformance/`) named after requirement IDs, e.g. `ENV-012`.
4. Implementation PR links the spec and test IDs. Spec and code changes go in separate commits.

## Rules
- Every Python file starts with `# SPDX-License-Identifier: MIT`.
- Sign off commits (`git commit -s`) per the [Developer Certificate of Origin](https://developercertificate.org/). No CLA.
- `core` must not import `agents`, `envs` or `evals`.
- Runtime code must work on Python 3.8 (no `match`, no `str.removeprefix`, no runtime `list[str]`).
- No test may need a network connection or an API key.
