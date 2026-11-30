#!/bin/bash
# Installs dev dependencies in Claude Code on the web sessions only.
# Locally, use the .venv described in CONTRIBUTING.md.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-.}"
python -m pip install -q -e ".[dev]"
pre-commit install || true
