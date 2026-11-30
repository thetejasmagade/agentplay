# ADR-0001: Name and package name
- Status: Proposed
- Date: 2026-11-30

## Context
"AgentPlay" is the display name, but the PyPI name `agentplay` is already taken.

## Decision
Pending. Until decided, `agentplay` is a placeholder for the package and import name. Must be settled (PyPI, GitHub, domain, trademark check) before the first release (M6).

## Consequences
A later rename touches `pyproject.toml`, `src/agentplay/`, and docs. Keeping the import name in one place (`pyproject.toml` + package dir) keeps this cheap.
