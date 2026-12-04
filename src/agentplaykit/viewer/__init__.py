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
from typing import Any, Dict, List, Optional, Tuple, Union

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


def render(
    title: str,
    blocks: Dict[str, Any],
    *,
    live: bool = False,
    frames: bool = False,
    images: bool = False,
) -> str:
    """Fill the page template. Only the template is scanned for placeholders, so text inside
    the data can never be treated as one."""
    script, style = _asset("viewer.js"), _asset("viewer.css")
    csp = "; ".join(
        [
            "default-src 'none'",
            f"script-src 'sha256-{_sha256(script)}'",
            f"style-src 'sha256-{_sha256(style)}'",
            "connect-src 'self'" if live else "connect-src 'none'",  # VWR-007, VWR-026
            # BRW-020: a browser run's screenshots, embedded as data, never loaded from a site
            "img-src data:" if images else "img-src 'none'",
            # WSP-019: previews of a workspace's HTML outputs, each a file with its own policy
            *(["frame-src 'self' file:"] if frames else []),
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


# ---------------- workspace outputs (SPEC-030 WSP-019) ----------------

PREVIEW_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; media-src data:; form-action 'none'; base-uri 'none'"
)
IMAGES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
TEXT_PREVIEW = 100_000  # characters of a text output shown in the page
FILE_PREVIEW = 2_000_000  # bytes of an HTML or image output made into a preview
_REF = re.compile(
    r"""<(script|link|img)\b([^>]*?)\b(src|href)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))([^>]*)>""",
    re.IGNORECASE,
)


def _kept_outputs(path: Path, events: List[Dict[str, Any]]) -> Dict[str, bytes]:
    """The workspace outputs next to a log whose bytes match the hashes the log recorded."""
    end = events[-1] if events and events[-1].get("type") == "run_end" else {}
    outcome: Dict[str, Any] = end["outcome"] if isinstance(end.get("outcome"), dict) else {}
    if not isinstance(outcome.get("workspace"), dict):
        return {}
    folder = path.with_name(path.stem + "-files")
    kept: Dict[str, bytes] = {}
    for entry in outcome.get("outputs") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            continue
        name = str(entry.get("path") or "")
        if entry.get("member"):
            name = f"{entry['member']}/{name}"
        parts = [x for x in name.split("/") if x]
        if not parts or any(x in (".", "..") for x in parts):
            continue
        file = folder.joinpath(*parts)
        try:
            raw = file.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(raw).hexdigest() == entry["sha256"]:
            kept["/".join(parts)] = raw
    return kept


def _preview_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name.replace("/", "__")) + ".html"


def _inline(name: str, page: str, kept: Dict[str, bytes]) -> str:
    """An HTML output with the scripts, styles and images it names from the other outputs
    inlined, since the preview may load nothing (WSP-019)."""
    base = name.rsplit("/", 1)[0] + "/" if "/" in name else ""

    def other(ref: str) -> Optional[bytes]:
        if "://" in ref or ref.startswith(("//", "data:", "#")):
            return None
        parts: List[str] = []
        for x in (base + ref.split("?")[0].split("#")[0]).split("/"):
            if x in ("", "."):
                continue
            if x == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(x)
        return kept.get("/".join(parts))

    def swap(m: re.Match[str]) -> str:
        tag, attr = m.group(1).lower(), m.group(3).lower()
        ref = m.group(5) or m.group(6) or m.group(7) or ""
        raw = other(ref)
        if raw is None:
            return m.group(0)
        if tag == "script" and attr == "src":
            text = raw.decode("utf-8", "replace").replace("</script", "<\\/script")
            return f"<script{m.group(2)}{m.group(8)}>{text}"  # its </script> follows
        if tag == "link" and "stylesheet" in m.group(0).lower():
            css = raw.decode("utf-8", "replace").replace("</style", "<\\/style")
            return f"<style>{css}</style>"
        if tag == "img" and attr == "src":
            kind = IMAGES.get(Path(ref.split("?")[0]).suffix.lower())
            if kind:
                data = base64.b64encode(raw).decode("ascii")
                return f'<img{m.group(2)}src="data:{kind};base64,{data}"{m.group(8)}>'
        return m.group(0)

    page = _REF.sub(swap, page)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{PREVIEW_CSP}">'
    doctype = re.match(r"\s*<!doctype[^>]*>", page, re.IGNORECASE)
    if doctype:
        return page[: doctype.end()] + meta + page[doctype.end() :]
    return meta + page


