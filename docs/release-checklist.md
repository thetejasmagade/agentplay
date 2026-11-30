# Release checklist: v0.1.0

## The plan's "v0.1 is done when" criteria

| Criterion | Proven by |
| --- | --- |
| A new world in under 50 lines and a new agent in under 30, without touching framework code | `examples/guess/guess_world.py` (45 lines) and `bisect_agent.py` (21 lines); test `test_REG_009_example_world_and_agent_are_small_and_run` |
| The same scenario runs with a scripted bot and a real model by changing one line | `test_M4_exit_same_scenario_scripted_or_model_by_one_line` (against a local OpenAI-compatible server); opt-in live tests in `tests/live/` |
| Two agents finish an OX game while chatting; moves, messages and cost are all in the log | `test_M3_exit_ox_chat_is_reproducible`; `examples/ox-chat/scenario.yaml` (usage events carry cost) |
| `pip install` to a finished demo in under 2 minutes with no API key | CI job `e2e` on Linux, macOS and Windows (fails above 120 s); measured locally on Linux: 5 s |

Milestone exits M0 to M5 are covered by the conformance tests named `test_M3_exit_*`,
`test_M4_exit_*`, `test_M5_exit_*` and the golden-log test. Every requirement in `specs/` has
a test or a written reason (`scripts/check_spec_links.py`).

## Before tagging (maintainer)

- [ ] Merge the work into `master` and see CI green on Linux, macOS and Windows, Python 3.8 to 3.13.
- [x] GitHub, Settings, Pages: set the source to **GitHub Actions** (the `Docs` workflow then publishes the site).
- [x] Make `master` the default branch and allow it to deploy to the `github-pages` environment.
- [ ] Custom domain `agentplay.itejas.dev`: DNS `CNAME` record to `thetejasmagade.github.io`, then Settings, Pages, Custom domain, and **Enforce HTTPS** once the certificate is issued.
- [ ] PyPI: add a **trusted publisher** for project `agentplaykit`: owner `thetejasmagade`, repository `agentplay`, workflow `release.yml`, environment `pypi`. No token is stored in the repository.
- [ ] GitHub, Settings, Environments: create `pypi`, allow tags matching `v*` to deploy, and optionally require a reviewer before publishing.
- [ ] Name checks still open from ADR-0001: domain and trademark search for "AgentPlay" / "agentplaykit".
- [x] Add a contact address for the Code of Conduct in `MAINTAINERS.md`.
- [ ] Optional: branch protection on `master` (one approval, required checks) to enforce SPEC-000 PRO-006.
- [x] Set the date of the `0.1.0` section in `CHANGELOG.md`.

## Tag and publish

Either way starts the `Release` workflow. It runs the tests, checks that the tag matches the
package version, builds and checks the wheel and sdist, publishes to PyPI, and creates (or
fills in) the GitHub release with the notes from `CHANGELOG.md`. Every step is safe to re-run.

**From a terminal**

```bash
git checkout master && git pull
git tag -a v0.1.0 -m "AgentPlay v0.1.0"
git push origin v0.1.0
```

**From a browser or the GitHub mobile app**

1. Repository, **Releases**, **Draft a new release**.
2. **Choose a tag**: type `v0.1.0` and pick **Create new tag: v0.1.0 on publish**; target `master`.
3. Title `AgentPlay v0.1.0`; leave the notes empty (the workflow fills them from the changelog).
4. **Publish release**. Creating the tag starts the workflow; it attaches the built files when it finishes.
5. If no `Release` run appears under **Actions** within a minute: **Actions**, **Release**,
   **Run workflow**, set **Use workflow from** to the tag `v0.1.0`, and run it.

## After release

- [ ] `pip install agentplaykit && agentplaykit play` on a clean machine.
- [x] Update the README install line (drop the "from a clone" note).
- [ ] Open the `v0.2` milestone (viewer) from the roadmap.
