# SPDX-License-Identifier: MIT
"""LOG-001..004, LOG-018, SCN-001..007: schemas are valid and fixtures conform."""

import json
from pathlib import Path
from typing import Any, Dict

import jsonschema
import pytest
import yaml

SCHEMAS = Path("specs/schemas")
FIXTURES = Path("tests/fixtures")


def load(name: str) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
    return data


def test_LOG_004_runlog_schema_is_valid() -> None:
    jsonschema.Draft202012Validator.check_schema(load("runlog.schema.json"))


def test_LOG_001_sample_log_validates() -> None:
    validator = jsonschema.Draft202012Validator(load("runlog.schema.json"))
    lines = (FIXTURES / "sample_run.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert [e["seq"] for e in events] == list(range(len(events)))
    assert events[0]["type"] == "run_start" and events[-1]["type"] == "run_end"
    for e in events:
        validator.validate(e)
    # every event type is covered by the sample
    types = {e["type"] for e in events}
    assert types == {d["properties"]["type"]["const"] for d in _defs(load("runlog.schema.json"))}


def _defs(schema: Dict[str, Any]) -> Any:
    return [schema["$defs"][r["$ref"].split("/")[-1]] for r in schema["oneOf"]]


def test_LOG_012_unknown_event_type_rejected_by_this_version() -> None:
    validator = jsonschema.Draft202012Validator(load("runlog.schema.json"))
    bad = {"seq": 0, "ts": "2026-11-30T10:00:00Z", "type": "nope"}
    assert not validator.is_valid(bad)


def test_LOG_018_log_version_pinned() -> None:
    validator = jsonschema.Draft202012Validator(load("runlog.schema.json"))
    first = json.loads((FIXTURES / "sample_run.jsonl").read_text(encoding="utf-8").splitlines()[0])
    first["log_version"] = 2
    assert not validator.is_valid(first)


def test_SCN_001_schema_valid_and_sample_scenario_validates() -> None:
    schema = load("scenario.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    doc = yaml.safe_load((FIXTURES / "sample_scenario.yaml").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)


@pytest.mark.parametrize(
    "patch",
    [
        {"agentplay": 2},
        {"agents": []},
        {"colour": "red"},
        {"world": {}},
        {"limits": {"max_steps": 0}},
    ],
)
def test_SCN_007_bad_scenarios_rejected(patch: Dict[str, Any]) -> None:
    schema = load("scenario.schema.json")
    doc = yaml.safe_load((FIXTURES / "sample_scenario.yaml").read_text(encoding="utf-8"))
    doc.update(patch)
    assert not jsonschema.Draft202012Validator(schema).is_valid(doc)


def test_PRO_005_packaged_schemas_match_specs() -> None:
    """The package ships copies of specs/schemas; they must never drift."""
    packaged = Path("src/agentplaykit/schemas")
    for spec in SCHEMAS.glob("*.json"):
        copy = packaged / spec.name
        assert copy.exists() and copy.read_bytes() == spec.read_bytes(), (
            f"{copy} differs from {spec}; run: cp specs/schemas/*.json src/agentplaykit/schemas/"
        )
