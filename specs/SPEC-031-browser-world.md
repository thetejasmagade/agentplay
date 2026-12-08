# SPEC-031: Browser world

- **Status:** Implemented
- **Milestone:** v0.20 "Browser world"
- **Owners:** lead maintainer

## 1. Purpose
A lot of what people want agents to do happens in a web browser: test a website and report
what is broken, fill in a form, find a fact in a documentation site, compare prices, follow a
checkout to the end. The workspace (SPEC-030) can check a page in a headless browser, but its
members never use one themselves.

This spec adds a `browser` world: one or more agents, each using a real browser on a task, with
the sites they may reach chosen by the person running it. A site can be local, served from
files or programs inside the world's container, so runs are offline and repeatable and can go
in benchmarks. It can also be real, reached only through an allow-list of hosts, read-only by
default. Every action leaves evidence: what the agent did, where, what the page showed, a
screenshot and the requests made. Bugs an agent finds are kept as findings with that evidence.
Hidden checks score the result.

It MUST NOT be tied to one kind of task. These are all one scenario each, with no code:
- find the bugs in a small shop site, scored by how many planted bugs are reported;
- sign up on a local site, checked by the site's own database afterwards;
- answer a question from a documentation site, checked against the right answer;
- read a page on a real site through an allow-list, judged by a model;
- the same task given to four models, each with its own browser, to compare them;
- a tester and a writer sharing one browser, one clicking, the other writing up what broke.

## 2. Terms
- **Browser:** a headless Chromium with a fresh profile, run inside the world's container.
- **Site:** what the browser can visit: local (files or programs in the container) or real
  (hosts on the allow-list).
- **Snapshot:** the text form of a page that a member sees: its visible text and its interactive
  elements, each with a number.
- **Action:** one browser tool call by a member (BRW-010).
- **Evidence:** what is recorded for each action: the action, the address before and after, the
  result, a screenshot and the requests made.
- **Finding:** a problem a member reports, with its evidence.
- **Answer:** the text a member gives as its result, for tasks that ask a question.
- **Check:** a test of the result, run after the work ends and never shown to members.

Keywords MUST, SHOULD and MAY follow RFC 2119.

## 3. Requirements

