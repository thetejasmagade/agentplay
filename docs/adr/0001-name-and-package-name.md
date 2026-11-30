# ADR-0001: Name and package name
- Status: Accepted
- Date: 2026-11-30

## Context
"AgentPlay" is the display name, but the PyPI name `agentplay` is already taken.

## Decision
The distribution and import name is **`agentplaykit`** (`pip install agentplaykit`, `import agentplaykit`, CLI `agentplaykit`). "AgentPlay" stays the display name. PyPI availability was checked on 2026-11-30 (404); GitHub, domain and trademark checks are still to do before the first release (M6).

## Consequences
Distribution and import names match, which avoids user confusion. The GitHub repository is still named `agentplay`.
