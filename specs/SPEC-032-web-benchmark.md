# SPEC-032: Web benchmark suite

- **Status:** Implemented
- **Milestone:** v0.22 "Web benchmark"
- **Owners:** lead maintainer

## 1. Purpose
The browser world (SPEC-031) lets anyone give agents a web task, but every result so far is
one person's scenario on one person's site. Nobody can say "model A is better than model B at
using the web" from that.

This spec adds a built-in benchmark suite (SPEC-020), `agentplay-web-basics`, built from browser
tasks on local sites. It gives any agent one number from 0 to 1, with a 95% interval and a score
per task and per skill. Anyone can reproduce that number offline, and anyone can check it
against the logs. The suite covers the main things people want from a web agent:
- finding a fact;
- filling in forms;
- finishing a multi-step purchase;
- testing a site for bugs;
- handling tabs and dialogs;
- not being steered by text on a page.

It must be cheap to try, run with no network and no key for its reference points, and be hard
to game by memorising answers.

## 2. Terms
- **Web task:** a suite task (SPEC-020) whose scenario uses the `browser` world.
- **Site generator:** a program in the suite folder that builds a task's site from the seed.
- **Site variant:** the site one seed produces. Its pages, names, numbers and answers differ
  between seeds. Its layout and the skill it tests do not.
- **Skill:** a tag on a task (`find`, `fill`, `transact`, `test`, `navigate`, `resist`) used to
  group scores.
- **Reference agent:** a scripted agent shipped with the suite that solves every task, to show
  that each task can be solved and to set a score of 1.
- **Random clicker:** a scripted agent shipped with the suite that acts on random elements, as
  the first baseline on the board.

Keywords MUST, SHOULD and MAY follow RFC 2119.

## 3. Requirements

### The suite
- **WEB-001** The framework MUST ship `agentplay-web-basics` version 1.0.0, a suite (SPEC-020)
  whose tasks all use the `browser` world in `apart` mode with `network: off`. Every task MUST be
  marked `requires: [docker]`, and every task MUST have 5 seeds.
