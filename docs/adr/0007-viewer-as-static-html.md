# ADR-0007: The viewer writes a self-contained HTML file
- Status: Proposed
- Date: 2026-12-01

## Context
v0.4 adds a viewer for run logs (SPEC-012). The two usual designs are a local web server that
reads logs on request, or a generator that writes a static page with the log inside.

## Decision
`agentplaykit view` writes one self-contained HTML file per run (data, script and styles inline)
and opens it in the default browser. There is no server.

## Consequences
- Nothing listens on a port, so there is no local-server attack surface, no port conflicts and
  nothing to stop afterwards.
- A page can be shared as one file (attached to an issue, emailed, published with the docs) and
  opens offline, years later, without AgentPlay installed.
- Log content is untrusted model output, so the page must treat it strictly as text and block
  network loads (VWR-006, VWR-007).
- A very large log makes a large page; v0.4 targets 10,000 events (VWR-018).
- Watching a run live while it plays is not possible with a static file; it is left for later.