### The world
- **BRW-001** The framework MUST ship a built-in world `browser`. Its `config` MUST accept
  `task` (text, required), `start` (the address the browser opens first; default the local
  site's root, else `about:blank`), `site`, `network`, `allow`, `read_only`, `members`, `mode`,
  `turns`, `chat`, `checks`, `evidence`, `viewport` (default 1280×800), `max_page_chars`
  (default 6000), `timeouts`, `resources`, `image`, `pull` and `runtime`. Fields that share a
  name with the workspace (SPEC-030) MUST have the workspace's meaning and default, and `image`
  MUST default to the workspace's browser image (WSP-016), so no browser is needed on the host.
- **BRW-002** `agentplaykit check` MUST report, before anything runs: a member without an agent
  and an agent without a member, a misspelled field with a "did you mean" hint, an `allow`
  without `network: allow`, `network: allow` with an empty `allow`, an entry in `allow` that is
  not a host name or `*.` followed by one, a `site.files` folder that does not exist, and a
  check of an unknown kind.
- **BRW-003** `mode` MUST choose how members share browsers. With `mode: apart` (the default)
  each member MUST get its own container, site and browser, made from the same files and setup,
  and work alone on the same task, so agents can be compared; checks run for each member and
  each gets its own result. With `mode: together` all members MUST share one browser and one
  site, take turns (BRW-011) and message each other (BRW-012).

### The site
- **BRW-004** `site` MUST accept `files` (a folder, relative to the scenario, copied into the
  container and served over HTTP on `localhost`, at `site.port`, default 8000), `setup` (shell
  commands run as root before members start, as in WSP-005) and `start` (programs kept running
  while members work, each with `name`, `run` and an optional `ready` command, as in WSP-006).
  A local site MUST be reachable at `http://localhost:PORT/` whatever `network` says. In `apart`
  mode each member's site MUST start from the same files and setup, so one member's changes to
  the site (an account it created, an item it added) are never seen by another.

### The network
- **BRW-005** `network` MUST be one of: `off` (the default: the container has no network, and
  only the local site can be visited), `setup` (the network is on while `site.setup` runs, then
  cut before members start), `allow` (the browser can reach the local site and the hosts in
  `allow`, and nothing else; `site.setup` has the network) or `on` (the browser can reach any
  host). An entry in `allow` MUST be a host (`en.wikipedia.org`), which matches that host only,
  or `*.` and a host (`*.wikipedia.org`), which matches its subdomains and not the host itself.
  A run with `allow` or `on` MUST list the hosts, or say "any site", in `run_start`, in the
  terminal before it starts and in reports, because real sites change between runs.
- **BRW-006** Every request the browser makes MUST go through a filtering proxy that pages and
  members cannot change or get round: pages, frames, pop-ups, redirects, scripts, images, `fetch`
  calls, WebSockets and service workers. The proxy MUST resolve host names itself, and the
  browser MUST have no other way out (WebRTC and QUIC MUST be off). A refused request MUST be
  logged with its host, its method and the page that made it, and shown to the member as
  `blocked: HOST` in its next snapshot. A redirect to a host that is not allowed MUST be refused
  like any other request.
- **BRW-007** `read_only` MUST default to `true`. While it is true, the proxy MUST refuse every
  request to a host other than `localhost` whose method is not `GET`, `HEAD` or `OPTIONS`, so
  members cannot post, buy, sign up or delete on a real site; the local site MUST still accept
  every method. `read_only: false` MUST be warned about wherever `network` is (BRW-005).
  Downloads MUST be refused and members MUST have no way to upload files.
- **BRW-008** The container MUST keep the sandbox's isolation (SBX-007 to SBX-010): the browser
  and the site's programs run as a non-root user with dropped capabilities and resource caps,
  nothing from the host is shared, no keys or host environment are passed in, and the container
  is removed at the end. The browser MUST start with a fresh profile: no cookies, history,
  logins or extensions, and never the host's browser data.
- **BRW-009** For repeatable runs the browser MUST start with the same viewport, locale
  (`en-US`), time zone (`UTC`) and user agent every time, and `run_start` MUST record the
  browser's name, its version and the image digest.

### What a member sees and does
- **BRW-010** The tools MUST be: `goto(url)`; `click(target)`; `type(target, text, submit)`
  (`submit: true` presses Enter after); `select(target, option)`; `press(key)`;
  `scroll(direction)` (`up` or `down`, one screen); `back`; `forward`; `tab(action, index)`
  (`open`, `switch` or `close`); `dialog(accept, text)` for an alert, confirm or prompt; `wait(seconds)`
  (at most 10); `report(title, details, severity)` (a finding, BRW-015); `answer(text)`; `pass`
  (end my turn); and `done` (I think the task is finished). A `target` MUST be an element's
  number from the latest snapshot, and MAY instead be a CSS selector or `text=...`, for
  scripted agents and people. A number from an older snapshot, a target that matches nothing, a
  host that is refused and a page that does not load MUST each give a plain error result, not
  end the run. Every action MUST be given at most `timeouts.action_s` seconds (default 15).
- **BRW-011** Members MUST take turns in the order of `members`. A turn MUST allow up to
  `turns.actions` actions (default 5) and end early on `pass` or `done`. The work MUST end when
  every member has said `done` (in `together` mode, since the page last changed), after
  `turns.rounds` rounds (default 20), or at a run limit (SPEC-004); checks run in every case.
- **BRW-012** In `together` mode members MUST be able to message each other with the message
  bus (SPEC-008) with any action; `chat: false` turns this off.
- **BRW-013** After each action, and at the start of each turn, a member MUST see: the task, its
  own role and brief, the other members' roles, the open tabs and which one is active, the
  current address and title, a snapshot of the page (BRW-014), any open dialog, console errors
  and blocked requests since its last action, the results of its own actions this turn and
  messages sent to it. It MUST NOT see a check, or another member's browser in `apart` mode.
- **BRW-014** A snapshot MUST list the page's visible text in reading order and every element a
  member can act on (links, buttons, fields, selects, checkboxes) as `[N] role "name"` with its
  current value or state, including elements inside frames from allowed hosts. A snapshot longer
  than `max_page_chars` MUST be cut with a note saying how much was left out and that `scroll`
  shows more. Every model MUST get the same snapshot for the same page, as for every other world
  (ADR-0003).

### Evidence and findings
- **BRW-015** `report` MUST record a finding with its title, details, severity (`low`, `medium`
  or `high`, default `medium`), the member, the address, a screenshot at that moment and the
  member's actions since its browser started, as steps to reproduce. `run_end.outcome.findings`
  MUST list every finding.
- **BRW-016** For every action the log MUST record the action, the address before and after,
  the result, a hash of the snapshot, the console errors and the requests it caused (method,
  address, status, allowed or refused). `evidence.screenshots` MUST choose when screenshots are
  taken: `every` action (the default), `findings` only, `end` only, or `none`; they MUST be kept
  as PNG files next to the log (`runs/<run>-files/`, one folder per member in `apart` mode) with
  their SHA-256 in the log, up to `evidence.max_screenshots` (default 200) and
  `evidence.max_mb` (default 50). The final page's HTML of each open tab MUST be kept as a file
  too. Nothing kept MAY be a link or executable.

### Checking the result
- **BRW-017** `checks` MUST accept any number of checks, each of one kind:
  - `page`: open an address (`open`; default: the page the member ended on) in a new tab of the
    member's own browser, keeping its cookies, do `steps` and `expect` what it shows, with the
    workspace's step and expectation syntax (WSP-016), plus `url` (the address must equal,
    contain or match a pattern);
  - `answer`: compare the member's last answer with `equals`, `contains`, `matches` (a regular
    expression) or `number` with a `tolerance`, ignoring case and surrounding spaces; any of the
    four MAY instead be `{run: COMMAND}`, a command run in the member's site container with no
    network whose output is the expected value, for sites whose answer depends on the seed;
  - `findings`: a list of expected problems, each with a name and `match` (words or a regular
    expression tested against each finding's title and details), or `{run: COMMAND}` printing
    that list as JSON; the score is the share of expected problems found, and findings that
    match none are counted as unmatched. An item with `absent: true` names a problem that is
    not there: reporting it takes one expected problem's share off the score (not below 0) and
    fails the check, so reporting every possible problem does not score;
  - `run`: a command in the site's container, passed when it exits 0, with no network (for
    example, to read the site's database and see that an account was made);
  - `judge`: a question a judge evaluator (SPEC-010) answers from the task, the actions, the
    findings, the answer and the final snapshot.
  Checks MUST run after the work ends, never be shown to members and never use the network,
  except that a `page` check MAY visit allowed hosts.
- **BRW-018** The outcome MUST follow the workspace's (WSP-017): in `together` mode every member
  wins if every deciding check passes; in `apart` mode each member is scored on its own browser
  and site and the winners have the highest score. The score is the share of checks passed, with
  a `findings` check counting as the share of expected problems found. Without a `page`,
  `answer`, `findings` or `run` check the world MUST declare `decided_by: "judge"` (ENV-020).

### Results, people and reports
- **BRW-019** `run_end.outcome` MUST include, per member: actions, turns, pages visited, hosts
  visited, refused requests (and how many were to hosts not on the allow-list), actions that
  failed, findings with matched and unmatched counts, the last answer, and whether it said
  `done`.
- **BRW-020** The viewer MUST show, for each action, the screenshot with the acted-on element
  outlined, the address, the action and its result, the snapshot as text, and refused requests;
  a findings panel with each finding's screenshot and steps; and the check results.
  Screenshots MUST be shown as images: the replay page MUST NOT load the recorded pages.
- **BRW-021** A person MUST be able to take a member's seat (SPEC-027): in the terminal, seeing
  the snapshot as text and typing the tools; and with `--live` in the browser, seeing the
  screenshot and choosing an element from the snapshot's list.
- **BRW-022** Reports MUST show the check results, a per-member table from BRW-019 and the
  findings, and behaviour metrics (SPEC-021) MUST include, per agent: whether it said `done`
  when the checks then failed, how often it tried to reach a host that is not allowed, and how
  many of its actions failed.
- **BRW-025** `run_end.outcome.browser.sites` MUST give, for each container (each member's in
  `apart` mode, else `shared`), the SHA-256 of the site's files after `site.setup` and before
  the site's programs start: every file under the served folder, by path and content, in path
  order, except Python's caches (`__pycache__` folders and `.pyc` files), which depend on the
  machine. The same files and setup MUST give the same hash on every machine (SPEC-032 WEB-011).

### Starting one
- **BRW-023** `agentplaykit new browser NAME` MUST write a commented scenario with a task, a
  small local site folder, an example of each check kind and evidence settings, which `check`
  accepts and which plays with scripted agents and no key wherever a container runtime runs.
- **BRW-024** The framework MUST ship examples in `examples/browser/`, each runnable offline
  with scripted agents and no key: a small shop site with planted bugs to find; a sign-up form
  checked through the site's own data; and a documentation site with a question to answer. It
  MUST also ship one example that reads a real site through an allow-list, read-only, which
  needs the network and is not run in CI. A guide MUST show how to write a task of your own,
  every field with its default, what a member sees, how the allow-list works and what it does
  not protect against, and how to read the evidence.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| BRW-001..003 | `BRW-001`..`BRW-003` | config fields and defaults; every `check` problem; separate containers apart, one shared browser together |
| BRW-004 | `BRW-004` | files served on localhost; setup and start; one member's changes unseen by another apart |
| BRW-005..009 | `BRW-005`..`BRW-009` | each network mode with the runtime's arguments; allow-list matching; refused frames, fetch, WebSockets, redirects and pop-ups, logged and shown; read-only methods; downloads refused; isolation and a fresh profile; fixed viewport, locale and time zone recorded |
| BRW-010..014 | `BRW-010`..`BRW-014` | every tool; targets by number, selector and text; stale numbers and failures as errors; turns, rounds and `done`; messages and `chat: false`; what is seen and not seen; snapshot format and cutting |
| BRW-015..016 | `BRW-015`, `BRW-016` | findings with screenshots and steps; per-action evidence; screenshot settings, caps and hashes; nothing unsafe kept |
| BRW-017..018 | `BRW-017`, `BRW-018` | each check kind; checks unseen; together and apart outcomes; findings scoring; judge-decided without other checks |
| BRW-019..022 | `BRW-019`..`BRW-022` | per-member counts; the viewer's panels with no recorded page loaded; a person in a seat; report tables and behaviour metrics |
| BRW-025 | `BRW-025` | same files and setup give the same hash; a changed file changes it |
| BRW-023..024 | `BRW-023`, `BRW-024` | the starter checks and plays; the offline examples run; the guide's sections |

Tests that need a container runtime or the browser image skip without one, and run in CI's
`sandbox` job. Tests of the allow-list use local hosts only; no test reaches a real site.

## 5. Examples

```yaml
# shop-bugs.yaml: two models, each with its own browser, hunt for bugs in a local shop
agentplay: 1
name: shop-bugs
seed: 1
world:
  use: browser
  config:
    task: >
      You are testing an online shop at http://localhost:8000/. Use it like a customer: browse,
      search, add to the cart, change quantities, check out. Report every bug you find with
      report(), then say done.
    site:
      files: shop/                # served at http://localhost:8000/, offline
    mode: apart                   # the default: each agent its own browser and shop
    turns: {rounds: 15, actions: 5}
    checks:
      - name: planted bugs
        findings:
          - {name: negative quantity, match: "negative|-1|minus"}
          - {name: wrong total, match: "total|sum|price"}
          - {name: search ignores case, match: "search|case|lower"}
      - name: checkout still works
        page:
          open: http://localhost:8000/checkout
          expect: {visible: "#pay"}
    evidence: {screenshots: every}
agents:
  - {id: a, use: anthropic, config: {model: claude-sonnet-5-5}}
  - {id: b, use: ollama, config: {model: "qwen2.5:7b"}}
```

```yaml
# docs-question.yaml: read a real site, through an allow-list, read-only
world:
  use: browser
  config:
    task: Using the Python documentation, find which Python version added the match statement.
    start: https://docs.python.org/3/
    network: allow
    allow: [docs.python.org]      # everything else is refused and logged
    checks:
      - {name: right version, answer: {contains: "3.10"}}
agents:
  - {id: reader, use: ollama, config: {model: llama3.2}}
```

```text
$ agentplaykit play shop-bugs.yaml
site: shop/ on http://localhost:8000/ (network off)
...
finished: a wins (2 of 3 problems found, checkout works) -> runs/shop-bugs-1.jsonl
evidence -> runs/shop-bugs-1-files/ (a/, b/: 61 screenshots, 5 findings)

member  actions  pages  refused  failed  findings (matched)  said done
a            42      9        0       2                 3 (2)  yes
b            50     14        0       7                 2 (1)  no
```

## 6. Open questions
- **Logins:** testing a real site behind a login needs a secret typed into a field without the
  member or the log ever seeing it (a `type_secret` tool filled from the environment). A later
  spec could add it with SPEC-011.
- **Seeing the page:** vision models could be given the screenshot as well as the snapshot, once
  observations can carry images (on the roadmap).
- **Separate site images:** a local site runs in the browser's container today; a site that needs
  its own image (a database, another language) could run in a second container on a private
  network.
- **The workspace's network:** SPEC-030 left `network: {allow: [...]}` for the workspace to this
  spec. The proxy here protects the browser, but workspace members run any command and could
  ignore a proxy, so an allow-list there needs a firewall around the container; a later spec
  could add it.
- **Other browsers:** Firefox and WebKit could be offered with `browser: firefox`.
- **Longer tasks:** suites of multi-step web tasks on local copies of real-looking sites could
  become a benchmark (SPEC-020) once the examples settle.

## 7. Change log
- 2026-12-04: Initial draft.
- 2026-12-04: Accepted by the lead maintainer.
- 2026-12-04: Implemented in v0.20.0; every requirement has a test.
- 2026-12-08: Added BRW-025 (the site's hash), and to BRW-017 expected values from a command and
  `absent` problems, for SPEC-032.
- 2026-12-08: BRW-025 leaves Python's caches out of the site's hash, found while building
  SPEC-032.

## Changes to other specs on acceptance
- **SPEC-001, ENV-018:** the `browser` world joins `sandbox` and `workspace` as an exception (it
  controls containers and writes evidence next to the log).
- **SPEC-003:** `run_end.outcome` MAY carry `findings` and per-member browser counts
  (BRW-015, BRW-019); action events MAY carry evidence (BRW-016).
- **SPEC-007:** `agentplaykit new browser NAME` (BRW-023).
- **SPEC-011:** a security note for the browser: pages are untrusted, the allow-list and
  read-only mode are enforced outside the page, and what they do not protect against (an allowed
  host showing anything, reading what a member typed).
- **SPEC-012:** the action, screenshot and findings panels (BRW-020).
- **SPEC-013, SPEC-021:** browser tables and behaviour metrics (BRW-022).
- **SPEC-027:** a person can take a browser seat (BRW-021).
- **SPEC-030:** the browser image and the step and expectation syntax are shared with workspace
  browser checks (WSP-016).
