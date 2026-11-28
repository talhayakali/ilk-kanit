from __future__ import annotations

from ilk_conformance.suite import Category, Expect, HttpRequest, RequestStep, Scenario, Suite


def get(path: str, expect: Expect | None = None, *, uses_token: bool = False) -> RequestStep:
    return RequestStep(HttpRequest("GET", path, uses_token=uses_token), expect or Expect())


def post(path: str, body: object = None, expect: Expect | None = None) -> RequestStep:
    return RequestStep(HttpRequest("POST", path, body=body), expect or Expect())


def one_category_suite(*scenarios: Scenario, critical: bool = False) -> Suite:
    return Suite(
        template_id="T-01",
        template_version="0.0.1",
        seed=1,
        categories=(Category("main", 100, critical),),
        scenarios=scenarios,
    )


def scenario(sid: str, *steps: RequestStep, category: str = "main") -> Scenario:
    return Scenario(sid, category, tuple(steps))
