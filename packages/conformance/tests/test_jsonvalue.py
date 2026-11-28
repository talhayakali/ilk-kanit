from __future__ import annotations

import pytest

from ilk_conformance.jsonvalue import (
    UnknownVariable,
    json_contains,
    json_equal,
    resolve_pointer,
    substitute,
    substitute_path,
)

DOC = {"a": {"b": [10, {"c": "x"}]}, "m~n": 1, "p/q": 2, "": 3}


@pytest.mark.parametrize(
    ("pointer", "value"),
    [("", DOC), ("/a/b/0", 10), ("/a/b/1/c", "x"), ("/m~0n", 1), ("/p~1q", 2), ("/", 3)],
)
def test_resolve_pointer(pointer: str, value: object) -> None:
    assert resolve_pointer(DOC, pointer) == value


@pytest.mark.parametrize("pointer", ["a", "/zz", "/a/b/2", "/a/b/01", "/a/b/x", "/a/b/0/x"])
def test_resolve_pointer_missing(pointer: str) -> None:
    with pytest.raises(KeyError):
        resolve_pointer(DOC, pointer)


def test_json_equal_is_strict_about_booleans() -> None:
    assert json_equal(1, 1.0)
    assert not json_equal(True, 1)
    assert not json_equal(0, False)
    assert not json_equal("1", 1)
    assert json_equal({"a": [1, None]}, {"a": [1, None]})
    assert not json_equal({"a": [1]}, {"a": [1, 2]})
    assert not json_equal({"a": 1}, {"a": 1, "b": 2})


def test_json_contains() -> None:
    body = {"id": 4, "user": {"name": "u", "age": 3}, "tags": [1, 2]}
    assert json_contains(body, {"id": 4})
    assert json_contains(body, {"user": {"name": "u"}})
    assert not json_contains(body, {"user": {"name": "v"}})
    assert not json_contains(body, {"missing": 1})
    assert not json_contains(body, {"tags": [1]})  # arrays must match exactly
    assert json_contains(body, {"tags": [1, 2]})


def test_substitute_keeps_type_for_whole_placeholder() -> None:
    variables = {"b1": 7, "name": "u x"}
    assert substitute("{{b1}}", variables) == 7
    assert substitute("id-{{b1}}", variables) == "id-7"
    assert substitute({"ids": ["{{b1}}"], "n": 1}, variables) == {"ids": [7], "n": 1}
    assert substitute_path("/bookings/{{b1}}?user_id={{name}}", variables) == (
        "/bookings/7?user_id=u%20x"
    )
    with pytest.raises(UnknownVariable):
        substitute("{{nope}}", variables)
