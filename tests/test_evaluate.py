import json

import pytest

from watchdog.config import Field, parse_path
from watchdog.evaluate import Result, evaluate


def field(path, type="string", nullable=False, optional=False):
    return Field(path, parse_path(path), type, nullable, optional)


def run(doc, *fields):
    """Result name of the last field. doc is JSON text so 1.0 stays a float."""
    return evaluate(json.loads(doc), fields)[fields[-1].path].result


def test_at06_one_of_100_wrong_type():
    doc = json.dumps({"data": [{"id": i} for i in range(99)] + [{"id": "x"}]})
    assert run(doc, field("data[].id", "integer")) == "WRONG_TYPE"


def test_at07_optional_absent():
    assert run('{"a": {}}', field("a.b", optional=True)) == "OK"


def test_at08_optional_wrong_type():
    assert run('{"b": 1}', field("b", optional=True)) == "WRONG_TYPE"


def test_at09_nullable_parent_null_everywhere():
    doc = '{"data": [{"u": null}, {"u": null}]}'
    fields = field("data[].u", "object", nullable=True), field("data[].u.name")
    assert run(doc, *fields) == "UNVERIFIED"


def test_at10_float_is_not_integer():
    assert run('{"a": 1.0}', field("a", "integer")) == "WRONG_TYPE"


@pytest.mark.parametrize("type,value,expected", [
    ("string", '""', "OK"), ("string", "1", "WRONG_TYPE"),
    ("integer", "1", "OK"), ("integer", '"5"', "WRONG_TYPE"), ("integer", "true", "WRONG_TYPE"),
    ("integer", "1e5", "WRONG_TYPE"),
    ("number", "1", "OK"), ("number", "1.5", "OK"), ("number", "false", "WRONG_TYPE"),
    ("boolean", "false", "OK"), ("boolean", "0", "WRONG_TYPE"),
    ("object", "{}", "OK"), ("object", "[]", "WRONG_TYPE"),
    ("array", "[]", "OK"), ("array", "{}", "WRONG_TYPE"),
])
def test_types(type, value, expected):
    assert run(f'{{"a": {value}}}', field("a", type)) == expected


def test_rule1_absent_optional_ancestor_skips():
    fields = field("a", "object", optional=True), field("a.b")
    assert run("{}", *fields) == "UNVERIFIED"
    assert run('{"a": null}', *fields) == "UNEXPECTED_NULL"  # optional does not allow null


def test_rule1_null_array_element_declared_nullable():
    fields = field("data[]", "object", nullable=True), field("data[].id", "integer")
    assert run('{"data": [null, {"id": 1}]}', *fields) == "OK"
    assert run('{"data": [null]}', *fields) == "UNVERIFIED"


def test_rule2_intermediate_null():
    assert run('{"a": null}', field("a.b")) == "UNEXPECTED_NULL"


@pytest.mark.parametrize("doc,path", [('{"a": 1}', "a.b"), ('{"a": {}}', "a[]"), ('[1]', "a"),
                                      ('{}', "[].id")])
def test_rule3_wrong_container(doc, path):
    assert run(doc, field(path)) == "WRONG_TYPE"


def test_rule4_missing():
    assert run("{}", field("a")) == "MISSING"
    assert run("{}", field("a.b", optional=True)) == "MISSING"  # intermediate absent
    assert run("{}", field("tags[]", optional=True)) == "MISSING"


def test_rule5_null():
    assert run('{"a": null}', field("a")) == "UNEXPECTED_NULL"
    assert run('{"a": null}', field("a", nullable=True)) == "OK"


def test_empty_array_unverified():
    assert run('{"data": []}', field("data[].id")) == "UNVERIFIED"


def test_severity_order():
    f = field("d[].a")
    assert run('{"d": [{"a": null}, {}, {"a": 1}]}', f) == "WRONG_TYPE"
    assert run('{"d": [{"a": null}, {}, {"a": "x"}]}', f) == "MISSING"
    assert run('{"d": [{"a": null}, {"a": "x"}]}', f) == "UNEXPECTED_NULL"


def test_json_type_of_offending_value():
    got = evaluate({"a": [1, "x"], "b": {}}, [field("a[]", "integer"), field("b.c")])
    assert got == {"a[]": Result("WRONG_TYPE", "string"), "b.c": Result("MISSING", None)}
