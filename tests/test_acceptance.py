"""Requirements section 13, end to end. 6-10 are in test_evaluate.py."""

import logging

from test_cli import ACTIONS, CONFIG, EMPTY, GOOD, NO_EMAIL, World


def test_at01(tmp_path):
    w = World(tmp_path)
    assert [w.check(NO_EMAIL), w.check(GOOD), w.check(GOOD)] == [0, 0, 0]
    assert w.github.issues == []


def test_at02_at03_at04(tmp_path):
    w = World(tmp_path)
    w.check(NO_EMAIL)
    assert w.check(NO_EMAIL) == 1
    assert [i["title"] for i in w.github.issues] == ["[users] data[].email: MISSING"]
    assert w.check(NO_EMAIL) == 1
    assert len(w.github.issues) == 1 and w.github.issues[0]["comments"] == []
    w.check(GOOD)
    assert w.check(GOOD) == 0
    assert w.github.issues[0]["state"] == "closed"
    assert w.github.issues[0]["comments"] == ["recovered"]


def test_at05(tmp_path):
    w = World(tmp_path)
    for reply in (NO_EMAIL, EMPTY, NO_EMAIL):
        w.check(reply)
    assert len(w.github.issues) == 1


def test_at11_at12(tmp_path):
    w = World(tmp_path)
    assert [w.check(500), w.check(500)] == [0, 0]
    assert w.github.issues == []
    assert w.check(500) == 1
    assert [i["title"] for i in w.github.issues] == ["[users] endpoint: CHECK_FAILED"]


def test_at13(tmp_path):
    w = World(tmp_path)
    w.check(NO_EMAIL)
    w.check(NO_EMAIL)
    w.github.issues[0]["state"] = "closed"  # a person closes it
    assert [w.check(NO_EMAIL), w.check(NO_EMAIL)] == [1, 1]
    assert len(w.github.issues) == 1 and w.github.issues[0]["state"] == "closed"


def test_at14(tmp_path):
    w = World(tmp_path)
    w.check(NO_EMAIL)
    w.check(NO_EMAIL)
    w.state.unlink()
    w.check(NO_EMAIL)
    assert w.check(NO_EMAIL) == 1
    assert len(w.github.issues) == 1


def test_at15_nothing_leaks(tmp_path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    config = CONFIG.replace("/users", "/users-PLANTEDURL").replace(
        "    fields:", '    headers: {X-Key: "${KEY}"}\n    params: {k: "${PARAM}"}\n    fields:')
    env = ACTIONS | {"KEY": "PLANTEDHEADER", "PARAM": "PLANTEDPARAM",
                     "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md")}
    w = World(tmp_path, config, env)
    wrong = {"data": [{"id": "PLANTEDVALUE"}]}
    for reply in (GOOD, wrong, wrong, 500, 500, 500, wrong, GOOD, GOOD):
        w.check(reply)
    w.check(wrong, "--dry-run")
    w.github.fail = {"create": 500}
    w.check(wrong)
    w.check(wrong)
    assert w.api and w.github.issues
    outputs = "".join(capsys.readouterr()) + caplog.text + w.state.read_text() + str(w.github.issues)
    outputs += (tmp_path / "summary.md").read_text()
    for planted in ("PLANTED", "a@example.test", "api.example.test", "gh-token"):
        assert planted not in outputs


def test_at16_unknown_key_sends_nothing(tmp_path):
    w = World(tmp_path, CONFIG + "surprise: 1\n")
    assert w.check() == 2
    assert w.api == [] and w.github.requests == []


def test_at17_invalid_state_untouched(tmp_path):
    w = World(tmp_path)
    w.state.write_text("{broken")
    assert w.check() == 2
    assert w.state.read_text() == "{broken"
    assert w.api == []
