# SPDX-License-Identifier: MIT
"""Offline doubles for provider endpoints and SDK clients (ADP-016)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

PROVIDERS = Path(__file__).resolve().parents[1] / "fixtures" / "providers"
Response = Tuple[int, Dict[str, str], Any]


def fixture(name: str) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads((PROVIDERS / name).read_text(encoding="utf-8"))
    return data


class FakeServer:
    """A real HTTP server on localhost. `responses` are served in order (the last repeats)."""

    def __init__(
        self, *responses: Response, handler: Optional[Callable[[Dict[str, Any]], Response]] = None
    ) -> None:
        self.responses: List[Response] = list(responses)
        self.handler = handler
        self.requests: List[Dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"null")
                req = {"path": self.path, "headers": dict(self.headers), "json": body}
                outer.requests.append(req)
                if outer.handler:
                    status, headers, payload = outer.handler(req)
                else:
                    status, headers, payload = outer.responses[
                        min(len(outer.requests), len(outer.responses)) - 1
                    ]
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self) -> FakeServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def ns(value: Any) -> Any:
    """JSON -> attribute objects, like SDK response models."""
    if isinstance(value, dict):  # tool_use "input" stays a dict, as in the SDK
        return SimpleNamespace(**{k: (v if k == "input" else ns(v)) for k, v in value.items()})
    if isinstance(value, list):
        return [ns(v) for v in value]
    return value


class FakeStatusError(Exception):
    """Shaped like the Anthropic SDK's APIStatusError (status_code, response.headers)."""

    def __init__(self, status: int, message: str, headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__(message)
        self.status_code = status
        self.message = message
        self.response = SimpleNamespace(headers=headers or {})


class FakeConnectionError(Exception):
    """Shaped like the Anthropic SDK's APIConnectionError."""


class FakeAnthropicClient:
    """Returns fixtures (or raises errors) in order; records each create() call."""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: List[Dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        result = self.results[min(len(self.calls), len(self.results)) - 1]
        if isinstance(result, Exception):
            raise result
        return ns(result)


def counting_sleep() -> Tuple[List[float], Callable[[float], None]]:
    slept: List[float] = []
    return slept, slept.append


def iter_lines(path: Path) -> Iterator[Dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        yield json.loads(line)
