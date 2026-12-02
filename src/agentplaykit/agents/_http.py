# SPDX-License-Identifier: MIT
"""HTTP and retry helpers for the adapters (ADP-012). Standard library only."""

from __future__ import annotations

import contextlib
import http.client
import json
import random
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from agentplaykit.core import ProviderError
from agentplaykit.core.errors import CATALOG, clean, status_code

Transport = Callable[[str, Dict[str, str], bytes, float], Tuple[int, Dict[str, str], bytes]]
RETRYABLE_STATUS = {408, 409, 425, 429}


@dataclass
class Failure:
    retryable: bool
    message: str
    retry_after: Optional[float] = None
    code: str = "provider.unavailable"  # SPEC-023 ERR-006
    fix: Optional[str] = None


def scrub(text: str, secrets: Sequence[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "[REDACTED]")
    return text


def retry_after(headers: Any) -> Optional[float]:
    """Seconds from a Retry-After header (case-insensitive), if it is a number."""
    items = headers.items() if isinstance(headers, Mapping) or hasattr(headers, "items") else []
    for key, value in items:
        if str(key).lower() == "retry-after":
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return None
    return None


def call_with_retries(
    fn: Callable[[], Any],
    classify: Callable[[BaseException], Optional[Failure]],
    *,
    retries: int,
    sleep: Callable[[float], None],
) -> Tuple[Any, List[Dict[str, Any]]]:
    """Run `fn`, retrying retryable failures with backoff and jitter; honors Retry-After.

    Returns (result, history) where history lists the failed attempts (AGT-015).
    Raises ProviderError when attempts run out or the failure is not retryable.
    """
    history: List[Dict[str, Any]] = []
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn(), history
        except Exception as exc:
            failure = classify(exc)
            if failure is None:
                raise
            if not failure.retryable or attempt > retries:
                raise ProviderError(
                    failure.message,
                    retryable=failure.retryable,
                    attempt=attempt,
                    code=failure.code,
                    fix=failure.fix,
                ) from exc
            history.append(
                {
                    "attempt": attempt,
                    "message": failure.message,
                    "code": failure.code,
                    "fix": failure.fix or "",
                }
            )
            delay = failure.retry_after
            if delay is None:
                delay = 2.0 ** (attempt - 1) + random.uniform(0, 0.5)  # 1, 2, 4, 8, 16 s
            sleep(min(delay, 60.0))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: a key must only go to the host the user named (SEC-008)."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(
    url: str, headers: Dict[str, str], body: bytes, timeout: float
) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers or {}), err.read()


class _StatusError(Exception):
    def __init__(self, status: int, headers: Dict[str, str], body: bytes) -> None:
        super().__init__(status)
        self.status, self.headers, self.body = status, headers, body


class _NotJsonError(Exception):
    pass


def _message(err: Any) -> str:
    """The human message inside one provider error object, keeping useful details."""
    if isinstance(err, str):
        return err
    if not isinstance(err, dict):
        return json.dumps(err, ensure_ascii=False)
    inner = err.get("error", err)
    if isinstance(inner, str):
        return inner
    if not isinstance(inner, dict):
        return json.dumps(inner, ensure_ascii=False)
    message = str(inner.get("message") or inner.get("type") or inner.get("status") or "")
    meta = inner.get("metadata")
    if isinstance(meta, dict):  # OpenRouter: the upstream provider and its own message
        provider = meta.get("provider_name")
        raw = meta.get("raw")
        if isinstance(raw, str):
            with contextlib.suppress(ValueError):
                raw = _message(json.loads(raw))
        detail = clean(raw, 200) if isinstance(raw, str) and raw.strip() else ""
        if provider and detail:
            message = f"{message} ({provider}: {detail})"
        elif provider:
            message = f"{message} ({provider})"
        elif detail:
            message = f"{message} ({detail})"
    kind = inner.get("type")
    if isinstance(kind, str) and kind.endswith("_error") and kind not in message:
        message = f"{message} ({kind})"  # Anthropic: rate_limit_error, overloaded_error, ...
    return message or json.dumps(inner, ensure_ascii=False)


