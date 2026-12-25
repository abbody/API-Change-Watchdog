"""Apply the field rules (requirements section 5) to a parsed JSON document."""

from collections.abc import Sequence
from dataclasses import dataclass

from watchdog.config import Field

# Worst last. UNVERIFIED (no branch evaluated) is not ranked.
_RANK = {"OK": 0, "UNEXPECTED_NULL": 1, "MISSING": 2, "WRONG_TYPE": 3}
_ACCEPTS = {
    "string": ("string",),
    "integer": ("integer",),
    "number": ("integer", "number"),
    "boolean": ("boolean",),
    "object": ("object",),
    "array": ("array",),
}


@dataclass(frozen=True)
class Result:
    result: str
    json_type: str | None = None


def _json_type(value: object) -> str:
    if value is None:
        return "null"
    kinds = {bool: "boolean", int: "integer", float: "number", str: "string", dict: "object", list: "array"}
    return kinds[type(value)]


def _walk(value, field: Field, depth: int, ancestors: dict, out: list):
    """Append one Result per branch; a skipped branch appends nothing."""
    segments = field.segments
    if depth == len(segments):
        if value is None:
            out.append(Result("OK" if field.nullable else "UNEXPECTED_NULL", "null"))
        else:
            kind = _json_type(value)
            out.append(Result("OK" if kind in _ACCEPTS[field.type] else "WRONG_TYPE", kind))
        return
    ancestor = ancestors.get(depth)
    if value is None:
        if not (ancestor and ancestor.nullable):
            out.append(Result("UNEXPECTED_NULL", "null"))
        return
    key = segments[depth]
    if not isinstance(value, list if key is None else dict):
        out.append(Result("WRONG_TYPE", _json_type(value)))
    elif key is None:
        for item in value:
            _walk(item, field, depth + 1, ancestors, out)
    elif key in value:
        _walk(value[key], field, depth + 1, ancestors, out)
    else:
        declared = ancestors.get(depth + 1)
        if declared and declared.optional:
            return
        final = depth + 1 == len(segments)
        out.append(Result("OK" if final and field.optional else "MISSING"))


def evaluate(doc: object, fields: Sequence[Field]) -> dict[str, Result]:
    by_segments = {f.segments: f for f in fields}
    results = {}
    for field in fields:
        ancestors = {
            n: by_segments[field.segments[:n]]
            for n in range(len(field.segments))
            if field.segments[:n] in by_segments
        }
        branches: list[Result] = []
        _walk(doc, field, 0, ancestors, branches)
        results[field.path] = max(branches, key=lambda r: _RANK[r.result], default=Result("UNVERIFIED"))
    return results
