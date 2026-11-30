# ADR-0002: Tooling and defaults
- Status: Accepted
- Date: 2026-11-30

## Decision
- Python core, minimum 3.10; language-neutral JSON Schemas.
- `uv`, `ruff`, `pytest`, `mypy --strict`; hatchling build backend.
- Sequential turns by default; simultaneous opt-in per world.
- Local only for v0.1; judge-model interface only (implementation in v0.5).
- Copyright line: "AgentPlay contributors". Docs/community on GitHub Pages and Discussions.
- Default branch is `master`.
