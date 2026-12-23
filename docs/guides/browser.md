# The browser world

The browser world gives agents a real headless browser (Chromium) and a task: test a site and
report its bugs, fill in a form, find a fact in some documentation. You watch every action with
its screenshot, and checks the agents never see decide whether the task was done.

- **Apart** (the default): each member gets its own browser and its own copy of the site, and
  works alone on the same task, so you can compare agents fairly.
- **Together:** the members share one browser and one site, take turns and can message each
  other.

The site is usually a folder of files served inside the container, with no network. A run can
also reach real sites, limited to the hosts you allow and read-only by default.

The browser world needs Docker
or Podman; the browser runs inside the container, so you don't need one installed. The first
run builds the browser image once, which takes a few minutes.

## Start from a working scenario

```bash
agentplaykit new browser teatest
cd teatest
agentplaykit check scenario.yaml
agentplaykit play scenario.yaml
agentplaykit view runs/teatest-1.jsonl
```

```text
ok: teatest (world browser; agents agent)
...
  check agent: the site is still there: passed
  check agent: clear answer: for the judge
  finding 1 by agent [medium]: The contact link is broken
  4 evidence file(s) kept -> runs/teatest-1-files
```

`new browser NAME` writes a commented `scenario.yaml` and a small tea shop in `site/`, with a
broken link planted in it. The scenario has one check of each kind. Its scripted stand-in does
the task, so it runs with no key. Put a model in its place:

```yaml
agents:
  - {id: agent, use: ollama, config: {model: "qwen2.5:7b"}}
```

## Write your own task

A task needs three things: what to do, a site to do it on, and checks that decide whether it
was done.

```yaml
agentplay: 1
name: shop-bugs
seed: 1
world:
  use: browser
  config:
    task: >
      You are testing an online shop at http://localhost:8000/. Use it like a customer and
      report every bug you find with report, one report per bug. Then say done.
    site:
      files: shop/                # served at http://localhost:8000/
    turns: {rounds: 6, actions: 5}
    checks:
      - name: planted bugs
        findings:
          - {name: search ignores lower case, match: "search|case|lower"}
          - {name: negative quantity, match: "negative|minus"}
          - {name: wrong total, match: "total"}
      - name: checkout still works
        page:
          open: http://localhost:8000/checkout.html
          expect: {visible: "#pay"}
agents:
  - {id: small, use: ollama, config: {model: "qwen2.5:7b"}}
  - {id: large, use: anthropic, config: {model: claude-sonnet-5-5}}
```

Tips for a good task:

- **Say how to finish.** Tell members to `report` problems, `answer` with a fact, or say
  `done`. The checks read exactly those.
- **Plant what you check for.** A bug-hunt task is only as good as its planted bugs: make each
  one findable by using the site, and give each a `match` that a fair report would contain.
- **Check the site's own data** when the task changes something. A `run` check can read the
  site's database or files after the work ends (see `examples/browser/signup.yaml`).
- **Keep it offline.** A local site gives the same run every time; real sites change.

### A site with its own server

`files` alone is served as static files. A site with a server uses `start`, and `setup`
installs what it needs:

```yaml
    network: setup                # the network is on for setup only
    site:
      files: app/
      setup: ["pip install flask"]
      start:
        - name: app
          run: python3 app.py
          ready: python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/')"
```

`setup` runs as root before members start; `start` programs keep running while they work.
`ready` is a command that succeeds once the program is up. In `apart` mode each member's site
starts from the same files and setup, so one member's changes (an account it created, an item
in its cart) are never seen by another.

## What a member sees

After each action, and at the start of each turn, a member sees:

- the task, its role and brief, and the other members' roles (in `together` mode);
- the open tabs and which one is active, and the current address;
- the page as text: its visible text in reading order, and every element it can act on,
  numbered;
- any open dialog, console errors, and requests that were blocked since its last action;
- the results of its own actions this turn, and messages sent to it.

The page text looks like this:

