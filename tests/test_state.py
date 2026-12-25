import json

import pytest

from watchdog.config import Config, Endpoint, Field, parse_path
from watchdog.evaluate import Result
from watchdog.fetch import Fetched
from watchdog.state import StateError, active_problems, empty_state, load_state, save_state, update


def field(path="a", type="string", nullable=False, optional=False):
    return Field(path, parse_path(path), type, nullable, optional)


def config(fields=None, confirm=2, failure=3, hash="h1", endpoints=None):
    ep = Endpoint("e", "https://x.example.test", 200, 10, {}, {}, fields or (field(),), hash)
    return Config(confirm, failure, (ep,) if endpoints is None else endpoints)


class Sim:
    def __init__(self):
        self.state = empty_state()
        self.n = 0

    def run(self, outcome="OK", cfg=None):
        """outcome: a field result, or "FAIL" for a failed fetch. Returns ops queued by this run."""
        cfg = cfg or config()
        self.n += 1
        observed = {
            e.id: (Fetched(False, reason="status 500"), {}) if outcome == "FAIL"
            else (Fetched(True), {f.path: Result(outcome, "x") for f in e.fields})
            for e in cfg.endpoints
        }
        update(self.state, cfg, observed, f"t{self.n}", f"run{self.n}")
        ops = [(a["op"], a["path"]) for a in self.state["pending"]]
        self.sent = self.state["pending"]
        self.state["pending"] = []  # pretend they were sent
        for a in self.sent:
            if a["op"] == "create":
                self.alert(a["path"])["issue"] = 7
        return ops

    def alert(self, path="a"):
        e = self.state["endpoints"]["e"]
        return e["alert"] if path == "_endpoint" else e["fields"][path]["alert"]

    def runs(self, *outcomes, cfg=None):
        return [self.run(o, cfg) for o in outcomes]


def test_at01_missing_once():
    assert Sim().runs("MISSING", "OK", "OK") == [[], [], []]


def test_at02_to_at04():
    s = Sim()
    assert s.runs("MISSING", "MISSING") == [[], [("create", "a")]]
    assert s.run("MISSING") == [("update", "a")]  # body only: no new issue, no comment
    assert s.alert()["first_seen"] == "t1"
    assert s.alert()["latest_seen"] == "t3"
    assert s.alert()["run_url"] == "run2"
    assert s.run("OK") == []
    assert s.run("OK") == [("close", "a")]
    assert s.sent[0]["issue"] == 7 and s.sent[0]["data"]["reason"] == "recovered"
    assert s.alert() is None


def test_at05_unverified_does_not_reset():
    s = Sim()
    assert s.runs("MISSING", "UNVERIFIED", "MISSING") == [[], [], [("create", "a")]]


def test_check_failed_does_not_reset_field_counts():
    assert Sim().runs("MISSING", "FAIL", "MISSING")[-1] == [("create", "a")]


def test_s2_different_problem():
    s = Sim()
    s.runs("MISSING", "MISSING")
    assert s.run("WRONG_TYPE") == []
    assert s.alert()["kind"] == "MISSING"
    assert s.run("WRONG_TYPE") == [("comment", "a")]
    assert s.alert()["kind"] == "WRONG_TYPE" and s.alert()["issue"] == 7
    assert s.runs("OK", "OK")[-1] == [("close", "a")]


def test_s3_ok_streak_broken_by_problem():
    s = Sim()
    s.runs("MISSING", "MISSING", "OK", "MISSING", "OK")
    assert s.alert() is not None


def test_at11_at12_endpoint():
    s = Sim()
    assert s.runs("FAIL", "FAIL") == [[], []]
    assert s.run("FAIL") == [("create", "_endpoint")]
    assert s.run("FAIL") == [("update", "_endpoint")]
    assert active_problems(s.state) == [("e", "_endpoint")]
    assert s.run("OK") == []
    assert s.run("FAIL") == [("update", "_endpoint")]  # success streak restarts
    assert s.runs("OK", "OK")[-1] == [("close", "_endpoint")]
    assert s.runs("FAIL", "FAIL") == [[], []]  # failure count was reset


def test_unverified_is_stored_not_stale_ok():
    s = Sim()
    s.runs("OK", "UNVERIFIED")
    f = s.state["endpoints"]["e"]["fields"]["a"]
    assert (f["result"], f["checked_at"]) == ("UNVERIFIED", "t2")


def test_e4_counts_successful_fetches():
    s = Sim()
    s.runs(*["UNVERIFIED"] * 6, "FAIL", "UNVERIFIED")
    assert s.state["endpoints"]["e"]["fields"]["a"]["unverified"] == 7
    s.run("OK")
    assert s.state["endpoints"]["e"]["fields"]["a"]["unverified"] == 0


