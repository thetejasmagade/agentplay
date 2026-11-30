# AgentPlay

An MIT-licensed Python framework for putting AI agents into worlds, letting them act and talk, and scoring and logging what happens.

**Status:** pre-0.1, foundation (M0). The plan lives in [`specs/`](specs/); the spec is the source of truth.

## Install
Python 3.8 or newer. Plain `pip` works:
```bash
pip install agentplaykit            # once released
pip install -e ".[dev]"             # from a clone, for development
```

## Develop
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```
(`uv` works too: `uv venv && uv pip install -e ".[dev]"`.)

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
