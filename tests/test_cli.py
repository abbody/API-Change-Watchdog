import io
import json
import logging

import httpx
import pytest
from fake_github import FakeGitHub

from watchdog import cli
from watchdog.cli import main

CONFIG = """
version: 1
endpoints:
  - id: users
    url: https://api.example.test/users
    fields:
      - {path: "data[].id", type: integer}
      - {path: "data[].email", type: string}
"""
GOOD = {"data": [{"id": 1, "email": "a@example.test"}]}
NO_EMAIL = {"data": [{"id": 1}]}
EMPTY = {"data": []}
ACTIONS = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "gh-token",
           "GITHUB_SERVER_URL": "https://github.com", "GITHUB_RUN_ID": "42"}


class World:
    def __init__(self, tmp_path, config=CONFIG, env=None):
        self.tmp = tmp_path
        self.config = tmp_path / "watchdog.yml"
        self.config.write_text(config, encoding="utf-8")
        self.state = tmp_path / "state.json"
        self.env = dict(ACTIONS if env is None else env)
        self.github = FakeGitHub()
        self.api = []
        self.replies = {}  # url path -> body dict or status int
        self.default = GOOD

    def handler(self, request):
        if request.url.host == "api.github.com":
            return self.github.handler(request)
        self.api.append(request)
        reply = self.replies.get(request.url.path, self.default)
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(200, json=reply)

    def main(self, *argv):
        return main(list(argv), env=self.env, transport=httpx.MockTransport(self.handler),
                    sleep=lambda _: None)

    def check(self, reply=None, *extra):
        if reply is not None:
            self.default = reply
        return self.main("check", "--config", str(self.config), "--state", str(self.state), *extra)


def test_validate(tmp_path, capsys):
    w = World(tmp_path)
    assert w.main("validate", "--config", str(w.config)) == 0
    w.config.write_text(CONFIG + "nope: 1\n")
    assert w.main("validate", "--config", str(w.config)) == 2
    assert "nope" in capsys.readouterr().err
    assert w.api == []


def test_exit_codes_and_summary(tmp_path, capsys):
    w = World(tmp_path)
    w.env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "summary.md")
    assert w.check() == 0
    assert w.check(NO_EMAIL) == 0
    assert w.check(NO_EMAIL) == 1
    out = capsys.readouterr().out
    for text in ("| users | data[].email | MISSING |", "| users | data[].id | OK |"):
        assert text in out
        assert text in (tmp_path / "summary.md").read_text()
    assert "https://github.com/o/r/actions/runs/42" in w.github.issues[0]["body"]


def test_label_from_env(tmp_path):
    w = World(tmp_path, env=ACTIONS | {"WATCHDOG_LABEL": "api-watchdog-demo"})
    w.check(NO_EMAIL)
    w.check(NO_EMAIL)
    assert w.github.issues[0]["labels"] == [{"name": "api-watchdog-demo"}]


def test_a9_failure_is_retried(tmp_path, capsys):
    w = World(tmp_path)
    w.github.fail = {"create": 500}
    w.check(NO_EMAIL)
    assert w.check(NO_EMAIL) == 2
    assert json.loads(w.state.read_text())["pending"]
    assert "status 500" in capsys.readouterr().out
    w.github.fail = {}
    assert w.check(NO_EMAIL) == 1
    assert len(w.github.issues) == 1
    assert json.loads(w.state.read_text())["pending"] == []


def test_t4_save_failure_makes_no_duplicate(tmp_path, monkeypatch):
    w = World(tmp_path)
    w.check(NO_EMAIL)

    def boom(*args):
        raise OSError("disk")

    with monkeypatch.context() as m:
        m.setattr(cli, "save_state", boom)
        assert w.check(NO_EMAIL) == 2
    assert w.check(NO_EMAIL) == 1
    assert len(w.github.issues) == 1


def test_local_mode_without_github(tmp_path, capsys):
    w = World(tmp_path, env={})
    w.check(NO_EMAIL)
    assert w.check(NO_EMAIL) == 1
    assert "would create: [users] data[].email" in capsys.readouterr().out
    assert json.loads(w.state.read_text())["pending"][0]["op"] == "create"
    assert w.github.requests == []


@pytest.mark.parametrize("missing", ["GITHUB_TOKEN", "GITHUB_REPOSITORY"])
def test_actions_without_github_settings(tmp_path, missing):
    w = World(tmp_path, env={k: v for k, v in ACTIONS.items() if k != missing})
    assert w.check() == 2
    assert w.api == [] and not w.state.exists()


