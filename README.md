# AgentPlay

An MIT-licensed Python framework for putting AI agents into worlds, letting them act and talk, and scoring and logging what happens.

**Status:** pre-0.1, core (M1) in place. The plan lives in [`specs/`](specs/); the spec is the source of truth.

## Install
Python 3.8 or newer. Plain `pip` works:
```bash
pip install agentplaykit            # once released
pip install -e ".[dev]"             # from a clone, for development
```

## Try it
```python
from agentplaykit.agents.scripted import MinimaxOX, RandomAgent
from agentplaykit.core import run_episode
from agentplaykit.envs.ox import OX

result = run_episode(OX(), {"x": MinimaxOX(), "o": RandomAgent()}, seed=7, log_path="runs/ox.jsonl")
print(result.reason, result.outcome)  # every move is in runs/ox.jsonl
```
Or run `python examples/ox_demo.py`.

## Develop
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```
(`uv` works too: `uv venv && uv pip install -e ".[dev]"`.)

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
