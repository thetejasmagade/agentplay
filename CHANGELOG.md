# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/). Versioning: [SemVer](https://semver.org/) (0.x until interfaces settle).

## [Unreleased]
### Changed
- Model-neutral adapters (any hosted or local agent, ADR-0003); package and import name set to `agentplaykit`; minimum Python lowered to 3.8; pip documented and tested in CI (ADR-0001, ADR-0002).

### Added
- M1 core: `Environment` and `Agent` base classes, JSONL run-log writer/reader/validator, sequential runner with step/time/cost limits, illegal-move forfeits and provider-error handling (SPEC-001 to SPEC-004).
- OX reference world; `RandomAgent` and `MinimaxOX` scripted agents; golden-log test.
- M0 foundation: package skeleton, CI, spec process (SPEC-000), draft security spec (SPEC-011).