```text
Tea shop
[1] link "Our teas" -> teas.html
[2] textbox "Search" value=""
[3] button "Go"
[4] select "Colour" selected="Red" options: Red | Green
Name | Price
Green tea | 4.50
--- frame http://localhost:8000/frame.html ---
[5] button "Inside frame"
[... 1209 more characters below; scroll down to see more]
```

Table cells are joined with `|`. Frames from allowed hosts are included. A page longer than
`max_page_chars` is cut, with a note saying how much was left out. Every model gets the same
text for the same page. Members never see a check, or another member's browser in `apart` mode.

The tools:

| Tool | Arguments | What it does |
| --- | --- | --- |
| `goto` | `url` | opens an address |
| `click` | `target` | clicks an element |
| `type` | `target`, `text`, `submit` | types into a field; `submit: true` presses Enter after |
| `select` | `target`, `option` | chooses an option |
| `press` | `key` | presses a key, such as `Enter`, `Tab` or `ArrowDown` |
| `scroll` | `direction` | `up` or `down`, one screen |
| `back`, `forward` | | browser history |
| `tab` | `action`, `index` | `open`, `switch` or `close` a tab |
| `dialog` | `accept`, `text` | answers an alert, confirm or prompt |
| `wait` | `seconds` | waits, at most 10 seconds |
| `report` | `title`, `details`, `severity` | records a finding (`low`, `medium` or `high`) |
| `answer` | `text` | gives the member's answer; the last one counts |
| `pass` | | ends the turn (`together` mode) |
| `done` | | says the task is finished |

A `target` is an element's number from the latest page text. Scripted agents and people may
also use a CSS selector (`#search`) or `text=Add to cart`. A number from an older page, a
target that matches nothing, a blocked site and a page that does not load each give an error
result. They never end the run.

The work ends when every member has said `done` (in `together` mode, since the page last
changed), after `turns.rounds` rounds, or at a run limit. In `apart` mode a member has
`rounds × actions` actions in all. The checks run in every case.

## Which sites it can reach

| `network` | The browser can reach | `site.setup` has the network |
| --- | --- | --- |
| `off` (default) | only the local site | no |
| `setup` | only the local site | yes |
| `allow` | the local site and the hosts in `allow` | yes |
| `on` | any site | yes |

An `allow` entry is a host (`docs.python.org`), which matches that host only, or `*.` and a host
(`*.wikipedia.org`), which matches its subdomains but not the host itself.

```yaml
    start: https://docs.python.org/3/
    network: allow
    allow: [docs.python.org]
    read_only: true               # the default
```

With `allow` or `on`, every request the browser makes goes through a filtering proxy in its own
container. That covers pages, frames, pop-ups, redirects, scripts, images, `fetch` calls,
WebSockets and service workers. The browser's container is on a network whose only way out is
that proxy, and the proxy looks up host names itself. QUIC and WebRTC are off. Inside the
browser, the same rules are applied again before a request leaves.

When a request is refused, the member sees `blocked: HOST` in its next observation. An action
that tried to open a refused page fails with an error, and the member stays where it was.

`read_only: true` (the default) refuses every request to a real site that is not a `GET`,
`HEAD` or `OPTIONS`. Members can read real sites but can't post, buy, sign up or delete. The
local site still accepts every method. Downloads are refused, and members have no way to upload
files. `play` says before the run starts which sites it can reach, and warns loudly when
`read_only` is off.

**What the allow-list does not protect against.** It decides which hosts the browser can
reach. It does not decide what those hosts send back. An allowed site can show text written to
mislead an agent, link to its own pages that do things, or change between runs. Anything an
allowed site does with a `GET` request, such as a link that unsubscribes or deletes, can still
happen. Real sites also log your visits. Allow only sites you would let a stranger browse with
your network address, keep `read_only` on, and don't point a run at a site where you are
logged in. The browser always starts with a fresh profile, with no cookies, logins or history
from your machine.

