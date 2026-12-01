# SPEC-012: Viewer

- **Status:** Draft
- **Milestone:** v0.4.0
- **Owners:** lead maintainer

## 1. Purpose
Let anyone watch a recorded run as a replay in a web browser, step by step, with each agent's
moves, reasoning, chat, costs and the result, instead of reading JSONL by hand. Like every other
reader, the viewer is driven only by the run log (plan section 2: "the log is the product").

The viewer is a page generator, not a server: `agentplaykit view` turns a log into one
self-contained HTML file and opens it (ADR-0007).

## 2. Terms
Keywords MUST, SHOULD and MAY follow RFC 2119.
- **Run page:** the HTML file generated for one run log.
- **Summary page:** the HTML file generated for a multi-run summary (`<name>-summary.json`).
- **Current step:** the step the replay is showing; the page shows the run as it was after the
  events of that step.
- **View hint:** an optional `view` object a world declares in `describe()`, telling the viewer
  how to draw its observations.

## 3. Requirements

### Command
- **VWR-001** `agentplaykit view <log.jsonl>` MUST write one run page, by default next to the log as `<log>.html` (or at `--out PATH`), print its path, and open it in the default browser unless `--no-open` is given.
- **VWR-002** `agentplaykit view <name>-summary.json` MUST write a summary page and a run page for each listed log that exists, linking each row of the summary to its run page.
- **VWR-003** A path that is not a run log or a summary, or a log that is not valid JSON lines, MUST fail with the standard one-line error naming the file and the fix (CLI-007), exit code 2.

### Source of truth
- **VWR-004** Pages MUST be built only from the run log and, when it exists, its `<log>.eval.json` (SPEC-010). The viewer MUST NOT import worlds or agents or re-run anything.
- **VWR-005** An incomplete log (no `run_end`) MUST still produce a page, with a visible "incomplete run" notice. Event types the viewer does not know MUST be shown generically, never dropped (forward compatibility, LOG-004).

### Safety
- **VWR-006** Log content is untrusted (it includes model output): the page MUST insert every log value as text, never as HTML, and the embedded data MUST be escaped so that no log content can end the script element that carries it.
- **VWR-007** A page MUST work offline and make no network requests: everything (data, script, styles) is inline, and a Content-Security-Policy meta tag MUST forbid loading anything from the network.

### Run page content
- **VWR-008** The header MUST show the world (name, version), seed, each agent (id, kind, model and provider as reported in the log, capabilities), the limits, the result (reason, winners, scores), steps, total cost, duration, and evaluation results when present.
- **VWR-009** Replay controls MUST include first, previous, next, last, a step slider, play/pause with a speed setting, and the keys Left, Right, Space, Home and End.
- **VWR-010** For the current step the page MUST show who acted, the observation they saw, the action, its reasoning, the step result (legal, or the rejection error), usage and running cost, and any `provider_error`, `agent_error`, `warning`, `forfeit` or `limit_hit` events of that step.
- **VWR-011** A conversation panel MUST show every `message` up to the current step with sender, recipients (or "everyone") and step, and every `message_dropped` with its reason.
- **VWR-012** A world MAY declare a view hint. v0.4 defines `{"type": "grid", "key": K, "rows": R, "cols": C}`: the viewer MUST draw `observation[K]` (a list of R×C cells, row by row) as a grid, and when an action is an integer index into it, highlight that cell. Without a hint, or with an unknown type, the viewer MUST show the observation as formatted, collapsible JSON. The `tic-tac-toe` world MUST declare a 3×3 grid on `board`.
- **VWR-013** For simultaneous worlds the page MUST show all actions of a round together, so a viewer sees that the agents chose at the same time.

### Summary page content
- **VWR-014** The summary page MUST show the summary's scenario, runs and seeds, reasons, outcomes, errors (EVL-015), steps and cost spread, and evaluator pass rates, and one row per run with seed, reason, steps, cost, winners and evaluation results.

### Quality
- **VWR-015** Output MUST be deterministic: the same input files give byte-identical pages (no generation timestamps, random ids or absolute paths of the machine).
- **VWR-016** Pages MUST be usable at phone width (no horizontal page scroll at 360 px) and follow the system light or dark color scheme.
- **VWR-017** The viewer MUST add no runtime dependencies: the page template and script ship inside the package and the generator uses the standard library.
- **VWR-018** A run page for a 10,000-event log SHOULD open and step smoothly in a current browser.

### Changes to other specs on acceptance
- **SPEC-001, new ENV-019:** `describe()` MAY include `view` (VWR-012); it MUST be plain data.
- **SPEC-003, new LOG-022:** `run_start.world` MUST carry the world's `view` when it declares one.
  Additive; `log_version` stays 1. Logs from earlier versions have no view and use the JSON fallback.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| VWR-001..003 | `VWR-001`..`VWR-003` | CLI tests with `--no-open`; pinned error messages |
| VWR-004..005 | `VWR-004`, `VWR-005` | data embedded equals the log; truncated log; unknown event |
| VWR-006..007 | `VWR-006`, `VWR-007` | `</script>` and HTML payloads in reasoning and chat; no `http(s)://` loads; CSP present |
| VWR-008..014 | `VWR-008`..`VWR-014` | real browser tests (Playwright) on tic-tac-toe, rps, chat and summary pages; skipped where no browser is installed |
| VWR-015..018 | `VWR-015`..`VWR-018` | byte-identical output; 360 px screenshot check; dependency scan; generated 10,000-event log |

## 5. Examples
```bash
agentplaykit play examples/tic-tac-toe-chat/scenario.yaml
agentplaykit view runs/tic-tac-toe-chat-7.jsonl          # writes and opens runs/tic-tac-toe-chat-7.html
agentplaykit play examples/treasure/scenario.yaml --runs 20
agentplaykit view runs/treasure-summary.json             # summary page linking to 20 run pages
```

```python
class TicTacToe(Environment):
    def describe(self):
        return {
            **super().describe(),
            "view": {"type": "grid", "key": "board", "rows": 3, "cols": 3},
        }
```

## 6. Open questions
- More view types (for example a 2D position on a grid, as in the treasure world, or a scoreboard) after v0.4.
- Comparing two runs side by side.
- Watching a run live while it plays (needs a refresh or a server; out of scope for v0.4).

## 7. Change log
- 2026-12-01: Initial draft.
