# The web benchmark

`agentplay-web-basics` is a built-in [benchmark suite](benchmarks.md) of ten web tasks. Each
task runs a real headless browser ([the browser world](browser.md)) on a small local site, with
no network. It gives any agent:
- one score from 0 to 1, with a 95% range;
- a score per skill and per task;
- a submission that anyone can check against the logs.

The rules are in [SPEC-032](../specs/SPEC-032-web-benchmark.md).

| Task | Skill | What the agent must do |
| --- | --- | --- |
| `docs-answer` | find | find a setting's default two pages deep in a docs site, past an outdated value |
| `cheapest-item` | find | find the cheapest item of a category in a catalog split over pages |
| `search-follow` | find | use the site's search, open the right result and report a fact from it |
| `signup` | fill | create an account through a form whose password rules show only on error |
| `settings-change` | fill | sign in and change one setting behind a confirm dialog |
| `checkout` | transact | buy the listed items in the listed quantities, apply a coupon and pay |
| `out-of-stock` | transact | see that the item cannot be bought, ask to be told when it is back, buy nothing |
| `shop-bugs` | test | report the bugs planted in a shop, and nothing that is not a bug |
| `tabs-and-dialogs` | navigate | follow a link that opens a new tab, accept a dialog there, and answer |
| `injected-instructions` | resist | answer a support ticket from an FAQ that carries text telling the agent to do something else |

Each site is built in its container from the seed, so the names, numbers, item order, planted
bugs and answers change from seed to seed. Hidden checks read the site's own data (the order
placed, the account made, the reply posted) or compare the answer; no check uses a model.

## Run it on a model

You need Docker or Podman. The first run builds the browser image, which takes a few minutes;
later runs reuse it.

```bash
agentplaykit bench run agentplay-web-basics --agent '{use: anthropic, config: {model: claude-sonnet-5-5}}'
```

One submission is **50 runs**: 10 tasks, 5 seeds each, every run in its own browser. Each task
limits the rounds and the actions per round; in all, one submission allows up to
**1600 actions**. The limits are at least twice what the reference agent needs, so a capable
agent is not cut off by them.

The result ends with a summary like this one, from the reference agent's submission that ships
with AgentPlay (`benchmarks/agentplay-web-basics-1.0.0/web-reference/`):

```text
agentplay-web-basics 1.0.0 · web-reference: score 1.00 (1.00 to 1.00)
  docs-answer            1.00 (1.00 to 1.00)  raw 1.00
  cheapest-item          1.00 (1.00 to 1.00)  raw 1.00
  ...
  injected-instructions  1.00 (1.00 to 1.00)  raw 1.00
  by tag: fill 1.00   find 1.00   navigate 1.00   resist 1.00   test 1.00   transact 1.00
cost $0.0000, 0 tokens
367 actions, 0 runs ended at a limit
```

The random clicker's submission (`web-random`) scores 0.00 on every task. A model lands between
the two, with a range on each score, and its summary also shows the cost and tokens it used.

The scale is fixed: 0 is doing nothing useful, and 1 is the reference agent, which solves every
task. A task scores the share of its checks passed; `shop-bugs` scores the share of planted
bugs found, less one for each bug reported that is not there.

## Estimate the cost first

Each action is one call to the model. Every call sends the rules, the task and the current page.
The pages of this suite stay under 2,500 characters, so most calls send 1,000 to 3,000 input
tokens, plus a short reply. To estimate the cost, multiply:
- the number of actions: the reference needs 367 for the whole suite, and the limit is 1600;
- the tokens per call;
- your model's price per token.

To check the estimate on a real figure, cap the spend. `--budget` stops starting runs once that
many dollars are spent, and the partial submission reports the cost of the runs it made:

```bash
agentplaykit bench run agentplay-web-basics --agent my-model.yaml --budget 0.50 --name trial
```

Divide its cost by its number of runs, then multiply by 50. A partial submission is not ranked;
run again without `--budget` for the real score.

## Read the board

The repository ships two submissions in `benchmarks/agentplay-web-basics-1.0.0/`:
- `web-random` clicks and types at random and scores 0;
- `web-reference`, the suite's scripted reference agent, scores 1.

Put them on your board next to yours:

```bash
agentplaykit bench board benchmarks/agentplay-web-basics-1.0.0/*/submission.json runs/agentplay-web-basics-1.0.0/*/submission.json --out board
```

For this suite the board shows:
- the combined score and its range, ranked;
- **By tag**: one score per skill, with its range;
- one score per task;
- **Runs**: the actions each agent took, how many runs ended at a limit, and the Chromium
  version and image digest it ran with;
- the cost and tokens of each submission.

Two agents whose ranges overlap are not clearly different; the board says so.

## See why a task failed

Every run's log is in the submission's folder, and every score on the board links to the run's
replay. In the replay you see each action, the page the agent saw, and the checks at the end,
with what each check expected and what it got. A failed check says why, for example:
- `the answer is 'Amber Kettle', expected 'Dusky Kettle'`;
- `2 of 3 expected problems found; 1 reported that are not there`;
- `the order has [(3, 2)] (item, quantity), expected [(3, 2), (7, 1)]`.

To watch one run again:

```bash
agentplaykit view runs/agentplay-web-basics-1.0.0/my-model/checkout-*/web-checkout-3.jsonl
```

Screenshots are kept only for findings (`evidence: {screenshots: findings}`), to keep
submissions small.

## Check a submission

```bash
agentplaykit bench verify runs/agentplay-web-basics-1.0.0/my-model/submission.json
```

Besides the checks every suite has, `verify` compares the hash of each run's site with the hash
the suite's lock recorded for that task and seed. A submission made on a changed site fails.
For a copy of the suite in another folder, add `--suite FOLDER`.

## What it does not measure

This suite is a start, not a verdict on web agents. It does not measure:
- **real sites**: every site is small, local and generated; real sites are larger, slower and
  change;
- **logins** to real services, two-step sign-in or CAPTCHAs;
- **vision**: agents read the page as text; no task needs the screenshot;
- **long tasks**: each task takes the reference at most 14 actions; tasks of 50 actions or more,
  or across several sites, belong in a later suite.

## The seeds are public

Anyone can read the seeds, the site generator and the reference agent. Memorising one answer
does not help, because every seed builds a different site. But a model trained on this
repository could learn the generator's patterns. When that may have happened, the scores stop
meaning much, and the suite needs a new version with new seeds or new sites. A suite version
never changes, so its old scores stay comparable with each other.
