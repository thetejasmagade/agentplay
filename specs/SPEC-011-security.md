# SPEC-011: Security

- **Status:** Accepted
- **Milestone:** M0, M6
- **Owners:** lead maintainer

## 1. Purpose
Define how AgentPlay handles secrets, logs and third-party plugin code.

## 2. Terms
**Secret:** an API key, token or credential. **Plugin:** a world, agent or evaluator not shipped in this repo.

## 3. Requirements
- **SEC-001** Secrets MUST be read from environment variables or an explicit config, never from scenario files.
- **SEC-002** Secrets MUST NOT appear in run logs, error messages or CLI output; the log writer MUST redact known secret values.
- **SEC-003** `agentplaykit check` MUST NOT import or execute plugin code.
- **SEC-004** Loading a non-built-in plugin for the first time SHOULD show a trust notice.
- **SEC-005** Only `core` MAY write run logs; plugins MUST return plain data.
- **SEC-006** The core MUST expose sandbox hook points so later phases (Docker, browser) can restrict plugins.
- **SEC-007** Vulnerabilities MUST be reported privately via GitHub security advisories (see `SECURITY.md`).

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| SEC-001..006 | `SEC-001`..`SEC-006` | Written alongside the features, M1 onward |

## 5. Open questions
- Exact redaction algorithm (pattern vs. known-value matching).

## 6. Change log
- 2026-11-30: Initial draft.
- 2026-11-30: Accepted by the lead maintainer.
