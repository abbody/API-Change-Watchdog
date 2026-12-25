import httpx
import pytest
from fake_github import FakeGitHub

from watchdog.github import GitHub, execute, marker
from watchdog.state import empty_state


def alert(kind="MISSING", issue=None):
    return {"kind": kind, "issue": issue, "url": None, "first_seen": "2026-01-01T00:00:00Z",
            "latest_seen": "2026-01-02T00:00:00Z", "run_url": "https://github.com/o/r/actions/runs/5",
            "json_type": "string", "expected": "integer", "reason": None}


def action(op, path="data[].id", issue=None, **data):
    if not data:
        data = {k: v for k, v in alert().items() if k not in ("issue", "url")}
    return {"op": op, "endpoint": "e", "path": path, "issue": issue, "data": data, "commented": False}


def setup(*actions, label="api-watchdog", paths=("data[].id",)):
    fake = FakeGitHub()
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    state = empty_state()
    state["pending"] = list(actions)
    state["endpoints"]["e"] = {"alert": None, "fields": {p: {"alert": alert()} for p in paths}}
    return fake, GitHub("o/r", "tok-secret", label, client), state


def body_for(path="data[].id"):
    return marker("e", path) + "\ntext"


def test_create():
    fake, gh, state = setup(action("create"))
    assert execute(state, gh) == []
    issue = fake.issues[0]
    assert issue["title"] == "[e] data[].id: MISSING"
    assert issue["labels"] == [{"name": "api-watchdog"}]
    assert issue["body"].startswith("<!-- watchdog:e:data[].id -->")
    for text in ("e", "data[].id", "integer", "MISSING", "string", "2026-01-01T00:00:00Z",
                 "2026-01-02T00:00:00Z", "https://github.com/o/r/actions/runs/5"):
        assert text in issue["body"]
    assert state["endpoints"]["e"]["fields"]["data[].id"]["alert"]["issue"] == 1
    assert state["endpoints"]["e"]["fields"]["data[].id"]["alert"]["url"] == issue["html_url"]
    assert state["pending"] == []


def test_endpoint_title():
    fake, gh, state = setup(action("create", "_endpoint"))
    state["pending"][0]["data"].update(kind="CHECK_FAILED", expected="status 200", reason="status 500")
    execute(state, gh)
    assert fake.issues[0]["title"] == "[e] endpoint: CHECK_FAILED"
    assert "status 500" in fake.issues[0]["body"]
    assert fake.issues[0]["body"].startswith("<!-- watchdog:e:_endpoint -->")


def test_adopts_existing_issue():
    fake, gh, state = setup(action("create"))
    fake.add(body_for())
    execute(state, gh)
    assert len(fake.issues) == 1
    assert state["endpoints"]["e"]["fields"]["data[].id"]["alert"]["issue"] == 1


@pytest.mark.parametrize("other", [
    {"author": "someone"}, {"labels": ("bug",)}, {"state": "closed"}, {"pull_request": {}},
])
def test_ignores_issues_that_do_not_count(other):
    fake, gh, state = setup(action("create"))
    fake.add(body_for(), **other)
    execute(state, gh)
    assert len(fake.issues) == 2


def test_search_paginates():
    fake, gh, state = setup(action("create"))
    for _ in range(120):
        fake.add("unrelated")
    fake.add(body_for())
    execute(state, gh)
    assert len(fake.issues) == 121


def test_custom_label():
    fake, gh, state = setup(action("create"), label="api-watchdog-demo")
    fake.add(body_for())  # other label: does not count
    execute(state, gh)
    assert fake.issues[1]["labels"] == [{"name": "api-watchdog-demo"}]


def test_close_comments_then_closes():
    fake, gh, state = setup(action("close", issue=1, reason="rule changed"))
    fake.add(body_for())
    execute(state, gh)
    assert (fake.issues[0]["comments"], fake.issues[0]["state"]) == (["rule changed"], "closed")


def test_close_without_number_uses_marker_or_drops():
    fake, gh, state = setup(action("close", reason="recovered"), action("close", "b", reason="recovered"))
    fake.add(body_for())
    assert execute(state, gh) == []
    assert fake.issues[0]["state"] == "closed"
    assert state["pending"] == []


def test_comment_refreshes_title():
    fake, gh, state = setup(action("comment", issue=1))
    state["pending"][0]["data"]["kind"] = "WRONG_TYPE"
    fake.add(body_for())
    execute(state, gh)
    assert fake.issues[0]["title"] == "[e] data[].id: WRONG_TYPE"
    assert len(fake.issues[0]["comments"]) == 1 and "WRONG_TYPE" in fake.issues[0]["comments"][0]


def test_update_edits_body_only_even_when_closed_by_hand():
    fake, gh, state = setup(action("update", issue=1))
    fake.add(body_for(), state="closed")
    execute(state, gh)
    assert fake.issues[0]["state"] == "closed" and fake.issues[0]["comments"] == []
    assert "2026-01-02" in fake.issues[0]["body"]


def test_close_retry_does_not_comment_twice():
    fake, gh, state = setup(action("close", issue=1, reason="recovered"))
    fake.add(body_for())
    fake.fail = {"close": 500}
    assert len(execute(state, gh)) == 1
    fake.fail = {}
    assert execute(state, gh) == []
    assert (fake.issues[0]["comments"], fake.issues[0]["state"]) == (["recovered"], "closed")


def test_failure_keeps_pending_and_blocks_only_that_key():
    fake, gh, state = setup(action("close", issue=1, reason="rule changed"), action("create"),
                            action("create", "b"))
    fake.add(body_for())
    fake.fail = {"comment": 403}
    errors = execute(state, gh)
    assert [a["path"] for a in state["pending"]] == ["data[].id", "data[].id"]
    assert [i["title"] for i in fake.issues[1:]] == ["[e] b: MISSING"]
    assert len(errors) == 1 and "403" in errors[0]
    assert not any(s in errors[0] for s in ("secret", "tok-", "http"))


def test_deleted_issue_does_not_block():
    fake, gh, state = setup(action("comment", issue=99), action("close", "b", issue=99, reason="recovered"))
    assert execute(state, gh) == []
    assert state["pending"] == []


def test_network_error_is_cleaned():
    def boom(request):
        raise httpx.ConnectError("tok-secret", request=request)

    _, _, state = setup(action("create"))
    gh = GitHub("o/r", "tok-secret", "api-watchdog", httpx.Client(transport=httpx.MockTransport(boom)))
    errors = execute(state, gh)
    assert len(errors) == 1 and "secret" not in errors[0] and state["pending"]


def test_transferred_issue_does_not_block():
    fake, gh, state = setup(action("close", issue=1, reason="recovered"))
    fake.add(body_for())
    fake.fail = {"comment": 301}
    assert execute(state, gh) == []
    assert state["pending"] == []


def test_path_cannot_mention_anyone():
    fake, gh, state = setup(action("create", "@type"), paths=("@type",))
    execute(state, gh)
    body = fake.issues[0]["body"]
    assert "| Field | `@type` |" in body
