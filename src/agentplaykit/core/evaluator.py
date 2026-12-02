# SPDX-License-Identifier: MIT
"""Evaluator interface and runner (SPEC-010). Evaluators see only a copy of the run log."""

from __future__ import annotations

import abc
import copy
import json
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from agentplaykit.core.errors import record
from agentplaykit.core.log import LogRead, PathLike, load_schema, read_log, redact
from agentplaykit.core.plain import copy_plain, ensure_plain


class Evaluator(abc.ABC):
    """Scores a finished run from its log alone (EVL-001, EVL-003, EVL-011)."""

    name: str = "evaluator"

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

    @abc.abstractmethod
    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        """Return a result: {name, passed, score, details, evidence?} (EVL-002)."""

    def close(self) -> None:  # noqa: B027 (optional hook)
        """Release resources (for example a judge's model connection)."""

    def secrets(self) -> List[str]:
        """Values to redact from results, such as a judge's API key (SEC-011)."""
        return []


def eval_result(
    name: str,
    passed: Optional[bool] = None,
    score: Optional[float] = None,
    details: Optional[Dict[str, Any]] = None,
    evidence: Optional[List[int]] = None,
    **extra: Any,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "name": name,
        "passed": passed,
        "score": score,
        "details": details or {},
    }
    if evidence is not None:
        result["evidence"] = evidence
    result.update(extra)
    return result


def eval_path(log_path: PathLike) -> Path:
    """Where results for a log go: `<log>.eval.json` (EVL-012)."""
    path = Path(log_path)
    stem = path.name[: -len(".jsonl")] if path.name.endswith(".jsonl") else path.name
    return path.with_name(stem + ".eval.json")


class _InvalidResultError(ValueError):
    pass


class EvaluatorError(ValueError):
    """An evaluator could not judge the run, with a code and a fix (SPEC-023 ERR-012)."""

    def __init__(
        self, message: str, *, code: str = "evaluator.invalid_result", fix: Optional[str] = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.fix = fix


def run_evaluators(
    log_path: PathLike, evaluators: Sequence[Evaluator], secrets: Sequence[str] = ()
) -> List[Dict[str, Any]]:
    """Run each evaluator on its own copy of the log and write `<log>.eval.json`.

    A failing evaluator yields a result with `error` and never stops the others (EVL-005).
    """
    import jsonschema

    base = read_log(log_path)
    schema = load_schema("evalresult.schema.json")["$defs"]["result"]
    validator = jsonschema.Draft202012Validator(schema)
    results: List[Dict[str, Any]] = []
    for evaluator in evaluators:
        name = str(getattr(evaluator, "name", type(evaluator).__name__))
        log = LogRead(copy.deepcopy(base.events), base.complete)  # EVL-003, EVL-004
        try:
            result = evaluator.evaluate(log)
            ensure_plain(result, f"{name}.evaluate")
            if not isinstance(result, dict):
                raise _InvalidResultError("invalid result: not an object")
            result = copy_plain({"name": name, **result})
            problems = sorted(validator.iter_errors(result), key=lambda e: list(e.path))
            if problems:
                raise _InvalidResultError(f"invalid result: {problems[0].message}")
        except _InvalidResultError as exc:
            what = f"{name} gave a result that is not valid: {exc}"
            rec = record("evaluator.invalid_result", what)
            result = eval_result(name, error=rec["what"], code=rec["code"], fix=rec["fix"])
        except EvaluatorError as exc:
            rec = record(exc.code, str(exc), exc.fix)
            result = eval_result(name, error=rec["what"], code=rec["code"], fix=rec["fix"])
        except Exception as exc:
            frames = traceback.extract_tb(exc.__traceback__)
            place = f" at {frames[-1].filename}:{frames[-1].lineno}" if frames else ""
            rec = record("evaluator.bug", f"the {name} evaluator's code failed{place}: {exc}")
            result = eval_result(name, error=rec["what"], code=rec["code"], fix=rec["fix"])
        finally:
            close = getattr(evaluator, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as exc:  # noqa: BLE001 - reported, never fatal
                    result.setdefault("error", f"close failed: {exc}")
        results.append(result)
    redact_list = [s for s in secrets if s]
    for evaluator in evaluators:
        redact_list += [s for s in (getattr(evaluator, "secrets", lambda: [])() or []) if s]
    results = [redact(r, redact_list) for r in results]  # SEC-011
    out = eval_path(log_path)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"log": str(log_path), "results": results}, indent=2) + "\n")
    return results