def workspace_previews(
    path: Path, events: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """What the page shows of a workspace's outputs, and the preview files to write next to it:
    an HTML or image output opens in an isolated frame with no network; text is shown as text."""
    kept = _kept_outputs(path, events)
    shown: List[Dict[str, Any]] = []
    files: Dict[str, str] = {}
    folder = path.stem + "-preview"
    for name, raw in sorted(kept.items()):
        suffix = Path(name).suffix.lower()
        if suffix in (".html", ".htm") and len(raw) <= FILE_PREVIEW:
            src = f"{folder}/{_preview_name(name)}"
            files[src] = _inline(name, raw.decode("utf-8", "replace"), kept)
            shown.append({"path": name, "kind": "html", "src": src, "bytes": len(raw)})
        elif suffix in IMAGES and len(raw) <= FILE_PREVIEW:
            src = f"{folder}/{_preview_name(name)}"
            data = base64.b64encode(raw).decode("ascii")
            files[src] = (
                f'<!doctype html><meta http-equiv="Content-Security-Policy" '
                f'content="{PREVIEW_CSP}"><img alt="{html.escape(name)}" style="max-width:100%" '
                f'src="data:{IMAGES[suffix]};base64,{data}">'
            )
            shown.append({"path": name, "kind": "image", "src": src, "bytes": len(raw)})
        else:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                shown.append({"path": name, "kind": "binary", "bytes": len(raw)})
                continue
            item: Dict[str, Any] = {"path": name, "kind": "text", "bytes": len(raw)}
            item["text"] = text[:TEXT_PREVIEW]
            if len(text) > TEXT_PREVIEW:
                item["cut"] = True
            shown.append(item)
    return shown, files


SHOTS_LIMIT = 30_000_000  # bytes of screenshots embedded in one replay page (BRW-020)


def browser_shots(path: Path, events: List[Dict[str, Any]]) -> Dict[str, str]:
    """A browser run's screenshots next to the log, as data URIs, when their bytes match the
    hashes the log recorded (BRW-016, BRW-020). The recorded pages themselves are never
    loaded: only these images are shown."""
    end = events[-1] if events and events[-1].get("type") == "run_end" else {}
    outcome: Dict[str, Any] = end["outcome"] if isinstance(end.get("outcome"), dict) else {}
    if not isinstance(outcome.get("browser"), dict):
        return {}
    folder = path.with_name(path.stem + "-files")
    shots: Dict[str, str] = {}
    total = 0
    for entry in outcome.get("outputs") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            continue
        name = str(entry.get("path") or "")
        parts = [x for x in name.split("/") if x]
        if not name.endswith(".png") or not parts or any(x in (".", "..") for x in parts):
            continue
        try:
            raw = folder.joinpath(*parts).read_bytes()
        except OSError:
            continue
        if hashlib.sha256(raw).hexdigest() != entry["sha256"] or total + len(raw) > SHOTS_LIMIT:
            continue
        total += len(raw)
        shots["/".join(parts)] = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    return shots


def build_run_page(log: PathLike) -> str:
    """The run page for one log (VWR-001, VWR-004, VWR-005)."""
    path = Path(log)
    events = read_events(path)
    blocks: Dict[str, Any] = {
        "agentplay-mode": {"live": False},
        "agentplay-log": events,
        "agentplay-evals": _evals(path),
    }
    shown, files = workspace_previews(path, events)
    if shown:
        blocks["agentplay-outputs"] = shown
    shots = browser_shots(path, events)
    if shots:
        blocks["agentplay-shots"] = shots
    return render(_title(events, path), blocks, frames=bool(files), images=bool(shots))


def build_live_page(title: str = "Live run · AgentPlay") -> str:
    """The same run page, empty, for the live server to feed (VWR-020, VWR-026)."""
    return render(
        title,
        {"agentplay-mode": {"live": True}, "agentplay-log": [], "agentplay-evals": []},
        live=True,
        images=True,  # BRW-021: a browser seat's screenshot, sent as data with the turn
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
    target = Path(out) if out else page_path(log)
    path = Path(log)
    _, files = workspace_previews(path, read_events(path))
    for name, text in files.items():  # next to the page, which loads them by relative path
        _write(target.parent / name, text)
    return _write(target, build_run_page(log))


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
