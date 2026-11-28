from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from ilk_conformance.suite import (
    Category,
    ConcurrentStep,
    Expect,
    HttpRequest,
    RequestStep,
    Scenario,
    Suite,
    SuiteError,
)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "suite.schema.json").read_text(encoding="utf-8"))
EXAMPLE = ROOT / "tests" / "data" / "example_suite.json"


def example_dict() -> dict[str, Any]:
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_schema_is_valid_2020_12() -> None:
    jsonschema.Draft202012Validator.check_schema(SCHEMA)


def test_example_suite_matches_schema_and_model() -> None:
    data = example_dict()
    jsonschema.validate(data, SCHEMA)
    suite = Suite.from_dict(data)
    assert suite.template_id == "YZM-01"
    assert suite.request_count() == 4 + 3


def test_round_trip_and_canonical_json() -> None:
    suite = Suite.from_dict(example_dict())
    text = suite.to_json()
    again = Suite.from_json(text)
    assert again == suite
    assert again.to_json() == text
    jsonschema.validate(json.loads(text), SCHEMA)


def _base(**overrides: Any) -> dict[str, Any]:
    data = example_dict()
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["categories"][0].update(weight=11),  # weights sum 101
        lambda d: d["scenarios"][0].update(category="nope"),
        lambda d: d["scenarios"].append(dict(d["scenarios"][0])),  # duplicate id
        lambda d: d["categories"].append({"id": "empty", "weight": 0}),
        lambda d: d.update(suite_version="2"),
        lambda d: d["scenarios"][0]["steps"][0].update(type="sleep"),
        lambda d: d["scenarios"][0]["steps"][0].update(method="TRACE"),
        lambda d: d["scenarios"][0]["steps"][0].update(path="no-slash"),
        lambda d: d["scenarios"][0]["steps"][0]["expect"].update(unknown=1),
        lambda d: d["scenarios"][0]["steps"][0]["expect"].update(status="200"),
        lambda d: d.pop("seed"),
        lambda d: d.update(seed=True),
        lambda d: d.update(test_token_header="X-Test\nInjected: 1"),
        lambda d: d.update(test_token_header=""),
        lambda d: d["scenarios"][0].update(steps=[]),
        lambda d: d["categories"].append(dict(d["categories"][0])),  # duplicate category
    ],
)
def test_invalid_suites_rejected(mutate: Any) -> None:
    data = example_dict()
    mutate(data)
    with pytest.raises(SuiteError):
        Suite.from_dict(data)


def test_invalid_json_text() -> None:
    with pytest.raises(SuiteError):
        Suite.from_json("{nope")


def test_weights_must_sum_to_100_on_construction() -> None:
    with pytest.raises(SuiteError, match="sum to 100"):
        Suite(
            template_id="T",
            template_version="1",
            seed=0,
            categories=(Category("a", 60), Category("b", 30)),
            scenarios=(
                Scenario("s1", "a", (RequestStep(HttpRequest("GET", "/")),)),
                Scenario("s2", "b", (RequestStep(HttpRequest("GET", "/")),)),
            ),
        )


def test_model_serializes_like_schema() -> None:
    suite = Suite(
        template_id="T",
        template_version="1",
        seed=3,
        categories=(Category("a", 100, True),),
        scenarios=(
            Scenario(
                "s1",
                "a",
                (
                    RequestStep(
                        HttpRequest("POST", "/x", body={"k": 1}, uses_token=True),
                        Expect(status=201, capture={"id": "/id"}),
                    ),
                    ConcurrentStep(
                        2, (HttpRequest("GET", "/y"), HttpRequest("GET", "/y")), {"200": 2}
                    ),
                ),
            ),
        ),
    )
    data = json.loads(suite.to_json())
    jsonschema.validate(data, SCHEMA)
    assert data["scenarios"][0]["steps"][0] == {
        "type": "request",
        "method": "POST",
        "path": "/x",
        "body": {"k": 1},
        "uses_token": True,
        "expect": {"status": 201, "capture": {"id": "/id"}},
    }


def test_schema_path_helper() -> None:
    from ilk_conformance.suite import load_schema, schema_path

    assert schema_path().name == "suite.schema.json"
    assert load_schema() == SCHEMA
