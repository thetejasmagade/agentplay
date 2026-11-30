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

## More checks
```bash
python scripts/check_spec_links.py     # every requirement ID has a test (PRO-011)
python scripts/check_licenses.py       # dependencies stay MIT-compatible
pip install -e ".[docs]" && mkdocs serve   # docs site at http://127.0.0.1:8000
```

## Workflow
1. Open an issue (or pick `good first issue` / `world-request`).
2. If behavior changes, open a **spec PR first** (`specs/TEMPLATE.md`, see SPEC-000). Public-interface changes get a 3-day comment window.
3. Add conformance tests (`tests/conformance/`) named after requirement IDs, e.g. `ENV-012`.
4. Implementation PR links the spec and test IDs. Spec and code changes go in separate commits.

## Rules
- Schemas live in `specs/schemas/`; the package ships copies in `src/agentplaykit/schemas/`. After changing one, run `cp specs/schemas/*.json src/agentplaykit/schemas/` (a test fails if they differ).
- If a change to the log format is intended, regenerate the golden log with `UPDATE_GOLDEN=1 pytest -k golden` and explain why in the PR.
- Every Python file starts with `# SPDX-License-Identifier: MIT`.
- Sign off commits (`git commit -s`) per the [Developer Certificate of Origin](https://developercertificate.org/). No CLA.
- `core` must not import `agents`, `envs` or `evals`.
- Runtime code must work on Python 3.8 (no `match`, no `str.removeprefix`, no runtime `list[str]`).
- No test may need a network connection or an API key (opt-in live tests live in `tests/live/`).
- New requirements need a test named after their ID, or an entry in `specs/untested.yaml` with a reason.

Releases follow `docs/release-checklist.md`.
