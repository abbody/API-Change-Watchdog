import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from watchdog import demo_api, web
from watchdog.config import load_config
from watchdog.evaluate import evaluate
from watchdog.state import empty_state

DEMO = Path(__file__).parent.parent / "watchdog.demo.yml"


@pytest.mark.parametrize("mode,expected", [
    ("ok", {}),
    ("missing", {"data[].email": "MISSING"}),
    ("type", {"data[].id": "WRONG_TYPE"}),
    ("null", {"data[].id": "UNEXPECTED_NULL"}),
    ("empty", {p: "UNVERIFIED" for p in ("data[].id", "data[].email", "data[].phone")}),
    ("error", None),
])
def test_demo_modes(monkeypatch, mode, expected):
    monkeypatch.setenv("DEMO_MODE", mode)
    response = TestClient(demo_api.app).get("/users")
    if expected is None:
        assert response.status_code == 500
        return
    results = evaluate(response.json(), load_config(str(DEMO), {}).endpoints[0].fields)
    assert {p: r.result for p, r in results.items() if r.result != "OK"} == expected


def state_with(status="OK", path="data[].id", url="https://github.com/o/r/issues/1", unverified=0):
    state = empty_state()
    alert = {"kind": "MISSING", "url": url}
    state["endpoints"]["e"] = {
        "status": status, "reason": "status 500" if status != "OK" else None, "alert": None,
        "checked_at": "2026-01-02T00:00:00Z",
        "fields": {path: {"result": "OK", "unverified": unverified, "alert": alert,
                          "checked_at": "2026-01-01T00:00:00Z"}},
    }
    return state


@pytest.fixture
def client(monkeypatch, tmp_path):
    path = tmp_path / "state.json"
    monkeypatch.setenv("WATCHDOG_STATE", str(path))

    def use(state):
        # load_state needs a complete file; fill in the keys these tests do not care about.
        if state is not None:
            for e in state["endpoints"].values():
                e.update(hash="h", fails=0, successes=0, first_failure=None)
                for f in e["fields"].values():
                    f.update(rule="r", kind=None, count=0, ok=0, json_type=None, first_seen=None)
                    f["alert"] = {"issue": 1, "first_seen": "t", "latest_seen": "t", "run_url": "r",
                                  "json_type": None, "expected": "integer", "reason": None, **f["alert"]}
            path.write_text(json.dumps(state))
        return TestClient(web.app)

    use.path = path
    return use


def test_p1_p2_page_and_json(client):
    c = client(state_with())
    page = c.get("/").text
    data = c.get("/api/status").json()
    row = data["checks"][0]
    assert row == {"endpoint": "e", "field": "data[].id", "result": "OK",
                   "checked_at": "2026-01-01T00:00:00Z", "warnings": ["alert open: MISSING"],
                   "issue_url": "https://github.com/o/r/issues/1"}
    for text in ("e", "data[].id", "OK", "2026-01-01T00:00:00Z", "alert open: MISSING",
                 'href="https://github.com/o/r/issues/1"'):
        assert text in page


def test_p3_read_only(client):
    c = client(state_with())
    assert c.post("/").status_code == 405
    assert c.post("/api/status").status_code == 405


def test_p4_escaped_and_unsafe_link_dropped(client):
    page = client(state_with(path="<script>x</script>", url="javascript:alert(1)")).get("/").text
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "javascript:" not in page


def test_p4_no_state(client):
    c = client(None)
    assert "No checks yet" in c.get("/").text
    assert c.get("/api/status").json() == {"message": "No checks yet", "checks": []}


def test_invalid_state(client):
    c = client(None)
    client.path.write_text("{broken")
    assert "State file is invalid" in c.get("/").text
    assert client.path.read_text() == "{broken"


def test_warnings_and_failed_fetch(client):
    page = client(state_with(unverified=7)).get("/").text
    assert "unverified for 7 fetches" in page
    page = client(state_with(status="CHECK_FAILED")).get("/").text
    assert "CHECK_FAILED (status 500)" in page and "not checked" in page