def test_f4_one_failure_does_not_stop_others(tmp_path, capsys):
    two = CONFIG + """  - id: other
    url: https://api.example.test/other
    fields: [{path: a, type: string}]
"""
    w = World(tmp_path, two)
    w.replies = {"/users": 500}
    w.default = {"a": "x"}
    assert w.check() == 0
    out = capsys.readouterr().out
    assert "| users | endpoint | CHECK_FAILED (status 500) |" in out
    assert "| other | a | OK |" in out


def test_failed_fetch_never_shows_ok(tmp_path, capsys):
    w = World(tmp_path)
    w.check()
    capsys.readouterr()
    w.check(500)
    out = capsys.readouterr().out
    assert "| OK |" not in out and "not checked" in out


@pytest.mark.parametrize("env", [ACTIONS, {"GITHUB_ACTIONS": "true"}])
def test_dry_run(tmp_path, capsys, env):
    w = World(tmp_path, CONFIG + "confirm_after: 1\n", env=env)
    assert w.check(NO_EMAIL, "--dry-run") == 1
    assert "would create: [users] data[].email" in capsys.readouterr().out
    assert not w.state.exists() and w.github.requests == []


def test_unexpected_error_prints_only_class_name(tmp_path, capsys, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret-value")

    monkeypatch.setattr(cli, "evaluate", boom)
    assert World(tmp_path).check() == 2
    text = "".join(capsys.readouterr())
    assert "RuntimeError" in text and "secret-value" not in text


def test_e4_warning(tmp_path, capsys):
    w = World(tmp_path)
    for _ in range(6):
        w.check(EMPTY)
    assert "unverified for" not in capsys.readouterr().out
    w.check(EMPTY)
    assert "unverified for 7 fetches" in capsys.readouterr().out


def test_logging_of_urls_is_silenced(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    World(tmp_path).check()
    assert "api.example.test" not in caplog.text


# --- final review fixes ---


@pytest.mark.parametrize("confirm", [1, 2])
def test_orphaned_issue_closes_when_state_was_not_saved(tmp_path, confirm):
    w = World(tmp_path, CONFIG + f"confirm_after: {confirm}\n")
    w.check(GOOD)
    w.check(GOOD)
    for _ in range(confirm - 1):
        w.check(NO_EMAIL)
    before = w.state.read_text()
    w.check(NO_EMAIL)  # creates the issue...
    w.state.write_text(before)  # ...and the state push fails
    for _ in range(confirm):
        assert w.check(GOOD) == 0
    assert [i["state"] for i in w.github.issues] == ["closed"]
    assert w.github.issues[0]["comments"] == ["recovered"]


def test_orphaned_endpoint_issue_closes_after_state_loss(tmp_path):
    w = World(tmp_path)
    for _ in range(3):
        w.check(500)
    w.state.unlink()
    assert w.check(GOOD) == 0
    assert w.github.issues[0]["state"] == "open"  # one success is not yet a recovery
    w.check(GOOD)
    assert w.github.issues[0]["state"] == "closed"


def test_orphan_sweep_leaves_other_issues_alone(tmp_path):
    w = World(tmp_path)
    w.github.add("<!-- watchdog:users:data[].email -->", author="someone")
    w.github.add("<!-- watchdog:gone:a -->")
    w.github.add("no marker")
    for _ in range(3):
        assert w.check(GOOD) == 0
    assert len(w.github.open()) == 3


def test_search_failure_on_a_healthy_run_is_exit_2(tmp_path):
    w = World(tmp_path)
    w.github.fail = {"list": 500}
    assert w.check(GOOD) == 2


def test_state_is_saved_even_if_printing_fails(tmp_path):
    w = World(tmp_path)
    w.env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "no-such-folder" / "s.md")
    w.check(NO_EMAIL)
    assert w.state.exists()


def test_console_that_cannot_encode_a_path(tmp_path, monkeypatch):
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr("sys.stdout", out)
    w = World(tmp_path, CONFIG.replace("data[].email", "data[].名"))
    assert w.check(GOOD) == 0
    assert w.state.exists()


def test_issue_with_no_user_does_not_stop_alerting(tmp_path):
    w = World(tmp_path)
    w.github.add("<!-- watchdog:users:data[].email -->")["user"] = None
    assert w.check(GOOD) == 0
    assert w.state.exists()
