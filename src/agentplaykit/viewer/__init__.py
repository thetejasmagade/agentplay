# SPDX-License-Identifier: MIT
"""The viewer (SPEC-012): turn run logs and summaries into self-contained HTML pages.

Pages are built only from the log (and its `.eval.json`), embed everything inline, treat log
content as text, and are byte-identical for the same input. See ADR-0007.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import pkgutil
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from agentplaykit.core import eval_path

PathLike = Union[str, Path]
_PLACEHOLDER = re.compile(r"\{\{([A-Z]+)\}\}")
_SAFE_PAGE = re.compile(r"[A-Za-z0-9_.-]+\.html")
FIX_LOG = "give the .jsonl log that `agentplaykit play` wrote, or a -summary.json file"


class ViewerError(ValueError):
    """A user-facing problem, printed as `error: <what> (<file>) -> <fix>` (CLI-007)."""

    def __init__(self, file: PathLike, what: str, fix: str = FIX_LOG) -> None:
        super().__init__(f"error: {what} ({file}) -> {fix} [config.invalid]")
        self.file, self.what, self.fix = str(file), what, fix


def _asset(name: str) -> str:
    raw = pkgutil.get_data("agentplaykit.viewer", f"assets/{name}")
    if raw is None:  # pragma: no cover - only if the package is broken
        raise FileNotFoundError(name)
    return raw.decode("utf-8")


def _embed(value: Any) -> str:
    """JSON that cannot end its <script> element or be read as HTML (VWR-006)."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for raw, escaped in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        (" ", "\\u2028"),
        (" ", "\\u2029"),
    ):
        text = text.replace(raw, escaped)
    return text


def _sha256(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def render(title: str, blocks: Dict[str, Any], *, live: bool = False) -> str:
    """Fill the page template. Only the template is scanned for placeholders, so text inside
    the data can never be treated as one."""
    script, style = _asset("viewer.js"), _asset("viewer.css")
    csp = "; ".join(
        [
            "default-src 'none'",
            f"script-src 'sha256-{_sha256(script)}'",
            f"style-src 'sha256-{_sha256(style)}'",
            "connect-src 'self'" if live else "connect-src 'none'",  # VWR-007, VWR-026
            "img-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
        ]
    )
    data = "\n".join(
        f'<script type="application/json" id="{name}">{_embed(value)}</script>'
        for name, value in blocks.items()
    )
    values = {
        "CSP": csp,
        "TITLE": html.escape(title),
        "STYLE": style,
        "SCRIPT": script,
        "DATA": data,
    }
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], _asset("viewer.html"))


# ---------------- run pages ----------------


def read_events(path: PathLike) -> List[Dict[str, Any]]:
    """The events of a run log, or a ViewerError saying why it is not one (VWR-003)."""
    p = Path(path)
    if not p.is_file():
        raise ViewerError(path, "file not found", "check the path")
    events: List[Dict[str, Any]] = []
    for number, line in enumerate(p.read_text(encoding="utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raise ViewerError(path, f"not a run log: line {number} is not JSON") from None
        if not isinstance(event, dict) or "type" not in event:
            raise ViewerError(path, f"not a run log: line {number} is not a log event")
        events.append(event)
    if not events or events[0].get("type") != "run_start":
        raise ViewerError(path, "not a run log: it does not start with a run_start event")
    return events


def _evals(log: Path) -> List[Any]:
    path = eval_path(log)
    if not path.is_file():
        return []
    try:
        results = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    except (ValueError, AttributeError):
        return []
    return results if isinstance(results, list) else []


def _title(events: List[Dict[str, Any]], log: Path) -> str:
    world = (events[0].get("world") or {}).get("name") if events else None
    return f"{world or 'run'} · {log.name} · AgentPlay"


def build_run_page(log: PathLike) -> str:
    """The run page for one log (VWR-001, VWR-004, VWR-005)."""
    path = Path(log)
    events = read_events(path)
    return render(
        _title(events, path),
        {
            "agentplay-mode": {"live": False},
            "agentplay-log": events,
            "agentplay-evals": _evals(path),
        },
    )


def build_live_page(title: str = "Live run · AgentPlay") -> str:
    """The same run page, empty, for the live server to feed (VWR-020, VWR-026)."""
    return render(
        title,
        {"agentplay-mode": {"live": True}, "agentplay-log": [], "agentplay-evals": []},
        live=True,
    )


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def page_path(log: PathLike) -> Path:
    """Where a log's run page goes by default: next to it, `<log>.html`."""
    p = Path(log)
    return p.with_name(
        (p.name[: -len(".jsonl")] if p.name.endswith(".jsonl") else p.name) + ".html"
    )


def write_run_page(log: PathLike, out: Optional[PathLike] = None) -> Path:
    return _write(Path(out) if out else page_path(log), build_run_page(log))


# ---------------- summary pages ----------------


def read_summary(path: PathLike) -> Dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise ViewerError(path, "file not found", "check the path")
    try:
        summary = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        raise ViewerError(path, "not a run log or summary: it is not valid JSON") from None
    if (
        not isinstance(summary, dict)
        or not isinstance(summary.get("rows"), list)
        or "scenario" not in summary
    ):
        raise ViewerError(path, "not a run log or summary: it has no scenario and runs")
    return summary


def _row_log(summary_path: Path, logged: Any) -> Optional[Path]:
    """Find a summary row's log: as recorded, or next to the summary."""
    if not isinstance(logged, str) or not logged:
        return None
    for candidate in (Path(logged), summary_path.parent / Path(logged).name):
        if candidate.is_file():
            return candidate
    return None


def _with_pages(summary_path: Path, summary: Dict[str, Any]) -> Dict[str, Any]:
    rows = []
    for row in summary["rows"]:
        row = dict(row) if isinstance(row, dict) else {}
        log = _row_log(summary_path, row.get("log"))
        page = page_path(log).name if log else None
        row["page"] = page if page and _SAFE_PAGE.fullmatch(page) else None
        rows.append(row)
    return {**summary, "rows": rows}


def build_summary_page(summary: PathLike) -> str:
    """The summary page; rows link to run pages next to it (VWR-002, VWR-014)."""
    path = Path(summary)
    data = _with_pages(path, read_summary(path))
    return render(
        f"{data.get('scenario', 'summary')} · summary · AgentPlay", {"agentplay-summary": data}
    )


def write_summary_pages(summary: PathLike, out: Optional[PathLike] = None) -> Path:
    """Write the summary page and a run page for every run whose log exists."""
    path = Path(summary)
    target = (
        Path(out)
        if out
        else path.with_name(
            (path.name[: -len(".json")] if path.name.endswith(".json") else path.name) + ".html"
        )
    )
    data = _with_pages(path, read_summary(path))
    for row in data["rows"]:
        log = _row_log(path, row.get("log"))
        if log and row["page"]:
            write_run_page(log, target.parent / row["page"])
    return _write(target, build_summary_page(path))


def build_report_page(report: Dict[str, Any]) -> str:
    """The report page for report.json data (SPEC-013 RPT-018); same page rules as SPEC-012."""
    worlds = ", ".join(w["world"]["name"] for w in report.get("worlds", [])) or "runs"
    return render(f"{worlds} · report · AgentPlay", {"agentplay-report": report})


def is_summary(path: PathLike) -> bool:
    return Path(path).suffix == ".json"


__all__ = [
    "ViewerError",
    "build_live_page",
    "build_report_page",
    "build_run_page",
    "build_summary_page",
    "is_summary",
    "page_path",
    "read_events",
    "read_summary",
    "render",
    "write_run_page",
    "write_summary_pages",
]
