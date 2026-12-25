"""Load and validate watchdog.yml. Error messages name entries, never header, param or URL values."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

import httpx
import yaml

TYPES = ("string", "integer", "number", "boolean", "object", "array")
_ID = re.compile(r"[a-z0-9-]{1,50}")
_SEGMENT = re.compile(r"([^.\[\]]*)((?:\[\])*)")
_VAR = re.compile(r"\$\{([^}]*)\}")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_PRINTABLE = re.compile(r"[ -~]*")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Field:
    path: str
    segments: tuple[str | None, ...]  # None means "[]"
    type: str
    nullable: bool
    optional: bool


@dataclass(frozen=True)
class Endpoint:
    id: str
    url: str
    expected_status: int
    timeout_seconds: float
    headers: dict
    params: dict
    fields: tuple[Field, ...]
    hash: str


@dataclass(frozen=True)
class Config:
    confirm_after: int
    failure_after: int
    endpoints: tuple[Endpoint, ...]


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if (key.tag, key.value) in seen:
                    raise ConfigError(f"duplicate key {key.value!r} on line {key.start_mark.line + 1}")
                seen.add((key.tag, key.value))
        return super().construct_mapping(node, deep)


def parse_path(path: str) -> tuple[str | None, ...]:
    bad = ConfigError(f"invalid path {path!r}")
    if not path or path == "_endpoint" or "-->" in path or "${" in path or not path.isprintable():
        raise bad
    segments: list[str | None] = []
    for index, part in enumerate(path.split(".")):
        match = _SEGMENT.fullmatch(part)
        if not match:
            raise bad
        key, brackets = match.groups()
        if key:
            segments.append(key)
        elif index or not brackets:  # only the first part may be a bare "[]"
            raise bad
        segments += [None] * (len(brackets) // 2)
    return tuple(segments)


def _mapping(value, where, required, optional=()):
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: must be a mapping")
    for key in value:
        if key not in required and key not in optional:
            raise ConfigError(f"{where}: unknown key {key!r}")
    for key in required:
        if key not in value:
            raise ConfigError(f"{where}: missing key {key!r}")
    return value


def _number(data, key, where, low, high, default, kinds=(int,)):
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
        raise ConfigError(f"{where}: {key} must be between {low} and {high}")
    return value


def _expand(value: str, env: Mapping[str, str], where: str) -> str:
    if "${" in _VAR.sub("", value):
        raise ConfigError(f"{where}: unclosed ${{...}}")

    def replace(match):
        name = match.group(1)
        if not env.get(name):
            raise ConfigError(f"{where}: environment variable {name!r} is unset or empty")
        return env[name]

    return _VAR.sub(replace, value)


def _url(value, where) -> str:
    if not isinstance(value, str) or "${" in value:
        raise ConfigError(f"{where}: url must be a string without ${{...}}")
    try:
        url = httpx.URL(value)
        host, userinfo = url.host, url.userinfo
    except Exception:
        raise ConfigError(f"{where}: url is invalid") from None
    if userinfo:
        raise ConfigError(f"{where}: url must not contain a username or password")
    local = host in ("127.0.0.1", "localhost")
    if not host or not (url.scheme == "https" or (url.scheme == "http" and local)):
        raise ConfigError(f"{where}: url must use https (http only for 127.0.0.1 and localhost)")
    return value


def _headers(data, env, where) -> tuple[dict, dict]:
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: headers must be a mapping")
    expanded = {}
    for name, value in data.items():
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
            raise ConfigError(f"{where}: invalid header name")
        label = f"{where}: header {name!r}"
        if not isinstance(value, str):
            raise ConfigError(f"{label} must be a string")
        result = _expand(value, env, label)
        if not _PRINTABLE.fullmatch(result) or result != result.strip():
            raise ConfigError(f"{label} has characters that cannot be sent (check for spaces or newlines)")
        expanded[name] = result
    return data, expanded


def _params(data, env, where) -> tuple[dict, dict]:
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: params must be a mapping")
    expanded = {}
    for name, value in data.items():
        kind_ok = isinstance(value, str | int | float) and not isinstance(value, bool)
        if not isinstance(name, str) or "${" in name or not kind_ok:
            raise ConfigError(f"{where}: params must map names to strings or numbers")
        label = f"{where}: param {name!r}"
        expanded[name] = _expand(value, env, label) if isinstance(value, str) else value
    return data, expanded


def _field(data, where) -> Field:
    _mapping(data, where, ("path", "type"), ("nullable", "optional"))
    if not isinstance(data["path"], str):
        raise ConfigError(f"{where}: path must be a string")
    where = f"{where} {data['path']!r}"
    try:
        segments = parse_path(data["path"])
    except ConfigError as error:
        raise ConfigError(f"{where}: {error}") from None
    if data["type"] not in TYPES:
        raise ConfigError(f"{where}: type must be one of {', '.join(TYPES)}")
    flags = {}
    for key in ("nullable", "optional"):
        flags[key] = data.get(key, False)
        if not isinstance(flags[key], bool):
            raise ConfigError(f"{where}: {key} must be true or false")
    return Field(data["path"], segments, data["type"], **flags)


def _endpoint(data, where, env) -> Endpoint:
    _mapping(data, where, ("id", "url", "fields"),
             ("expected_status", "timeout_seconds", "headers", "params"))
    if not isinstance(data["id"], str) or not _ID.fullmatch(data["id"]):
        raise ConfigError(f"{where}: id must match ^[a-z0-9-]{{1,50}}$")
    where = f"{where} {data['id']!r}"
    url = _url(data["url"], where)
    status = _number(data, "expected_status", where, 200, 299, 200)
    timeout = _number(data, "timeout_seconds", where, 1, 60, 10, (int, float))
    _, headers = _headers(data.get("headers", {}), env, where)
    raw_params, params = _params(data.get("params", {}), env, where)
    if not isinstance(data["fields"], list) or not data["fields"]:
        raise ConfigError(f"{where}: fields must be a non-empty list")
    fields = tuple(_field(f, f"{where}: fields[{i}]") for i, f in enumerate(data["fields"]))
    paths = [f.path for f in fields]
    if len(set(paths)) != len(paths):
        duplicate = next(p for p in paths if paths.count(p) > 1)
        raise ConfigError(f"{where}: duplicate path {duplicate!r}")
    # Hashes the templates, so rotating a secret neither resets state nor publishes a hash of it.
    digest = hashlib.sha256(json.dumps([url, raw_params, status], sort_keys=True).encode()).hexdigest()
    return Endpoint(data["id"], url, status, timeout, headers, params, fields, digest)


def load_config(path: str, env: Mapping[str, str]) -> Config:
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.load(handle.read(), Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    except ConfigError:
        raise
    except OSError:
        raise ConfigError(f"cannot read {path}") from None
    except Exception as error:
        mark = getattr(error, "problem_mark", None)
        line = f" (line {mark.line + 1})" if mark else ""
        raise ConfigError(f"{path} is not valid YAML{line}") from None

    _mapping(data, "config", ("version", "endpoints"), ("confirm_after", "failure_after"))
    _number(data, "version", "config", 1, 1, None)
    confirm = _number(data, "confirm_after", "config", 1, 10, 2)
    failure = _number(data, "failure_after", "config", 1, 10, 3)
    if not isinstance(data["endpoints"], list) or not data["endpoints"]:
        raise ConfigError("config: endpoints must be a non-empty list")
    endpoints = tuple(_endpoint(e, f"endpoints[{i}]", env) for i, e in enumerate(data["endpoints"]))
    ids = [e.id for e in endpoints]
    if len(set(ids)) != len(ids):
        duplicate = next(i for i in ids if ids.count(i) > 1)
        raise ConfigError(f"config: duplicate endpoint id {duplicate!r}")
    return Config(confirm, failure, endpoints)
