# Security and isolation

AgentPlay runs code you chose (worlds, agents, evaluators) and text you did not choose (whatever
models reply). This page explains what it trusts, what it does not, and how it keeps each part
apart.

## What is trusted

**Your code is trusted.** A world, agent, evaluator or wrapper in a `.py` file, a package, or
an `agentplaykit.yaml` entry is Python that runs with your permissions. AgentPlay prints a
one-line notice the first time it runs code from a file:

```text
note: running code from .../examples/treasure/treasure_world.py; it runs with your permissions
```

`agentplaykit check` never imports anything, so it is safe to run on a scenario someone sent
you. Read a downloaded scenario's `.py` files before you `play` it.

**Model output is untrusted.** A model's move is checked by the world. Its messages and
reasoning are text that may try to mislead other agents, or a judge. AgentPlay records that
text, because it is part of what you are measuring, but never runs it:
- the replay page and reports insert it as plain text, and their pages load nothing from the
  network;
- a judge is told that the transcript is data, and to ignore any instructions in it. Treat
  judge scores as advice.

## API keys

- Keys come only from environment variables, named with `api_key_env`. `check` refuses a
  scenario with an `api_key`, `token`, `secret` or `password` field.
- Logs, `.eval.json` files, summaries and error messages are scrubbed of every known key.
  `doctor` prints the names of key variables, never their values.
- A key is never sent over plain `http://` to another machine unless the agent sets
  `allow_insecure_http: true`.
- A request that carries a key never follows a redirect, so a key cannot be passed on to a host
  you did not name.
- Agent programs (`command`, `mcp`) start with a minimal environment, without your keys.
  `pass_env` forwards the variables you choose.
- A world over HTTP gets the seed, its config, the agent IDs and their moves, and nothing else:
  no keys, no agent settings, no messages. By default it must run on your own machine; another
  host needs `allow_remote: true`.

Scrubbing matches each key exactly. A key that something splits or encodes before it reaches a
log is not caught.

## Containers

Sandbox tasks, workspaces, browser tasks and served models run in Docker or Podman containers:

| | Network | User | Your files |
| --- | --- | --- | --- |
| [Sandbox task](guides/sandbox.md#how-it-is-kept-safe) | none | ordinary user, no capabilities | none shared; task files copied in |
| [Workspace](guides/workspaces.md#isolation) | none, unless `network: setup` or `on` | ordinary user, unless `root: true` | none shared |
| [Browser task](guides/browser.md#isolation) | the local site, plus the hosts you allow | ordinary user, no capabilities | none shared |
| [Served model](guides/model-containers.md#how-it-is-built) | none once the model is ready; reached on `127.0.0.1` only | not privileged | none mounted |

Every container also has caps on CPU, memory, processes, disk and time; none gets your keys,
and each is removed when the run ends. Checks run in a fresh container that the agent never
saw, so an agent cannot read or change them. `agentplaykit sandbox prune` and
`model prune` remove anything a crash left behind, and touch only containers AgentPlay labelled.

Two choices open a container up, and `play` says so before the run starts:
- `network: on` lets agents reach any site your computer can;
- `root: true` lets agents change anything inside the container.

**A container is a strong barrier, but not a perfect one.** It shares your computer's kernel. It
stops mistakes and ordinary misbehaviour. For agents that nobody trusts at all, run AgentPlay
inside a virtual machine.

## Real sites

A browser task can reach real sites, only those you list in `allow` and read-only by default:
requests other than `GET`, `HEAD` and `OPTIONS` are refused, and so are downloads. The list is
enforced by a proxy outside the browser, so a page cannot get around it.

The list decides which sites the browser can reach, not what they send back. **An allowed site
can show an agent anything**: text written to mislead it, or pages that change between runs.
**It can also read what an agent types into it.** Allow only sites you would let a stranger use
with your agent watching.

## Local model weights

The `transformers` agent loads weights in the safetensors format only, and runs no code from a
model's repository. `allow_pickle: true` and `trust_remote_code: true` turn this off for one
model, with a notice.

## Watching live

`--live` starts a small read-only server on `127.0.0.1` only, behind a random key in the
address, which stops when the run ends. A page you play in gets only what your seat may see.

## Reporting a problem

Report a vulnerability privately, through
[GitHub security advisories](https://github.com/thetejasmagade/agentplay/security/advisories/new),
as `SECURITY.md` asks.

Details: [SPEC-011](specs/SPEC-011-security.md), and the [v0.1 security review](security-review.md)
that led to most of these rules.