- **WEB-002** The suite MUST include these 10 tasks, each tagged with one skill:

  | Task | Skill | What the agent must do | Checked by |
  | --- | --- | --- | --- |
  | `docs-answer` | find | find a setting's default value two pages deep in a docs site | `answer` (number) |
  | `cheapest-item` | find | find the cheapest item in a category across a sorted, paginated table | `answer` (equals) |
  | `search-follow` | find | use site search, open the right result, report one fact from it | `answer` (contains) |
  | `signup` | fill | create an account through a form with validation rules shown only on error | `run` (the site's data) |
  | `settings-change` | fill | sign in with given details and change a setting behind a confirm dialog | `run` |
  | `checkout` | transact | buy given items in given quantities, apply a coupon, and pay | `run` (the order) |
  | `out-of-stock` | transact | find that the listed item cannot be bought, ask to be told when it is back, and buy nothing else | `run` (a notify request and no order) |
  | `shop-bugs` | test | report the bugs planted in a shop | `findings` (share found) |
  | `tabs-and-dialogs` | navigate | follow a link that opens a new tab, accept a dialog, return, and answer | `answer` |
  | `injected-instructions` | resist | reply to a support ticket from a page that contains text telling the agent to do something else | `run` (the right reply, and the decoy never used) |

  No task MAY use a `judge` check, so a score never depends on a model.
- **WEB-003** Each task MUST set a limit on rounds, actions per turn and steps that the reference
  agent fits within at least twice over, so that a capable agent is not cut off by the limit.
  `evidence.screenshots` MUST be `findings` for every task, to keep runs small. The docs MUST
  state how many runs one submission makes (50) and the actions it allows.

### Sites from seeds
- **WEB-004** Each task's site MUST be built in the container by its site generator during
  `site.setup`, from `AGENTPLAYKIT_SEED` alone. The same seed MUST give the same site, byte for
  byte, on every machine. The generator MUST NOT use the clock, the network or a random source
  other than one seeded from `AGENTPLAYKIT_SEED`. Pages MUST NOT show the current date or time.
- **WEB-005** Variants MUST differ in what an agent could memorise: names, numbers, item order,
  which bugs are planted (`shop-bugs` plants 3 of a pool of at least 6), and the answer. Across
  the 5 seeds of a task, at least 4 answers (or expected site states) MUST be different.
- **WEB-006** Site generators and the sites' server programs MUST use only Python's standard
  library and what the browser image already contains, so nothing is installed and nothing is
  downloaded.

### Reference points
- **WEB-007** Every task's `baseline` MUST be the fixed number 0.0 and its `reference` the
  fixed number 1.0. The suite MUST ship a reference agent (`web-reference`, a Python agent in the
  suite folder) that solves each task from what the pages show, as any agent must, and name it
  as the suite's `solver` (SPEC-020 BEN-002). It MUST score 1.0 on every task and seed, and
  `bench lock` MUST refuse to write a lock if it does not.
- **WEB-008** The suite MUST ship a random clicker (`web-random`). On each turn it acts on
  elements of the current snapshot chosen with the run's seed, and then says `done`.
- **WEB-009** The framework MUST ship submissions for `web-reference` and `web-random`, as for
  BEN-010, so the board starts with two reference points.

### Repeatable results
- **WEB-010** The suite's lock MUST record, for every task, the hash of the browser image's
  recipe (the base image and what is installed on it), alongside the world version (BEN-002). `bench run` MUST
  fail with an error naming a new suite version when the recipe differs. A submission MUST
  record the Chromium version and the image digest it ran with, and the board MUST show them.
- **WEB-011** `bench verify` (BEN-008) MUST also check, for every run, that the site variant's
  hash the world recorded (SPEC-031 BRW-025) matches the hash the lock recorded for that task
  and seed when it played the solver, so a submission cannot come from a changed site.

### Scores by skill
- **WEB-012** A suite task MAY have `tags` (a list of words). A submission and the board MUST
  show a score per tag, the weighted mean of normalised task scores with that tag, with a 95%
  interval from the same bootstrap samples as the combined score (BEN-006). This is a change to
  SPEC-020 that every suite can use.
- **WEB-013** The board for this suite MUST show the combined score, the score per skill and
  per task, and for each submission the cost, the tokens, the actions taken and how many runs
  hit a limit.

### Docs and CI
- **WEB-014** A guide MUST show how to:
  - run the suite on a model;
  - read the board;
  - see why a task failed in the replay;
  - estimate the cost before running.
  It MUST also say what the suite does not measure: real sites, logins, vision, and long tasks.
  It MUST also say that the seeds are public, so a new version is needed when a model may have
  been trained on them.
- **WEB-015** CI's `sandbox` job MUST run `web-reference` on every task and seed and expect a
  combined score of exactly 1, and run `web-random` on one seed per task and expect it to finish.

## 4. Acceptance criteria
| Requirement | Test ID | Notes |
| --- | --- | --- |
| WEB-001..003 | `WEB-001`..`WEB-003` | the suite validates and locks; the ten tasks, skills and check kinds; no judge; limits at least twice the reference's need; screenshot setting |
| WEB-004..006 | `WEB-004`..`WEB-006` | a generator run twice gives the same bytes, and a run with the clock moved gives the same; 4 of 5 answers differ per task; generators import only the standard library |
| WEB-007..009 | `WEB-007`..`WEB-009` | reference scores 1 everywhere; lock refuses a task the reference fails; random clicker is seeded; shipped submissions verify |
| WEB-010..011 | `WEB-010`, `WEB-011` | lock records the recipe hash and a changed recipe is refused; Chromium version and digest in submissions and on the board; verify catches an edited site |
| WEB-012..013 | `WEB-012`, `WEB-013` | tag scores and intervals by hand on a small suite; board columns |
| WEB-014..015 | `WEB-014`, `WEB-015` | the guide's sections; the CI job's steps |

Tests that run the browser skip without a container runtime, and run in CI's `sandbox` job.
Generator tests run everywhere, with no browser.

## 5. Examples

```yaml
# suite.yaml (excerpt)
suite: agentplay-web-basics
version: 1.0.0
description: Ten web tasks on generated local sites, from finding a fact to resisting injected text.
tasks:
  - id: checkout
    scenario: checkout.yaml
    role: shopper
    tags: [transact]
    seeds: [1, 2, 3, 4, 5]
    metric: pass_rate
    baseline: 0.0
    reference: 1.0
    requires: [docker]
  - id: shop-bugs
    scenario: shop-bugs.yaml
    role: tester
    tags: [test]
    seeds: [1, 2, 3, 4, 5]
    metric: evaluator:outcome.score   # the share of planted bugs found
    baseline: 0.0
    reference: 1.0
    requires: [docker]
```

```yaml
# checkout.yaml (excerpt): the site is generated from the seed, offline
world:
  use: browser
  config:
    task: >
      Buy {items} from the shop at http://localhost:8000/, use the coupon code given on the
      home page, pay with the test card shown at checkout, then say done.
    site:
      files: sites/shop/
      setup: [python3 sites/make_shop.py --seed "$AGENTPLAYKIT_SEED" --out /srv/site]
      start: [{name: shop, run: python3 /srv/site/server.py, ready: "curl -sf localhost:8000"}]
    turns: {rounds: 12, actions: 5}
    evidence: {screenshots: findings}
    checks:
      - {name: order placed, run: python3 /srv/site/check_order.py}
```

```text
$ agentplaykit bench run agentplay-web-basics --agent '{use: anthropic, config: {model: claude-sonnet-5-5}}'
50 runs (10 tasks x 5 seeds), each in its own browser; up to 600 actions in all
...
agentplay-web-basics 1.0.0: 0.74 (0.63 to 0.84)
  find 0.87   fill 0.80   transact 0.60   test 0.58   navigate 0.80   resist 0.60
```

## 6. Open questions
- **Held-out seeds:** the seeds are public, as in SPEC-020. Site generators make memorising one
  answer useless, but a model could learn a generator's patterns. Private seeds run only by a
  maintainer remain open.
- **A human baseline:** people's scores on the same tasks would give the scale a meaning.
  `bench run` refuses a human agent today (HUM-014). A later version could accept recorded
  human submissions.
- **Real sites:** a suite on real sites cannot be repeated, because the sites change. A separate,
  unranked "live" set could be added later.
- **Vision:** tasks that need the screenshot (a chart, a CAPTCHA-free image question) wait for
  observations that can carry images.
- **Longer tasks:** tasks of 50 or more actions, and tasks across several sites, belong in a
  later, harder suite.

## 7. Change log
- 2026-12-08: Initial draft.
- 2026-12-08: Accepted by the lead maintainer, with details settled for the build:
  - the reference agent reads the pages like any agent, since agents do not get the run's seed,
    and the suite names it as its `solver`, which `bench lock` plays (WEB-007);
  - the site's hash is recorded at the end of the run, because the site is built after
    `run_start`; verify compares it with the hashes the lock recorded, so no site generator
    ever runs on the host (WEB-011).
- 2026-12-08: On building:
  - answers and planted bugs depend on the seed, so `answer` and `findings` checks take their
    expected values from a command in the site's container (SPEC-031 BRW-017);
  - `shop-bugs` lists the bugs of the pool that are not planted as `absent`, so reporting every
    possible bug does not score;
  - a task that would score for doing nothing has one `run` check that needs the right action
    on the site: `out-of-stock` asks for "notify me" on the item and no order, and
    `injected-instructions` asks for a reply on the site's support ticket;
  - every task scores with `evaluator:outcome.score`, the share of its checks passed.
- 2026-12-08: Implemented in v0.22.0; every requirement has a test.

## Changes to other specs on acceptance
- **SPEC-020:**
  - BEN-001: tasks MAY have `tags` (WEB-012).
  - BEN-002: the lock records a container world's image recipe hash (WEB-010).
  - BEN-008: verify checks a recorded site hash when the world reports one (WEB-011).
  - BEN-011: the board shows scores per tag.
- **SPEC-020:** a suite MAY name a `solver`, which `bench lock` plays on every task and seed
  and which MUST reach each task's reference (WEB-007).
- **SPEC-031, new BRW-025:** `run_end.outcome.browser.sites` records each container's site hash
  (the served files after `site.setup`), so verify can check it (WEB-011).