def test_lowering_confirm_after_mid_streak_still_alerts():
    s = Sim()
    s.runs("MISSING", "MISSING", cfg=config(confirm=5))
    assert s.run("MISSING", config(confirm=2)) == [("create", "a")]


@pytest.mark.parametrize("changed", [field(type="integer"), field(nullable=True), field(optional=True)])
def test_s7_rule_change(changed):
    s = Sim()
    s.runs("MISSING", "MISSING")
    assert s.run("MISSING", config((changed,))) == [("close", "a")]
    assert s.sent[0]["data"]["reason"] == "rule changed"
    assert s.run("MISSING", config((changed,))) == [("create", "a")]  # counting restarted


def test_s8_removed_field_and_endpoint():
    two = config((field(), field("b")))
    s = Sim()
    s.runs("MISSING", "MISSING", cfg=two)
    assert s.run("MISSING") == [("close", "b"), ("update", "a")]
    assert s.sent[0]["data"]["reason"] == "no longer monitored"
    assert s.run("OK", config(endpoints=())) == [("close", "a")]
    assert s.state["endpoints"] == {}


def test_s9_endpoint_change():
    s = Sim()
    s.runs("FAIL", "FAIL", "FAIL")
    assert s.run("FAIL", config(hash="h2")) == [("close", "_endpoint")]
    assert s.sent[0]["data"]["reason"] == "rule changed"
    assert s.state["endpoints"]["e"]["fails"] == 1


def keep(state, outcome, cfg):
    observed = {"e": (Fetched(True), {"a": Result(outcome, "x")})}
    update(state, cfg, observed, "t", "r")
    return [(a["op"], a["issue"]) for a in state["pending"]]


def test_unsent_actions_coalesce():
    cfg, state = config(confirm=1), empty_state()
    assert keep(state, "MISSING", cfg) == [("create", None)]
    assert keep(state, "WRONG_TYPE", cfg) == [("create", None)]
    assert state["pending"][0]["data"]["kind"] == "WRONG_TYPE"
    assert keep(state, "OK", cfg) == [("close", None)]  # the create may have half-succeeded
    assert keep(state, "OK", cfg) == [("close", None)]


def test_unsent_comment_and_update():
    cfg, state = config(confirm=1), empty_state()
    keep(state, "MISSING", cfg)
    state["pending"] = []
    state["endpoints"]["e"]["fields"]["a"]["alert"]["issue"] = 3
    assert keep(state, "MISSING", cfg) == [("update", 3)]
    assert keep(state, "MISSING", cfg) == [("update", 3)]
    assert keep(state, "WRONG_TYPE", cfg) == [("comment", 3)]
    assert keep(state, "WRONG_TYPE", cfg) == [("comment", 3)]
    assert keep(state, "OK", cfg) == [("close", 3)]


def test_runs_trimmed_to_30():
    s = Sim()
    s.runs(*["OK"] * 35)
    assert [len(s.state["runs"]), s.state["runs"][-1]["at"]] == [30, "t35"]


def test_round_trip(tmp_path):
    s = Sim()
    s.runs("MISSING", "MISSING", "FAIL")
    path = str(tmp_path / "state.json")
    save_state(path, s.state)
    assert load_state(path) == s.state
    assert load_state(str(tmp_path / "none.json")) == empty_state()


def bad_states():
    s = Sim()
    s.runs("MISSING", "MISSING")
    good = json.dumps(s.state)
    no_count = json.loads(good)
    del no_count["endpoints"]["e"]["fields"]["a"]["count"]
    bad_alert = json.loads(good)
    bad_alert["endpoints"]["e"]["fields"]["a"]["alert"] = {"issue": "x"}
    bad_pending = json.loads(good)
    bad_pending["pending"] = [{"op": "explode"}]
    return ["", "nope", "[]", '{"version": 2, "endpoints": {}, "pending": [], "runs": []}',
            '{"version": 1, "endpoints": [], "pending": [], "runs": []}',
            json.dumps(no_count), json.dumps(bad_alert), json.dumps(bad_pending), "[" * 100000]


@pytest.mark.parametrize("text", bad_states())
def test_invalid_state(tmp_path, text):
    path = tmp_path / "state.json"
    path.write_text(text)
    with pytest.raises(StateError):
        load_state(str(path))


def test_unreadable_state(tmp_path):
    with pytest.raises(StateError):
        load_state(str(tmp_path))


@pytest.mark.parametrize("failure", [1, 3])
def test_endpoint_alert_first_detection_is_first_failure(tmp_path, failure):
    s = Sim()
    s.runs(*["FAIL"] * failure, cfg=config(failure=failure))
    assert s.alert("_endpoint")["first_seen"] == "t1"
    assert s.state["endpoints"]["e"]["first_failure"] == "t1"
    path = str(tmp_path / "s.json")
    del s.state["endpoints"]["e"]["first_failure"]
    save_state(path, s.state)
    with pytest.raises(StateError):
        load_state(path)
