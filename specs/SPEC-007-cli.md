# SPEC-007: CLI

- **Status:** Implemented
- **Milestone:** M2 (`doctor` extended M5)
- **Owners:** lead maintainer

## 1. Purpose
Commands users run: `play`, `check`, `env list`, `doctor` (and `--runs N` in M5). Errors name the file, field and next step.

## 2. Terms
- **Exit code:** 0 success (the run ended and its log was written, whatever the result), 1 run problem (`world_error` or `aborted`), 2 usage or scenario error, 3 environment problem.

## 3. Requirements
- **CLI-001** The command MUST be `agentplaykit` (also `python -m agentplaykit`); `--version` prints the version.
- **CLI-002** `agentplaykit play <scenario> [--seed N] [--out PATH] [--max-steps N] [--max-cost USD] [--runs N]` MUST run the scenario and write the log. With no arguments it runs a built-in demo needing no API key.
- **CLI-003** `agentplaykit check <scenario>` MUST validate the scenario and report all problems (not just the first), without importing plugin code and without network access.
- **CLI-004** `agentplaykit env list` MUST list registered worlds with source and description (REG-007); `agentplaykit env list openspiel` MUST list OpenSpiel's games (SPEC-028 OSP-016).
- **CLI-005** `agentplaykit doctor` MUST check Python version, dependencies and optional extras, API key variables set (never printing values), write access to the log directory, and print a pass/fail line with the fix for each.
- **CLI-006** Exit codes MUST follow the Terms above and be documented in `--help`.
- **CLI-007** An error MUST print on stderr as `error: <what> (<file>:<field>) -> <fix> [<code>]` (SPEC-023); stack traces appear only with `--debug`, and an unexpected crash prints an `internal.bug` record (ERR-013).
- **CLI-008** Flags MUST override scenario values and the log MUST record the effective values.
- **CLI-009** `agentplaykit test <plugin.py | world.yaml | URL> [--world NAME] [--seeds N]` SHOULD check every public `Environment` and `Agent` subclass in the file without changing it: worlds against the SPEC-001 rules, determinism under seeds and log validity; agents for reply shape, capabilities and determinism while playing `--world` (default `blank`). It prints one line per check, `ok` or `FAIL`, with the requirement ID, and exits 0 only if every check passes. For text-move worlds (an action schema of `type: string`) it MUST sample texts and probe with a value the schema rejects (SPEC-017 WLD-009, WLD-010). Given a world server's URL it MUST check it as SPEC-034 HTW-020 describes, and `agentplaykit world serve` MUST behave as HTW-019 describes.
- **CLI-011** With `--runs N` (N > 1), `--out` MUST name a directory for the logs and summary (default `runs/`), and `play` MUST print the summary table (EVL-007, EVL-014).
- **CLI-012** When its output is piped into a program that stops reading early (for example `head`), a command MUST exit with code 1 and no traceback.
- **CLI-013** `agentplaykit view <log.jsonl | summary.json> [--out PATH] [--no-open] [--live]` MUST behave as SPEC-012 VWR-001 to VWR-003 and VWR-019; `agentplaykit play` MUST accept `--live` and `--no-open` (VWR-019, VWR-022).
- **CLI-014** `agentplaykit report <path>... [--out DIR] [--no-open] [--no-pages]` MUST behave as SPEC-013 RPT-008, RPT-009 and RPT-019; `agentplaykit play` on a tournament scenario MUST behave as RPT-004 to RPT-007.
- **CLI-015** `agentplaykit sandbox prune` MUST behave as SPEC-014 SBX-018 (removing kept workspaces too), `agentplaykit workspace list|exec|shell|rm` as SPEC-030 WSP-009, and `doctor` MUST report the container runtime as SBX-017 describes and leftover model containers as SPEC-033 SRV-009 describes, without failing when there is none (sandbox worlds are optional).
- **CLI-016** `doctor` MUST report the Hugging Face extra, PyTorch and the available devices as SPEC-015 HFM-014 describes, without failing when they are missing, and loading a Hub model MUST print the download notice of HFM-011.
- **CLI-017** `agentplaykit new world|agent|wrapper|workspace|browser <name> [--dir DIR]` MUST write a working starter as SPEC-018 SCF-001 to SCF-006, SPEC-030 WSP-022 and SPEC-031 BRW-023 describe (`new world --http` as SPEC-034 HTW-021), and `agentplaykit test <file> --sloppy` MUST report how a world copes with small-model mistakes (SCF-010).
- **CLI-018** `agentplaykit experiment plan|run|status` MUST behave as SPEC-019 describes, and `agentplaykit check` MUST also accept an experiment file (EXP-002).
- **CLI-019** `agentplaykit bench lock|run|verify|board` MUST behave as SPEC-020 describes; a suite MAY be named by a built-in suite's name, its folder or its `suite.yaml`.
- **CLI-020** `agentplaykit model check --agent <agent>` MUST behave as SPEC-025 REL-011 to REL-014 describe, and `agentplaykit model serve|ps|stop|prune` as SPEC-033 SRV-009 to SRV-011 and SRV-019 describe.
- **CLI-021** `agentplaykit play [scenario] --human [ID]` MUST behave as SPEC-027 HUM-012 and HUM-013 describe, in the terminal and with `--live`.
- **CLI-022** `agentplaykit` MUST be usable as a command by itself, not only as `python -m agentplaykit`. When the folder holding the installed command is not on PATH:
  - `doctor` MUST say so, naming the folder and the fix for this system;
  - `agentplaykit path` MUST print the folder, whether it is on PATH, and the fix, and `agentplaykit path --add` MUST add it to the user's PATH for new terminals: the user's environment on Windows, the shell's startup file elsewhere, and nothing twice. For a virtual environment that is not active, it MUST NOT change PATH and MUST print the command that activates it instead;
  - run as `python -m agentplaykit` on a terminal, it SHOULD print a one-line tip naming `python -m agentplaykit path --add`.
