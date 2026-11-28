"""JSON helpers: RFC 6901 pointers, strict equality, subset matching, {{var}} templating."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

_MISSING = object()
_VAR_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")


class UnknownVariable(KeyError):
    pass


def resolve_pointer(doc: Any, pointer: str) -> Any:
    """Return the value at ``pointer`` or raise ``KeyError``."""
    if pointer == "":
        return doc
    if not pointer.startswith("/"):
        raise KeyError(pointer)
    current = doc
    for raw in pointer[1:].split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if part not in current:
                raise KeyError(pointer)
            current = current[part]
        elif isinstance(current, list):
            if not part.isdigit() or (part.startswith("0") and part != "0"):
                raise KeyError(pointer)
            index = int(part)
            if index >= len(current):
                raise KeyError(pointer)
            current = current[index]
        else:
            raise KeyError(pointer)
    return current


def json_equal(a: Any, b: Any) -> bool:
    """Structural equality that does not confuse booleans with numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and bool(a == b)


def json_contains(actual: Any, subset: Any) -> bool:
    """Objects: every key of ``subset`` present and matching recursively. Others: equal."""
    if isinstance(subset, dict):
        return isinstance(actual, dict) and all(
            k in actual and json_contains(actual[k], v) for k, v in subset.items()
        )
    return json_equal(actual, subset)


def substitute(value: Any, variables: dict[str, Any]) -> Any:
    """Replace {{var}} in JSON values. A string that is exactly one placeholder becomes
    the captured value itself (keeping its type); otherwise placeholders are interpolated."""
    if isinstance(value, str):
        whole = _VAR_RE.fullmatch(value)
        if whole:
            return _lookup(variables, whole.group(1))
        return _VAR_RE.sub(lambda m: str(_lookup(variables, m.group(1))), value)
    if isinstance(value, list):
        return [substitute(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, variables) for k, v in value.items()}
    return value


def substitute_path(path: str, variables: dict[str, Any]) -> str:
    """Interpolate {{var}} into a URL path, percent-encoding each value."""
    return _VAR_RE.sub(lambda m: quote(str(_lookup(variables, m.group(1))), safe=""), path)


def _lookup(variables: dict[str, Any], name: str) -> Any:
    if name not in variables:
        raise UnknownVariable(name)
    return variables[name]
