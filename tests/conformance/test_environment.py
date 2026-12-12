# SPDX-License-Identifier: MIT
"""SPEC-001 Environment conformance (ENV-001..018), run against every built-in world."""

from __future__ import annotations

import ast
import random
from pathlib import Path
from typing import Any, Callable, List

import pytest

from agentplaykit.core import Environment, ensure_plain
from agentplaykit.envs.tic_tac_toe import TicTacToe

from .helpers import dumps

Make = Callable[[], Environment]
GARBAGE: List[Any] = [None, "x", -1, 99, 1.5, True, [], {}, [4], {"cell": 4}, "4"]


def state(w: Environment) -> str:
    return dumps(
        {"obs": [w.observe(a) for a in w.agents()], "to_act": w.to_act(), "done": w.done()}
    )


def legal(w: Environment, agent: str, rng: random.Random) -> Any:
    acts = w.actions(agent)
    assert isinstance(acts, list), "fuzzing needs explicit action lists"
    return rng.choice(acts)


def play(w: Environment, rng: random.Random, max_steps: int = 500) -> List[str]:
    trace = [state(w)]
    for _ in range(max_steps):
        if w.done():
            break
        agent = w.to_act()[0]
        w.step(agent, legal(w, agent, rng))
        trace.append(state(w))
    return trace


def fresh(make: Make, seed: int = 1) -> Environment:
    w = make()
    w.reset(seed)
    return w


def test_ENV_001_reset_discards_state(make_world: Make) -> None:
    w = fresh(make_world)
    start = state(w)
    play(w, random.Random(0))
    w.reset(1)
    assert state(w) == start


def test_ENV_002_deterministic_under_seed(make_world: Make) -> None:
    for seed in range(5):
        a, b = fresh(make_world, seed), fresh(make_world, seed)
        assert play(a, random.Random(seed)) == play(b, random.Random(seed))


def test_ENV_003_agents_fixed_and_nonempty(make_world: Make) -> None:
    w = fresh(make_world)
    ids = w.agents()
    assert ids and all(isinstance(i, str) and i for i in ids) and len(set(ids)) == len(ids)
    play(w, random.Random(0))
    assert w.agents() == ids


def test_ENV_004_no_change_after_done(make_world: Make) -> None:
    w = fresh(make_world)
    play(w, random.Random(0))
    assert w.done()
    before = state(w)
    for agent in w.agents():
        r = w.step(agent, "anything")
        assert r["ok"] is False and r["error"]
    assert state(w) == before


def test_ENV_005_to_act_empty_iff_done(make_world: Make) -> None:
    w, rng = fresh(make_world), random.Random(3)
    while True:
        assert (w.to_act() == []) == w.done()
        if w.done():
            break
        agent = w.to_act()[0]
        w.step(agent, legal(w, agent, rng))


def test_ENV_006_sequential_has_one_actor(make_world: Make) -> None:
    w, rng = fresh(make_world), random.Random(4)
    simultaneous = w.describe()["simultaneous"]
    while not w.done():
        assert len(w.to_act()) == 1 or (simultaneous and len(w.to_act()) > 1)
        agent = w.to_act()[0]
        w.step(agent, legal(w, agent, rng))


def test_ENV_007_observe_is_plain_data(make_world: Make) -> None:
    w = fresh(make_world)
    for agent in w.agents():
        ensure_plain(w.observe(agent), "observe")


def test_ENV_008_actions_plain_list_or_schema(make_world: Make) -> None:
    w = fresh(make_world)
    acts = w.actions(w.to_act()[0])
    assert isinstance(acts, (list, dict))
    ensure_plain(acts, "actions")


def test_ENV_009_observe_and_actions_do_not_change_state(make_world: Make) -> None:
    w = fresh(make_world)
    before = state(w)
    for agent in w.agents():
        w.observe(agent)
        w.actions(agent)
    assert state(w) == before