- **CLI-023** The examples (the repository's `examples/` folder) MUST ship in the package, so the docs' commands work after `pip install`:
  - `agentplaykit example` MUST list them, each with a one-line description;
  - `agentplaykit example NAME [--dir DIR]` MUST copy one into `DIR/NAME` (default `examples/NAME`), together with any other example it refers to (a `../OTHER/` path), and `--all` MUST copy every one;
  - it MUST NOT overwrite a file that is already there, and MUST name what it skipped;
  - when `play`, `check` or `test` cannot find `examples/NAME/...` and NAME is a shipped example, the error's fix MUST name `agentplaykit example NAME`.
- **CLI-010** Output MUST work without color or TTY; color is optional.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| CLI-001..004 | `CLI-001`..`CLI-004` | |
| CLI-005..008 | `CLI-005`..`CLI-008` | error messages pinned by stored text |
| CLI-009..010 | `CLI-009`, `CLI-010` | |
| CLI-022 | `CLI-022` | PATH folders faked; `--add` writes only to a temporary home |
| CLI-023 | `CLI-023` | copies into a temporary folder; CI's pip-install job runs a copied example from a wheel |

## 5. Examples
```text
error: unknown world "tic-tac-tow" (scenario.yaml:world.use) -> did you mean "tic-tac-toe"? run `agentplaykit env list`
```

## 6. Change log
- 2026-11-30: Initial draft.
- 2026-11-30: Accepted by the lead maintainer.
- 2026-11-30: Clarified that forfeits and limit stops exit 0, since the run completed.
- 2026-11-30: CLI-009 detailed (`--world`, `--seeds`, output); added CLI-011 (`--runs` output).
- 2026-11-30: Implemented in v0.1.0; every requirement has a test (PRO-004, PRO-011).
- 2026-11-30: Added CLI-012 (closed output pipe), from v0.1.0 testing.
- 2026-11-30: The reference world `ox` is renamed `tic-tac-toe` (ADR-0006); no alias.
- 2026-12-01: Added CLI-013 (`view`, `--live`, `--no-open`), with SPEC-012.
- 2026-12-01: Added CLI-014 (`report`, tournaments), with SPEC-013.
- 2026-12-01: Added CLI-015 (`sandbox prune`, doctor runtime lines), with SPEC-014.
- 2026-12-01: Added CLI-016 (doctor lines for the `hf` extra, download notice), with SPEC-015.
- 2026-12-01: CLI-009 checks text-move worlds, with SPEC-017.
- 2026-12-01: Added CLI-017 (`new`, `test --sloppy`), with SPEC-018.
- 2026-12-01: Added CLI-018 (`experiment`), with SPEC-019.
- 2026-12-01: CLI-007 adds the error code and crash handling, with SPEC-023.
- 2026-12-02: Added CLI-019 (`bench`), with SPEC-020.
- 2026-12-03: Added CLI-020 (`model check`), with SPEC-025.
- 2026-12-04: Added CLI-021 (`play --human`), with SPEC-027.
- 2026-12-04: CLI-004 adds `env list openspiel`, with SPEC-028.
- 2026-12-04: CLI-009 takes a world file, and `check` validates one, with SPEC-029 (NCW-004, NCW-015).
- 2026-12-04: CLI-015 adds `workspace list|exec|shell|rm` and CLI-017 `new workspace`, with SPEC-030.
- 2026-12-04: CLI-017 adds `new browser`, with SPEC-031.
- 2026-12-09: CLI-020 adds `model serve|ps|stop|prune` and CLI-015 model leftovers, with SPEC-033.
- 2026-12-12: CLI-009 takes a URL and adds `world serve`, and CLI-017 `new world --http`, with SPEC-034.
- 2026-12-15: Added CLI-022 (the `agentplaykit` command on PATH: `doctor`, `path [--add]`, and a tip).
- 2026-12-23: Added CLI-023 (the examples ship in the package; `agentplaykit example`), from the docs audit.
