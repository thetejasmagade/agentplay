# SPDX-License-Identifier: MIT
"""The built-in `strategy` evaluator (SPEC-022): how well each agent played, move by move.

It finds the world's analyst (STR-001), values every legal move of each logged observation,
and compares the move played with the best: accuracy (share of best moves), mean regret and
blunders, each blunder with its `seq`. The analyst sees only the logged observation, never the
running world (STR-002). Config:

    depth             search depth, for analysts that search (chess: 1 to 4, default 2)
    max_ms_per_move   skip a move whose analysis takes longer (default 2000)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Evaluator, LogRead, eval_result
from agentplaykit.core.evaluator import EvaluatorError
from agentplaykit.core.plain import as_dict
from agentplaykit.registry import REGISTRY, Registry, RegistryError

Values = Dict[str, float]  # canonical action (JSON) -> value


def canonical(action: Any) -> str:
    return json.dumps(action, sort_keys=True, ensure_ascii=False)


def played_action(action: Any, result: Dict[str, Any]) -> Any:
    """The accepted action as the world read it (WLD-004 `info.normalised.read_as`)."""
    info = result.get("info")
    normalised = info.get("normalised") if isinstance(info, dict) else None
    if isinstance(normalised, dict) and "read_as" in normalised:
        return normalised["read_as"]
    return action


def find_analyst(
    world: Dict[str, Any], world_class: Any = None, registry: Optional[Registry] = None
) -> Any:
    """The analyst class for a logged world (STR-001, REG-013), or None.

    An installed analyst for `<name>@<version>` comes first; then the `analyst` attribute of
    the world's class (from the scenario, or the registered world of that name and version).
    """
    reg = registry or REGISTRY
    name, version = str(world.get("name")), str(world.get("version"))
    installed = reg.analyst(name, version)
    if installed is not None:
        return installed
    cls = world_class
    if cls is None or getattr(cls, "name", None) != name:
        entry = reg.find("env", name)
        cls = reg.load(entry) if entry is not None else None
    if cls is None or str(getattr(cls, "version", "")) != version:
        return None
    analyst = getattr(cls, "analyst", None)
    if isinstance(analyst, str):  # "file.py:Class" next to the world's file, or "module:attr"
        module = sys.modules.get(cls.__module__)
        where = getattr(module, "__file__", None)
        analyst = reg.load_ref(analyst, Path(where).parent if where else None)
    return analyst


def analysis_label(analysis: Dict[str, Any]) -> str:
    """ "exact", or "approximate, depth 2" (STR-015)."""
    kind = str(analysis.get("kind", "exact"))
    depth = analysis.get("depth")
    return f"{kind}, depth {depth}" if kind == "approximate" and depth is not None else kind


class _Agent:
    def __init__(self) -> None:
        self.moves = 0
        self.best = 0
        self.regret_sum = 0.0
        self.regret_sq = 0.0
        self.blunders: List[Dict[str, Any]] = []
        self.skipped = 0

    def summary(self) -> Dict[str, Any]:
        n = self.moves
        return {
            "moves": n,
            "best": self.best,
            "accuracy": round(self.best / n, 6) if n else None,
            "regret_sum": round(self.regret_sum, 6),
            "regret_sq": round(self.regret_sq, 6),
            "mean_regret": round(self.regret_sum / n, 6) if n else None,
            "blunder_count": len(self.blunders),
            "blunders_per_move": round(len(self.blunders) / n, 6) if n else None,
            "blunders": self.blunders,
            "skipped": self.skipped,
        }


class StrategyEvaluator(Evaluator):
    """Accuracy, regret and blunders per agent, from the world's analyst (STR-005)."""

    name = "strategy"

    def __init__(
        self, config: Optional[Dict[str, Any]] = None, *, registry: Optional[Registry] = None
    ) -> None:
        super().__init__(config)
        self.world_class: Any = None  # set by the scenario: the world's class, never the world
        self.registry = registry
        depth = self.config.get("depth")
        if depth is not None and (
            not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 4
        ):
            raise ValueError('strategy "depth" must be a whole number from 1 to 4')
        limit = self.config.get("max_ms_per_move", 2000)
        if not isinstance(limit, (int, float)) or isinstance(limit, bool) or limit <= 0:
            raise ValueError('strategy "max_ms_per_move" must be a positive number')
        self.max_ms = float(limit)
        self.cache: Dict[str, Tuple[Optional[Dict[str, Any]], str]] = {}  # STR-006

    def _analyst(self, world: Dict[str, Any]) -> Any:
        try:
            cls = find_analyst(world, self.world_class, self.registry)
        except (RegistryError, ImportError, AttributeError) as exc:
            raise EvaluatorError(
                f"the analyst of world {world.get('name')!r} could not be loaded: {exc}",
                code="evaluator.bug",
                fix="check the world's `analyst` attribute names a class that exists",
            ) from exc
        if cls is None:
            return None
        config = {"depth": self.config["depth"]} if "depth" in self.config else {}
        return cls(config) if isinstance(cls, type) else cls

    def _analyse(self, analyst: Any, observation: Dict[str, Any]) -> Tuple[Any, str]:
        """(values and legal moves, or None, and why not), cached by observation (STR-006)."""
        key = canonical(observation)
        if key in self.cache:
            return self.cache[key]
        began = time.perf_counter()
        legal = list(analyst.legal(observation))
        raw = analyst.values(observation, legal)
        took = (time.perf_counter() - began) * 1000
        if took > self.max_ms:
            found: Tuple[Any, str] = (None, f"analysis took {took:.0f} ms (max_ms_per_move)")
        else:
            values = {canonical(a): float(v) for a, v in raw.items()}
            actions = {canonical(a): a for a in raw}
            found = ({"values": values, "actions": actions}, "")
        self.cache[key] = found
        return found

    def evaluate(self, log: LogRead) -> Dict[str, Any]:
        start = log.events[0] if log.events else {}
        world = as_dict(start.get("world"))
        analyst = self._analyst(world)
        if analyst is None:
            note = f"world {world.get('name')!r} version {world.get('version')} has no analyst"
            return eval_result(self.name, details={"note": note})
        analysis = dict(world.get("analysis") or getattr(self.world_class, "analysis", {}) or {})
        if "depth" in self.config:
            analysis["depth"] = self.config["depth"]
        threshold = float(analysis.get("blunder_threshold", 1))
        margin = float(analysis.get("best_margin", 0))

        agents: Dict[str, _Agent] = {}
        skipped: List[Dict[str, Any]] = []
        seen: Dict[str, Dict[str, Any]] = {}  # the last observation of each agent
        pending: Dict[str, Dict[str, Any]] = {}  # each agent's action awaiting its result
        for e in log.events:
            kind, agent = e.get("type"), str(e.get("agent"))
            if kind == "observation" and isinstance(e.get("data"), dict):
                seen[agent] = e["data"]
            elif kind == "action":
                pending[agent] = e
            elif kind == "step_result" and agent in pending:
                act = pending.pop(agent)
                if not e.get("ok") or agent not in seen:
                    continue  # only accepted moves are judged; rejections are behaviour
                stats = agents.setdefault(agent, _Agent())
                move = played_action(act.get("action"), e)
                found, why = self._analyse(analyst, seen[agent])
                if found is None or canonical(move) not in found["values"]:
                    stats.skipped += 1
                    reason = why or f"{move!r} is not among the analyst's moves"
                    skipped.append({"seq": act.get("seq"), "agent": agent, "reason": reason})
                    continue
                values = found["values"]
                best_value = max(values.values())
                value = values[canonical(move)]
                regret = round(best_value - value, 6)
                stats.moves += 1
                stats.regret_sum += regret
                stats.regret_sq += regret * regret
                if regret <= margin:
                    stats.best += 1
                if regret >= threshold:
                    best = [
                        found["actions"][k] for k, v in values.items() if best_value - v <= margin
                    ]
                    cells: List[int] = []
                    cells_of = getattr(analyst, "cells", None)
                    if callable(cells_of):
                        for b in best:
                            for c in cells_of(seen[agent], b) or []:
                                if isinstance(c, int) and c not in cells:
                                    cells.append(c)
                    stats.blunders.append(
                        {
                            "seq": act.get("seq"),
                            "step": act.get("step"),
                            "played": move,
                            "value": value,
                            "best": best,
                            "best_value": best_value,
                            "regret": regret,
                            "cells": cells,
                        }
                    )
        label = analysis_label(analysis)
        parts = []
        for a, st in sorted(agents.items()):
            if st.moves:
                n = len(st.blunders)
                parts.append(
                    f"{a} accuracy {st.best / st.moves:.2f}, {n} blunder{'s' if n != 1 else ''}"
                )
        summary = "; ".join(parts) or "no moves to judge"
        details = {
            "summary": f"{summary} ({label})",
            "analysis": analysis,
            "agents": {a: s.summary() for a, s in sorted(agents.items())},
            "skipped": skipped,
        }
        evidence = sorted(
            int(b["seq"]) for s in agents.values() for b in s.blunders if isinstance(b["seq"], int)
        )
        return eval_result(self.name, details=details, evidence=evidence)


__all__ = ["StrategyEvaluator", "analysis_label", "find_analyst", "played_action"]
