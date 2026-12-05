# Browser examples

Agents use a real headless browser on a task; checks they never see decide the result
([SPEC-031](../../specs/SPEC-031-browser-world.md), guide:
[docs/guides/browser.md](../../docs/guides/browser.md)). Each needs Docker or Podman, and runs
with scripted stand-ins and no key:

```bash
agentplaykit play examples/browser/shop-bugs.yaml     # two testers hunt three planted bugs
agentplaykit play examples/browser/signup.yaml        # sign up; a check reads the site's own data
agentplaykit play examples/browser/docs-lookup.yaml   # find a fact in a small docs site
agentplaykit view runs/shop-bugs-1.jsonl              # every action with its screenshot
```

`python-docs.yaml` uses a real site, read only and limited to `docs.python.org`; it needs the
internet, so CI does not run it.

Put models in place of the scripted agents to see which one finds more bugs or gets the facts
right.
