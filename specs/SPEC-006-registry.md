# SPEC-006: Registry

- **Status:** Accepted
- **Milestone:** M2
- **Owners:** lead maintainer

## 1. Purpose
Let worlds, agents and evaluators be found by name, from this repo, from the user's project, or from third-party packages, with no framework changes.

## 2. Terms
- **Kind:** `env`, `agent` or `evaluator`. **Local:** defined in the user's project directory. **Global:** installed Python package exposing entry points. **Built-in:** shipped with the framework.

## 3. Requirements
- **REG-001** `@register(kind, name)` MUST register a class or factory under a kind and name; names are lowercase `[a-z0-9_-]`, with `/` allowed for namespaces (`scripted/random`).
- **REG-002** Third-party packages MUST be discoverable through entry-point groups `agentplaykit.envs`, `agentplaykit.agents`, `agentplaykit.evaluators`.
- **REG-003** Lookup order MUST be local, global, built-in (matches SCN-010 steps 2 to 4).
- **REG-004** A name registered twice at the same level MUST raise an error naming both sources. A name at different levels is shadowing: the more local one wins and the registry records the shadow.
- **REG-005** Discovery MUST be lazy: listing names (`env list`) reads entry-point metadata without importing plugin modules; the module is imported only when the plugin is first used.
- **REG-006** The first load of a non-built-in plugin SHOULD print a trust notice naming the package (SEC-004).
- **REG-007** `list(kind)` MUST return names, source level and short description, sorted by name.
- **REG-008** Built-ins MUST include worlds `ox` and `blank`, and agents `scripted/random` and `scripted/minimax` (M1 and M2).
- **REG-009** Registration MUST NOT require editing framework files.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| REG-001..004 | `REG-001`..`REG-004` | |
| REG-005..006 | `REG-005`, `REG-006` | import-spy test |
| REG-007..009 | `REG-007`..`REG-009` | fake entry point fixture |

## 5. Open questions
- Version constraints on plugins (`requires: agentplaykit>=0.1`)? Deferred.

## 6. Change log
- 2026-11-30: Initial draft.
- 2026-11-30: Accepted by the lead maintainer.