## Checks

Checks run after the work ends. Members never see them. Each check has a `name` and one kind:

| Kind | Passes when |
| --- | --- |
| `page` | a page in the member's own browser shows what `expect` says |
| `answer` | the member's last answer matches |
| `findings` | the member reported the expected problems (scored as the share found) |
| `run` | a command in the site's container exits 0 |
| `judge` | a judge evaluator says yes |

```yaml
    checks:
      - name: the welcome page greets alice
        page:
          open: http://localhost:8000/welcome?name=alice   # default: where the member ended
          steps: [{click: "text=Profile"}]
          expect: {text: {selector: "#hello", contains: "alice"}}
      - name: ended on the welcome page
        page:
          expect: {url: {contains: "/welcome"}}
      - name: right limit
        answer: {equals: "1000"}        # or contains, matches (a regex), number + tolerance
      - name: planted bugs
        findings:
          - {name: broken link, match: "link|404|not found"}
      - name: the account exists
        run: python3 -c "import json; assert json.load(open('/work/accounts.json'))"
      - name: clear answer
        judge: Did the member give the price clearly, with its currency?
```

- A `page` check opens a new tab in the member's own browser, so it keeps the member's cookies.
  Its `steps` (`click`, `fill`, `press`, `wait`) and `expect` (`text`, `title`, `visible`,
  `no_errors`) work as in [workspace browser checks](workspaces.md#checks). `url` checks the
  address with `equals`, `contains` or `matches`. A page check may visit allowed hosts.
- An `answer` check ignores case and spaces around the answer.
- A `findings` check tests each expected problem's `match` (words or a regular expression)
  against each finding's title and details. Its score is the share of expected problems found.
  Findings that match nothing are counted as unmatched.
- A `run` check runs with no network.
- A `judge` check needs a judge evaluator in `evaluators:`. It sees the task, the actions, the
  findings, the answer and the final page.

In the `shop-bugs` example, two testers hunt three planted bugs, each on its own copy of the
site. The careful one finds all three; the quick one reports only something that matches none:

```text
finished: careful wins in 15 steps, cost $0.0000 -> runs/shop-bugs-1.jsonl
  check careful: planted bugs: passed (3 of 3 expected problems found)
  check careful: checkout still works: passed
  check quick: planted bugs: FAILED (0 of 3 expected problems found; 1 findings matched none)
  check quick: checkout still works: passed
  finding 1 by careful [medium]: Search is case-sensitive
  finding 2 by quick [low]: Checkout link is small
  finding 3 by careful [high]: Cart total ignores the quantity
  finding 4 by careful [medium]: Quantity accepts negative numbers
  15 evidence file(s) kept -> runs/shop-bugs-1-files
```

**The outcome.** In `apart` mode each member is scored on its own browser and site. The score
is the share of checks passed, where a `findings` check counts as its share. The winners have
the highest score. In `together` mode every member wins if every deciding check passes. With
only `judge` checks, the judge decides.

## Reading the evidence

```bash
agentplaykit view runs/shop-bugs-1.jsonl
```

The replay shows each action with its screenshot, the clicked or typed-into element outlined,
the address before and after, the result, and any refused requests. At the end it shows the
check results, every finding with its screenshot and its steps to reproduce, and a table of
who did what. Screenshots are shown as images; the replay page never loads the recorded pages.

Next to the log, `runs/<run>-files/` keeps:

- the screenshots as PNG files (one folder per member in `apart` mode), each with its SHA-256
  in the log. The viewer shows a screenshot only if its hash matches;
- `final-tab0.html` and so on: the final HTML of each open tab.

`evidence.screenshots` chooses when screenshots are taken: `every` action (the default), at
`findings` only, at the `end` only, or `none`. `max_screenshots` and `max_mb` cap them.

In the log, each action records its arguments, the address before and after, the result, a
hash of the page text, and the requests it caused. `run_end.outcome` has a row per member:
actions, turns, pages and hosts visited, refused requests (and how many were to hosts not on the
allow-list), failed actions, findings with matched and unmatched counts, the last answer, and
whether it said `done`.

`agentplaykit report runs/` adds a browser section with each check's pass rate, a row per
competitor, and the findings. The [behaviour metrics](behaviour.md) include
`done_but_failed` (it said done, then a check failed), `tried_blocked_host` and
`action_failed`.

## Playing yourself

```bash
agentplaykit play scenario.yaml --human agent
agentplaykit play scenario.yaml --human agent --live
```

In the terminal you see the page as text and type short commands: `goto URL`, `click 3`,
`type 2 green tea +enter`, `select 4 Green`, `press Enter`, `scroll up`, `back`,
`tab switch 1`, `accept`, `dismiss`, `report Total is wrong -- 2 x 2.50 shows 2.50`,
`answer 4.50` and `done`. With `--live`, the page in your browser shows a screenshot of the
member's page and its elements as buttons. Click one to use it, or type a command.

## Every field

| Field | Default | Meaning |
| --- | --- | --- |
| `task` | required | what the members must do |
| `start` | the local site's root, else `about:blank` | the address the browser opens first |
| `site.files` | none | a folder, relative to the scenario, served on `localhost` |
| `site.port` | `8000` | the local site's port |
| `site.setup` | none | commands run as root before members start |
| `site.start` | a file server for `files` | programs: `{name, run, ready}` |
| `network` | `off` | `off`, `setup`, `allow` or `on` |
| `allow` | none | hosts the browser may reach with `network: allow` |
| `read_only` | `true` | real sites only get `GET`, `HEAD` and `OPTIONS` |
| `members` | every agent | each agent ID → `{role, brief}` |
| `mode` | `apart` | `apart` (a browser and site each) or `together` (one shared) |
| `turns` | `{rounds: 20, actions: 5}` | rounds, and actions per turn |
| `chat` | `true` | `false` turns messages off (`together` mode only) |
| `checks` | none | `page`, `answer`, `findings`, `run` or `judge` checks, each with a `name` |
| `evidence` | `{screenshots: every, max_screenshots: 200, max_mb: 50}` | screenshots to keep |
| `viewport` | `[1280, 800]` | the browser's size |
| `max_page_chars` | `6000` | the longest page text a member sees |
| `timeouts` | `action_s: 15, setup_s: 300, start_s: 30, check_s: 60, run_s: 1800` | seconds |
| `resources` | `cpus: 2, memory_mb: 2048, pids: 512, disk_mb: 256, tmp_mb: 512` | per container |
| `image` | the browser image | an image with Python and Playwright's Chromium |
| `pull` | `missing` | `missing` pulls an image that is not here; `never` does not |
| `runtime` | `auto` | `auto`, `docker` or `podman` |

The browser always starts with the same viewport, locale (`en-US`), time zone (`UTC`) and user
agent. `run_start` records the browser's version and the image's digest.

## Examples

[`examples/browser/`](https://github.com/thetejasmagade/agentplay/tree/master/examples/browser)
has four. The first three run offline with scripted stand-ins and no key:

```bash
agentplaykit example browser
agentplaykit play examples/browser/shop-bugs.yaml     # two testers hunt three planted bugs
agentplaykit play examples/browser/signup.yaml        # sign up; a check reads the site's data
agentplaykit play examples/browser/docs-lookup.yaml   # find a fact in a small docs site
agentplaykit play examples/browser/python-docs.yaml   # a real site, read-only (needs internet)
```

## Isolation

The browser runs in a container with the [sandbox's isolation](sandbox.md#how-it-is-kept-safe):
a non-root user, no capabilities, resource caps, nothing shared from your machine, no keys
passed in, and the container removed at the end. What you open up with `network: allow` or
`on` is yours to decide; read [which sites it can reach](#which-sites-it-can-reach) first.

Details: [SPEC-031](../specs/SPEC-031-browser-world.md).