def error_text(body: bytes) -> str:
    """The provider's own error message as one clean line, whatever its shape (ERR-005):
    an object with an `error` object or string, a list of them (Gemini), OpenRouter's nested
    metadata, Anthropic's error types, plain text or an HTML page."""
    text = body.decode("utf-8", "replace").strip()
    if not text:
        return "(empty body)"
    try:
        data = json.loads(text)
    except ValueError:
        if "<" in text and ">" in text:  # an HTML error page: keep its title or text
            title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
            text = title.group(1) if title else re.sub(r"<[^>]+>", " ", text)
        return clean(text)
    if isinstance(data, list):
        return clean("; ".join(_message(item) for item in data[:3]))
    return clean(_message(data))


def provider_fix(code: str, server: str, payload: Any) -> str:
    """A concrete fix for a provider code (ERR-007)."""
    model = payload.get("model") if isinstance(payload, dict) else None
    if code == "provider.model_not_found":
        named = f' "{model}"' if model else ""
        return (
            f"the model{named} is not available to your key: copy an id from the service's "
            f"model list (for OpenAI-compatible services: GET {server}/models)"
        )
    if code == "provider.rate_limited" and isinstance(model, str) and model.endswith(":free"):
        return (
            "free models have tight rate limits: wait a minute, pick another :free model, "
            "or add credits to raise the free limits"
        )
    return CATALOG[code].fix


def post_json(
    url: str,
    payload: Any,
    *,
    headers: Dict[str, str],
    timeout: float,
    retries: int,
    sleep: Callable[[float], None],
    transport: Transport,
    secrets: Sequence[str] = (),
    server: Optional[str] = None,
    down_hint: Optional[str] = None,
    status_hint: Optional[Callable[[int, str], Optional[str]]] = None,
) -> Tuple[Any, List[Dict[str, Any]]]:
    """POST JSON and return (parsed JSON, retry history).

    `server` names the base URL in hints; `down_hint` is the fix shown when the server cannot be
    reached (connection refused or host not found), replacing the generic one. Timeouts keep
    their own message. `status_hint(status, error text)` may add a service-specific fix to an
    HTTP error.
    """
    body = json.dumps(payload).encode("utf-8")
    all_headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    where = server or url

    def once() -> Any:
        status, resp_headers, raw = transport(url, all_headers, body, timeout)
        if not 200 <= status < 300:
            raise _StatusError(status, resp_headers, raw)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise _NotJsonError(raw[:200].decode("utf-8", "replace")) from exc

    def classify(exc: BaseException) -> Optional[Failure]:
        if isinstance(exc, _StatusError) and 300 <= exc.status < 400:
            location = next((v for k, v in exc.headers.items() if k.lower() == "location"), "?")
            return Failure(
                False,
                f"{exc.status} redirect from {url} to {location}; redirects are not followed so "
                "keys are never sent to another host (set the URL to the final address)",
            )
        if isinstance(exc, _StatusError):
            text = error_text(exc.body)
            message = f"{exc.status} from {url}: {text}"
            code = status_code(exc.status, text)
            fix = provider_fix(code, where, payload)
            hint = status_hint(exc.status, text) if status_hint else None
            if hint:
                message += f" -> {hint}"
                fix = hint
            elif exc.status in (401, 403):
                message += " (check the API key)"
            retryable = exc.status in RETRYABLE_STATUS or exc.status >= 500
            return Failure(
                retryable,
                scrub(message, secrets),
                retry_after(exc.headers),
                code=code,
                fix=fix,
            )
        if isinstance(exc, _NotJsonError):
            return Failure(
                False,
                scrub(f"response from {url} was not JSON: {clean(exc, 200)}", secrets),
                code="provider.bad_request",
                fix=f"check base_url: {where} should be the service's API address, usually "
                "ending in /v1",
            )
        if isinstance(exc, (socket.timeout, TimeoutError)):
            return Failure(
                True, f"no response from {where} within {timeout:g} s", code="provider.timeout"
            )
        if isinstance(exc, (urllib.error.URLError, OSError, http.client.HTTPException)):
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                return Failure(
                    True, f"no response from {where} within {timeout:g} s", code="provider.timeout"
                )
            if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason).lower():
                fix = down_hint or f"is the server at {where} running?"
                return Failure(
                    True,
                    f"cannot reach {where}: connection refused; {fix}",
                    code="provider.unreachable",
                    fix=fix,
                )
            message = f"cannot reach {where}: {reason}" + (f"; {down_hint}" if down_hint else "")
            return Failure(
                True,
                scrub(message, secrets),
                code="provider.unreachable",
                fix=down_hint or f"check the address {where} and your network",
            )
        return None

    return call_with_retries(once, classify, retries=retries, sleep=sleep)
