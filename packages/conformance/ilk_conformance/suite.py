"""Suite format: a template-agnostic, pure-data description of black-box HTTP tests.

A suite is JSON. This module is its Python representation with strict parsing
(``Suite.from_json``) and canonical serialization (``Suite.to_json``). The JSON
Schema in ``schema/suite.schema.json`` describes the same format.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUITE_VERSION = "1"


def schema_path() -> Path:
    """Location of ``suite.schema.json`` (installed wheel or source checkout)."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "schema", here.parent / "schema"):
        path = candidate / "suite.schema.json"
        if path.is_file():
            return path
    raise FileNotFoundError("suite.schema.json not found")


def load_schema() -> dict[str, Any]:
    data = json.loads(schema_path().read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SuiteError("schema must be a JSON object")
    return data


_HEADER_NAME_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


class SuiteError(ValueError):
    """The suite document is malformed or inconsistent."""


@dataclass(frozen=True)
class Category:
    id: str
    weight: int
    critical: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "weight": self.weight, "critical": self.critical}


@dataclass(frozen=True)
class Expect:
    """Expectations on one response; every field is optional and they combine."""

    status: int | None = None
    error_code: str | None = None
    json_equals_at: dict[str, Any] | None = None  # JSON Pointer -> exact value
    json_subset: dict[str, Any] | None = None  # body must contain this subset
    json_length_at: dict[str, int] | None = None  # JSON Pointer -> array length
    capture: dict[str, str] | None = None  # variable name -> JSON Pointer

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in (
            "status",
            "error_code",
            "json_equals_at",
            "json_subset",
            "json_length_at",
            "capture",
        ):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out


@dataclass(frozen=True)
class HttpRequest:
    method: str
    path: str  # path plus query; may contain {{var}} placeholders
    body: Any = None  # JSON value; None means "no body"
    uses_token: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"method": self.method, "path": self.path}
        if self.body is not None:
            out["body"] = self.body
        if self.uses_token:
            out["uses_token"] = True
        return out


@dataclass(frozen=True)
class RequestStep:
    request: HttpRequest
    expect: Expect = field(default_factory=Expect)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "request", **self.request.to_dict(), "expect": self.expect.to_dict()}


@dataclass(frozen=True)
class ConcurrentStep:
    parallelism: int
    requests: tuple[HttpRequest, ...]
    status_counts: dict[str, int]  # expect_group.status_counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "concurrent",
            "parallelism": self.parallelism,
            "requests": [r.to_dict() for r in self.requests],
            "expect_group": {"status_counts": dict(self.status_counts)},
        }


Step = RequestStep | ConcurrentStep


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str
    steps: tuple[Step, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "steps": [s.to_dict() for s in self.steps],
        }


