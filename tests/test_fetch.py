import gzip

import httpx
import pytest

from watchdog import fetch as fetch_module
from watchdog.config import Endpoint
from watchdog.fetch import fetch

MAX = 5 * 1024 * 1024


def endpoint(url="https://api.example.test/x", headers=None, params=None, status=200, timeout=10):
    return Endpoint("e", url, status, timeout, headers or {}, params or {}, (), "h")


def run(handler, ep=None):
    calls, sleeps = [], []

    def record(request):
        calls.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    result = fetch(ep or endpoint(), client, sleep=sleeps.append)
    return result, calls, sleeps


def body(content, status=200, **headers):
    return lambda request: httpx.Response(status, content=content, headers=headers)


def raising(error):
    def handler(request):
        raise error("secret-in-message", request=request)

    return handler


class Chunks(httpx.SyncByteStream):
    def __init__(self, *chunks, error=None):
        self.chunks, self.error = chunks, error

    def __iter__(self):
        yield from self.chunks
        if self.error:
            raise self.error("secret-in-message")


def test_ok():
    result, calls, _ = run(body(b'{"a": 1}'))
    assert (result.ok, result.doc, result.reason) == (True, {"a": 1}, None)
    assert calls[0].method == "GET"


@pytest.mark.parametrize("content", [
    b"not json", b"", b'{"a": NaN}', b"Infinity", b"[-Infinity]", b"[" * 100000, b"1" * 5000, b"\xff\xfe\x00",
])
def test_invalid_json(content):
    result, calls, _ = run(body(content))
    assert (result.ok, result.reason, len(calls)) == (False, "invalid JSON", 1)


def test_size_limit():
    assert run(body(b'"' + b"a" * (MAX - 2) + b'"'))[0].ok
    big = b'"' + b"a" * (MAX - 1) + b'"'
    assert run(body(big))[0].reason == "body too large"
    zipped = body(gzip.compress(big), **{"content-encoding": "gzip"})
    assert run(zipped)[0].reason == "body too large"


def test_redirect_not_followed():
    result, calls, _ = run(body(b"", 302, location="https://elsewhere.example.test/"))
    assert (result.reason, len(calls)) == ("redirect", 1)


def test_unexpected_status():
    result, calls, sleeps = run(body(b"{}", 404))
    assert (result.reason, len(calls), sleeps) == ("status 404", 1, [])
    assert run(body(b"{}", 200), endpoint(status=201))[0].reason == "status 200"


@pytest.mark.parametrize("handler,reason", [
    (body(b"", 429), "status 429"),
    (body(b"", 500), "status 500"),
    (raising(httpx.ConnectError), "connection error"),
    (raising(httpx.ConnectTimeout), "timeout"),
    (lambda r: httpx.Response(200, stream=Chunks(b"{", error=httpx.ReadError)), "connection error"),
    (lambda r: httpx.Response(200, stream=Chunks(b"{", error=httpx.RemoteProtocolError)), "connection error"),
])
def test_retried_twice(handler, reason):
    result, calls, sleeps = run(handler)
    assert (result.ok, result.reason, len(calls), sleeps) == (False, reason, 3, [5, 15])


def test_success_on_second_try():
    responses = iter([httpx.Response(503), httpx.Response(200, content=b"[]")])
    result, _, sleeps = run(lambda r: next(responses))
    assert (result.ok, result.doc, sleeps) == (True, [], [5])


def test_total_deadline(monkeypatch):
    clock = iter(range(0, 1000, 4))
    monkeypatch.setattr(fetch_module.time, "monotonic", lambda: next(clock))
    result, calls, _ = run(lambda r: httpx.Response(200, stream=Chunks(*[b" "] * 20)))
    assert (result.reason, len(calls)) == ("timeout", 3)


def test_url_query_and_params_both_sent():
    _, calls, _ = run(body(b"{}"), endpoint("https://api.example.test/x?a=1", params={"b": "2"}))
    assert dict(calls[0].url.params) == {"a": "1", "b": "2"}


def test_url_query_kept_without_params():
    _, calls, _ = run(body(b"{}"), endpoint("https://api.example.test/x?a=1"))
    assert dict(calls[0].url.params) == {"a": "1"}


def test_unexpected_error_is_cleaned():
    def handler(request):
        raise RuntimeError("secret-in-message")

    result, _, _ = run(handler)
    assert result.reason == "request error"
    assert "secret" not in repr(result)
