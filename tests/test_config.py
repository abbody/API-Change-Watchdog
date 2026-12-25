import pytest

from watchdog.config import ConfigError, load_config, parse_path

GOOD = """
version: 1
endpoints:
  - id: demo-users
    url: http://127.0.0.1:8000/users
    headers: {Authorization: "Bearer ${TOKEN}"}
    params: {q: "${Q}", page: 1}
    fields:
      - {path: "data[].id", type: integer}
      - {path: "data[].email", type: string, nullable: true}
"""


def load(tmp_path, text, env=None):
    f = tmp_path / "w.yml"
    f.write_text(text, encoding="utf-8")
    return load_config(str(f), {"TOKEN": "s3cret", "Q": "hello"} if env is None else env)


@pytest.mark.parametrize("path,segments", [
    ("data[].id", ("data", None, "id")),
    ("[].id", (None, "id")),
    ("tags[]", ("tags", None)),
    ("a[][]", ("a", None, None)),
    ("user.name", ("user", "name")),
])
def test_parse_path(path, segments):
    assert parse_path(path) == segments


@pytest.mark.parametrize("path", [
    "", "a..b", ".a", "a.", "a.[]", "a[0]", "a[]b", "_endpoint", "a-->b", "a\nb",
])
def test_invalid_path(path):
    with pytest.raises(ConfigError):
        parse_path(path)


def test_good_config_defaults_and_expansion(tmp_path):
    cfg = load(tmp_path, GOOD)
    assert (cfg.confirm_after, cfg.failure_after) == (2, 3)
    ep = cfg.endpoints[0]
    assert (ep.expected_status, ep.timeout_seconds) == (200, 10)
    assert ep.headers == {"Authorization": "Bearer s3cret"}
    assert ep.params == {"q": "hello", "page": 1}
    assert [f.nullable for f in ep.fields] == [False, True]
    assert ep.fields[0].optional is False


def swap(old, new):
    assert old in GOOD
    return GOOD.replace(old, new)


BAD = {
    "unknown top key": GOOD + "extra: 1\n",
    "unknown endpoint key": swap("    url:", "    method: POST\n    url:"),
    "unknown field key": swap("type: integer}", "type: integer, default: 1}"),
    "duplicate yaml key": swap("    url:", "    id: other\n    url:"),
    "duplicate id": GOOD + """  - id: demo-users
    url: https://example.com
    fields: [{path: a, type: string}]
""",
    "duplicate path": swap('"data[].email"', '"data[].id"'),
    "empty endpoints": "version: 1\nendpoints: []\n",
    "empty fields": GOOD.split("    fields:")[0] + "    fields: []\n",
    "bad id": swap("id: demo-users", "id: Demo_Users"),
    "bad type": swap("type: integer", "type: int"),
    "bool version": swap("version: 1", "version: true"),
    "version 2": swap("version: 1", "version: 2"),
    "confirm 0": GOOD + "confirm_after: 0\n",
    "confirm 11": GOOD + "confirm_after: 11\n",
    "failure 0": GOOD + "failure_after: 0\n",
    "status 300": swap("    url:", "    expected_status: 300\n    url:"),
    "timeout 61": swap("    url:", "    timeout_seconds: 61\n    url:"),
    "nullable string": swap("nullable: true", 'nullable: "yes"'),
    "header not string": swap('"Bearer ${TOKEN}"', "5"),
    "param bool": swap("page: 1", "page: true"),
    "http remote": swap("http://127.0.0.1:8000", "http://example.com"),
    "userinfo": swap("http://127.0.0.1:8000", "https://u:p@example.com"),
    "ftp": swap("http://127.0.0.1:8000", "ftp://example.com"),
    "env in url": swap("/users", "/${TOKEN}"),
    "bad port": swap(":8000", ":notaport"),
    "not a mapping": "- 1\n",
    "empty file": "",
}


@pytest.mark.parametrize("text", BAD.values(), ids=BAD.keys())
def test_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load(tmp_path, text)


def test_message_names_the_entry(tmp_path):
    with pytest.raises(ConfigError, match=r"demo-users.*data\[\]\.id"):
        load(tmp_path, swap("type: integer", "type: int"))


@pytest.mark.parametrize("env", [{"Q": "a"}, {"Q": "a", "TOKEN": ""}])
def test_unset_or_empty_variable(tmp_path, env):
    with pytest.raises(ConfigError, match="TOKEN"):
        load(tmp_path, GOOD, env)


@pytest.mark.parametrize("value", ["s3cret\n", "s3crét", "s3\x00cret"])
def test_unsendable_header_value_never_echoed(tmp_path, value):
    with pytest.raises(ConfigError) as e:
        load(tmp_path, GOOD, {"TOKEN": value, "Q": "a"})
    assert "Authorization" in str(e.value)
    assert "s3" not in str(e.value)


@pytest.mark.parametrize("url", ["http://localhost:1/x", "http://127.0.0.1/x", "https://example.com"])
def test_allowed_urls(tmp_path, url):
    load(tmp_path, swap("http://127.0.0.1:8000/users", url))


@pytest.mark.parametrize("text", [
    swap('"Bearer ${TOKEN}"', '"sup3rsecret'),  # YAML syntax error on a secret line
    swap('"Bearer ${TOKEN}"', '["sup3rsecret"]'),
    swap("page: 1", "page: [sup3rsecret]"),
    swap("http://127.0.0.1:8000/users", "http://sup3rsecret.example.com/x"),
])
def test_errors_never_echo_values(tmp_path, text):
    with pytest.raises(ConfigError) as e:
        load(tmp_path, text)
    assert "sup3rsecret" not in str(e.value)


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        load_config(str(tmp_path / "no.yml"), {})


def test_hash_tracks_templates_not_secrets(tmp_path):
    base = load(tmp_path, GOOD).endpoints[0].hash
    assert load(tmp_path, GOOD, {"TOKEN": "other", "Q": "changed"}).endpoints[0].hash == base
    for old, new in [("/users", "/u2"), ("page: 1", "page: 2"),
                     ("    url:", "    expected_status: 201\n    url:")]:
        assert load(tmp_path, swap(old, new)).endpoints[0].hash != base


@pytest.mark.parametrize("text", [
    swap('"data[].email"', '"data[].${TOKEN}"'),
    swap("page: 1", '"${TOKEN}": 1'),
    swap('"Bearer ${TOKEN}"', '"Bearer ${TOKEN"'),
    swap('q: "${Q}"', 'q: "${Q"'),
])
def test_placeholder_outside_values_or_unclosed(tmp_path, text):
    with pytest.raises(ConfigError):
        load(tmp_path, text)


def test_secret_containing_dollar_brace_is_fine(tmp_path):
    assert load(tmp_path, GOOD, {"TOKEN": "a${b", "Q": "q"}).endpoints[0].headers