@dataclass(frozen=True)
class Suite:
    template_id: str
    template_version: str
    seed: int
    categories: tuple[Category, ...]
    scenarios: tuple[Scenario, ...]
    suite_version: str = SUITE_VERSION
    test_token_header: str = "X-Test-Token"  # noqa: S105 (header name, not a secret)

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not _HEADER_NAME_RE.fullmatch(self.test_token_header):
            raise SuiteError("test_token_header must be a valid HTTP header name")
        if self.suite_version != SUITE_VERSION:
            raise SuiteError(f"unsupported suite_version {self.suite_version!r}")
        ids = [c.id for c in self.categories]
        if len(ids) != len(set(ids)):
            raise SuiteError("duplicate category ids")
        total = sum(c.weight for c in self.categories)
        if total != 100:
            raise SuiteError(f"category weights must sum to 100, got {total}")
        if any(c.weight < 0 for c in self.categories):
            raise SuiteError("category weights must be non-negative")
        scenario_ids = [s.id for s in self.scenarios]
        if len(scenario_ids) != len(set(scenario_ids)):
            raise SuiteError("duplicate scenario ids")
        known = set(ids)
        for s in self.scenarios:
            if s.category not in known:
                raise SuiteError(f"scenario {s.id!r} has unknown category {s.category!r}")
            if not s.steps:
                raise SuiteError(f"scenario {s.id!r} has no steps")
        used = {s.category for s in self.scenarios}
        empty = known - used
        if empty:
            raise SuiteError(f"categories without scenarios: {sorted(empty)}")

    def request_count(self) -> int:
        n = 0
        for s in self.scenarios:
            for step in s.steps:
                n += 1 if isinstance(step, RequestStep) else len(step.requests)
        return n

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_version": self.suite_version,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "seed": self.seed,
            "test_token_header": self.test_token_header,
            "categories": [c.to_dict() for c in self.categories],
            "scenarios": [s.to_dict() for s in self.scenarios],
        }

    def to_json(self) -> str:
        """Canonical JSON: sorted keys, compact, UTF-8 friendly. Same suite -> same bytes."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> Suite:
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise SuiteError(f"invalid JSON: {exc}") from None
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: object) -> Suite:
        d = _obj(data, "suite")
        return cls(
            suite_version=_str(d, "suite_version"),
            template_id=_str(d, "template_id"),
            template_version=_str(d, "template_version"),
            seed=_int(d, "seed"),
            test_token_header=_str(d, "test_token_header"),
            categories=tuple(_category(c) for c in _list(d, "categories")),
            scenarios=tuple(_scenario(s) for s in _list(d, "scenarios")),
        )


# --- strict parsing helpers -----------------------------------------------------------


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SuiteError(f"{what} must be an object")
    return value


def _get(d: dict[str, Any], key: str) -> Any:
    if key not in d:
        raise SuiteError(f"missing field {key!r}")
    return d[key]


def _str(d: dict[str, Any], key: str) -> str:
    v = _get(d, key)
    if not isinstance(v, str):
        raise SuiteError(f"{key!r} must be a string")
    return v


def _int(d: dict[str, Any], key: str) -> int:
    v = _get(d, key)
    if isinstance(v, bool) or not isinstance(v, int):
        raise SuiteError(f"{key!r} must be an integer")
    return v


def _list(d: dict[str, Any], key: str) -> list[Any]:
    v = _get(d, key)
    if not isinstance(v, list):
        raise SuiteError(f"{key!r} must be an array")
    return v


def _category(value: object) -> Category:
    d = _obj(value, "category")
    critical = d.get("critical", False)
    if not isinstance(critical, bool):
        raise SuiteError("'critical' must be a boolean")
    return Category(id=_str(d, "id"), weight=_int(d, "weight"), critical=critical)


def _request(d: dict[str, Any]) -> HttpRequest:
    method = _str(d, "method")
    if method not in METHODS:
        raise SuiteError(f"unsupported method {method!r}")
    path = _str(d, "path")
    if not path.startswith("/"):
        raise SuiteError(f"path must start with '/': {path!r}")
    uses_token = d.get("uses_token", False)
    if not isinstance(uses_token, bool):
        raise SuiteError("'uses_token' must be a boolean")
    return HttpRequest(method=method, path=path, body=d.get("body"), uses_token=uses_token)


def _str_map(value: object, key: str) -> dict[str, str]:
    d = _obj(value, key)
    if not all(isinstance(v, str) for v in d.values()):
        raise SuiteError(f"{key!r} values must be strings")
    return dict(d)


def _expect(value: object) -> Expect:
    d = _obj(value, "expect")
    unknown = set(d) - {
        "status",
        "error_code",
        "json_equals_at",
        "json_subset",
        "json_length_at",
        "capture",
    }
    if unknown:
        raise SuiteError(f"unknown expectation(s): {sorted(unknown)}")
    status = d.get("status")
    if status is not None and (isinstance(status, bool) or not isinstance(status, int)):
        raise SuiteError("'status' must be an integer")
    error_code = d.get("error_code")
    if error_code is not None and not isinstance(error_code, str):
        raise SuiteError("'error_code' must be a string")
    lengths = d.get("json_length_at")
    if lengths is not None:
        lengths = _obj(lengths, "json_length_at")
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in lengths.values()):
            raise SuiteError("'json_length_at' values must be integers")
    return Expect(
        status=status,
        error_code=error_code,
        json_equals_at=_obj(d["json_equals_at"], "json_equals_at")
        if "json_equals_at" in d
        else None,
        json_subset=_obj(d["json_subset"], "json_subset") if "json_subset" in d else None,
        json_length_at=lengths,
        capture=_str_map(d["capture"], "capture") if "capture" in d else None,
    )


def _step(value: object) -> Step:
    d = _obj(value, "step")
    kind = _str(d, "type")
    if kind == "request":
        return RequestStep(request=_request(d), expect=_expect(d.get("expect", {})))
    if kind == "concurrent":
        parallelism = _int(d, "parallelism")
        if parallelism < 1:
            raise SuiteError("'parallelism' must be >= 1")
        requests = tuple(_request(_obj(r, "request")) for r in _list(d, "requests"))
        if not requests:
            raise SuiteError("concurrent step needs at least one request")
        group = _obj(_get(d, "expect_group"), "expect_group")
        counts = _obj(_get(group, "status_counts"), "status_counts")
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in counts.values()):
            raise SuiteError("'status_counts' values must be integers")
        return ConcurrentStep(parallelism=parallelism, requests=requests, status_counts=counts)
    raise SuiteError(f"unknown step type {kind!r}")


def _scenario(value: object) -> Scenario:
    d = _obj(value, "scenario")
    return Scenario(
        id=_str(d, "id"),
        category=_str(d, "category"),
        steps=tuple(_step(s) for s in _list(d, "steps")),
    )
