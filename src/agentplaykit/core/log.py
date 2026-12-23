# SPDX-License-Identifier: MIT
"""Run log writer and reader (SPEC-003)."""

from __future__ import annotations

import json
import pkgutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

LOG_VERSION = 1
REDACTED = "[REDACTED]"
PathLike = Union[str, Path]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def redact(value: Any, secrets: Sequence[str]) -> Any:
    """Replace every occurrence of a secret inside strings with [REDACTED] (LOG-016)."""
    if not secrets:
        return value
    if isinstance(value, str):
        for s in secrets:
            value = value.replace(s, REDACTED)
        return value
    if isinstance(value, list):
        return [redact(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: redact(v, secrets) for k, v in value.items()}
    return value


class RunLogWriter:
    """Writes one JSON event per line, flushing each (LOG-001, LOG-002, LOG-015)."""

    def __init__(
        self,
        path: PathLike,
        *,
        secrets: Sequence[str] = (),
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.path = Path(path)
        if self.path.suffix != ".jsonl":  # SEC-011: never overwrite unrelated files
            raise ValueError(f"a log path must end in .jsonl, got {self.path}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("w", encoding="utf-8", newline="\n")
        self._secrets = [s for s in secrets if s]
        self._now = now
        self._seq = 0

    def write(self, type_: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        event: Dict[str, Any] = {"seq": self._seq, "ts": iso(self._now()), "type": type_}
        event.update(fields)
        safe: Dict[str, Any] = redact(event, self._secrets)  # still a dict: redact keeps shapes
        line = json.dumps(safe, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        self._file.write(line + "\n")
        self._file.flush()
        self._seq += 1
        return safe

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> RunLogWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@dataclass
class LogRead:
    events: List[Dict[str, Any]] = field(default_factory=list)
    complete: bool = False


def log_lines(text: str) -> List[str]:
    """Split log text into event lines on \n only (LOG-001).

    str.splitlines() also breaks on U+2028, U+2029, U+0085 and other characters that may appear
    inside JSON strings written with ensure_ascii=False (for example in model output), so it
    must never be used to read a log.
    """
    return [line for line in text.split("\n") if line.strip()]


def read_log(path: PathLike) -> LogRead:
    """Parse a run log. `complete` is False when `run_end` is missing (LOG-003)."""
    events = [json.loads(line) for line in log_lines(Path(path).read_text(encoding="utf-8"))]
    complete = bool(events) and events[-1].get("type") == "run_end"
    return LogRead(events, complete)


def load_schema(name: str) -> Dict[str, Any]:
    """Load a packaged JSON Schema (copies of specs/schemas/)."""
    data = pkgutil.get_data("agentplaykit", f"schemas/{name}")
    if data is None:  # pragma: no cover - only if the package is broken
        raise FileNotFoundError(name)
    schema: Dict[str, Any] = json.loads(data.decode("utf-8"))
    return schema


def validate_log(path: PathLike, schema: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return a list of problems; empty means the log is valid (LOG-003, LOG-004)."""
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema or load_schema("runlog.schema.json"))
    problems: List[str] = []
    log = read_log(path)
    for i, event in enumerate(log.events):
        if event.get("seq") != i:
            problems.append(f"line {i + 1}: seq is {event.get('seq')!r}, expected {i}")
        for err in validator.iter_errors(event):
            problems.append(f"line {i + 1} ({event.get('type')}): {err.message}")
    if not log.events or log.events[0].get("type") != "run_start":
        problems.append("first event must be run_start")
    if not log.complete:
        problems.append("log is incomplete: no run_end event")
    return problems
