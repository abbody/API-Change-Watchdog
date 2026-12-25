"""GET one endpoint. Failure reasons are fixed strings: exception text can contain secrets."""

import json
import time
from dataclasses import dataclass

import httpx

from watchdog.config import Endpoint

MAX_BYTES = 5 * 1024 * 1024
RETRY_DELAYS = (5, 15)


@dataclass(frozen=True)
class Fetched:
    ok: bool
    doc: object = None
    reason: str | None = None


def _reject(_constant):
    raise ValueError("not JSON")


def _attempt(endpoint: Endpoint, client: httpx.Client) -> tuple[Fetched, bool]:
    """Return (outcome, worth retrying)."""
    deadline = time.monotonic() + endpoint.timeout_seconds
    url = httpx.URL(endpoint.url)
    if endpoint.params:  # merge, or the URL's own query string is dropped
        url = url.copy_merge_params(endpoint.params)
    body = bytearray()
    try:
        with client.stream("GET", url, headers=endpoint.headers, follow_redirects=False,
                           timeout=endpoint.timeout_seconds) as response:
            status = response.status_code
            if status != endpoint.expected_status:
                reason = "redirect" if 300 <= status < 400 else f"status {status}"
                return Fetched(False, reason=reason), status == 429 or status >= 500
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    return Fetched(False, reason="body too large"), False
                if time.monotonic() > deadline:
                    return Fetched(False, reason="timeout"), True
    except httpx.TimeoutException:
        return Fetched(False, reason="timeout"), True
    except httpx.TransportError:
        return Fetched(False, reason="connection error"), True
    except Exception:
        return Fetched(False, reason="request error"), False
    try:
        return Fetched(True, json.loads(bytes(body), parse_constant=_reject)), False
    except (ValueError, RecursionError):
        return Fetched(False, reason="invalid JSON"), False


def fetch(endpoint: Endpoint, client: httpx.Client, sleep=time.sleep) -> Fetched:
    for delay in (*RETRY_DELAYS, None):
        outcome, retry = _attempt(endpoint, client)
        if not retry or delay is None:
            return outcome
        sleep(delay)