def test_ENV_010_step_result_shape(make_world: Make) -> None:
    w = fresh(make_world)
    agent = w.to_act()[0]
    r = w.step(agent, w.actions(agent)[0])
    assert set(r) == {"ok", "error", "done", "rewards", "info"}
    assert isinstance(r["rewards"], dict) and isinstance(r["info"], dict)
    ensure_plain(r, "step")


def test_ENV_011_wrong_agent_rejected(make_world: Make) -> None:
    w = fresh(make_world)
    before = state(w)
    r = w.step("nobody", w.actions(w.to_act()[0])[0])
    assert r["ok"] is False and r["error"]
    assert state(w) == before
    others = [a for a in w.agents() if a not in w.to_act()]
    for a in others:
        assert w.step(a, w.actions(w.to_act()[0])[0])["ok"] is False
    assert state(w) == before


def test_ENV_012_illegal_action_rejected_without_change(make_world: Make) -> None:
    w = fresh(make_world)
    agent = w.to_act()[0]
    before = state(w)
    r = w.step(agent, "definitely-not-legal")
    assert r["ok"] is False and isinstance(r["error"], str) and r["error"]
    assert state(w) == before


def test_ENV_012_tic_tac_toe_error_names_legal_cells() -> None:
    w = fresh(TicTacToe)
    w.step("x", 4)
    r = w.step("o", 4)
    assert r["error"] == "cell 4 is taken; legal cells: [0, 1, 2, 3, 5, 6, 7, 8]"


def test_ENV_013_legal_action_ok_and_done_matches(make_world: Make) -> None:
    w, rng = fresh(make_world), random.Random(5)
    while not w.done():
        agent = w.to_act()[0]
        r = w.step(agent, legal(w, agent, rng))
        assert r["ok"] is True and r["error"] is None
        assert r["done"] == w.done()


@pytest.mark.parametrize("seed", range(20))
def test_ENV_014_step_never_raises_on_agent_input(make_world: Make, seed: int) -> None:
    w, rng = fresh(make_world, seed), random.Random(seed)
    for _ in range(60):
        agents = w.agents() + ["ghost"]
        action = rng.choice(GARBAGE + (w.actions(w.to_act()[0]) if not w.done() else []))
        before = state(w)
        r = w.step(rng.choice(agents), action)
        if not r["ok"]:
            assert state(w) == before


def test_ENV_015_outcome_when_done(make_world: Make) -> None:
    w = fresh(make_world)
    play(w, random.Random(2))
    out = w.outcome()
    ensure_plain(out, "outcome")
    assert set(w.agents()) >= set(out["winners"])
    assert set(out["scores"]) == set(w.agents())


def test_ENV_016_core_rejects_non_plain_data() -> None:
    from agentplaykit.core import PlainDataError

    with pytest.raises(PlainDataError, match=r"observe: .*\$\.board\[1\]"):
        ensure_plain({"board": [1, object()]}, "observe")
    with pytest.raises(PlainDataError, match="NaN"):
        ensure_plain({"x": float("nan")}, "step")
    with pytest.raises(PlainDataError, match="key"):
        ensure_plain({1: "a"}, "info")


def test_ENV_017_describe(make_world: Make) -> None:
    d = fresh(make_world).describe()
    assert {"name", "version", "rules", "simultaneous"} <= set(d)
    ensure_plain(d, "describe")


FORBIDDEN_IMPORTS = {"socket", "urllib", "http", "requests", "logging", "subprocess"}


def test_ENV_018_worlds_do_not_touch_files_or_network() -> None:
    import agentplaykit.envs as envs

    sandbox = {"sandbox.py", "container.py"}  # the ENV-018 exception (SPEC-014)
    sandbox |= {"http_world.py", "http_server.py", "http_check.py"}  # and SPEC-034's
    for path in Path(envs.__file__).parent.rglob("*.py"):
        if path.name in sandbox:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open":
                pytest.fail(f"{path}: worlds must not open files")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                mod = getattr(node, "module", None)
                for n in names + ([mod] if mod else []):
                    assert n.split(".")[0] not in FORBIDDEN_IMPORTS, f"{path}: imports {n}"
