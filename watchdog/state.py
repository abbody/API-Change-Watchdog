"""Counts, alerts and pending GitHub actions (requirements sections 7 and 9). No response data."""

import json
import os

from watchdog.config import Config

PROBLEMS = ("MISSING", "WRONG_TYPE", "UNEXPECTED_NULL")
ENDPOINT = "_endpoint"
KEPT_RUNS = 30

_OPT_STR = (str, type(None))
_OPT_INT = (int, type(None))
_ALERT = {"kind": str, "issue": _OPT_INT, "url": _OPT_STR, "first_seen": str, "latest_seen": str,
          "run_url": str, "json_type": _OPT_STR, "expected": str, "reason": _OPT_STR}
_OPT_ALERT = (dict, type(None))
_FIELD = {"rule": str, "kind": _OPT_STR, "count": int, "ok": int, "unverified": int, "result": _OPT_STR,
          "json_type": _OPT_STR, "checked_at": _OPT_STR, "first_seen": _OPT_STR, "alert": _OPT_ALERT}
_ENDPOINT = {"hash": str, "fails": int, "successes": int, "alert": _OPT_ALERT, "checked_at": _OPT_STR,
             "status": _OPT_STR, "reason": _OPT_STR, "first_failure": _OPT_STR, "fields": dict}
_ACTION = {"op": str, "endpoint": str, "path": str, "issue": _OPT_INT, "data": dict, "commented": bool}


class StateError(Exception):
    pass


def empty_state() -> dict:
    return {"version": 1, "endpoints": {}, "pending": [], "runs": []}


def _check(value, shape: dict) -> None:
    if not isinstance(value, dict) or any(k not in value or not isinstance(value[k], t)
                                          for k, t in shape.items()):
        raise StateError("state file has an unexpected shape")


def _check_alert(alert) -> None:
    if alert is not None:
        _check(alert, _ALERT)


def load_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError, RecursionError):
        raise StateError(f"cannot read state file {path}") from None
    _check(state, {"version": int, "endpoints": dict, "pending": list, "runs": list})
    if state["version"] != 1:
        raise StateError("unsupported state version")
    for endpoint in state["endpoints"].values():
        _check(endpoint, _ENDPOINT)
        _check_alert(endpoint["alert"])
        for field in endpoint["fields"].values():
            _check(field, _FIELD)
            _check_alert(field["alert"])
    for action in state["pending"]:
        _check(action, _ACTION)
        if action["op"] == "close":
            _check(action["data"], {"reason": str})
        elif action["op"] in ("create", "update", "comment"):
            _check(action["data"], {k: t for k, t in _ALERT.items() if k not in ("issue", "url")})
        else:
            raise StateError("unknown pending action")
    for run in state["runs"]:
        _check(run, {"at": str, "run_url": str, "results": dict})
    return state


def save_state(path: str, state: dict) -> None:
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(temporary, path)


def active_problems(state: dict) -> list[tuple[str, str]]:
    found = []
    for endpoint_id, endpoint in state["endpoints"].items():
        if endpoint["alert"]:
            found.append((endpoint_id, ENDPOINT))
        found += [(endpoint_id, path) for path, f in endpoint["fields"].items() if f["alert"]]
    return found


def _queue(state: dict, op: str, endpoint: str, path: str, alert: dict, reason: str = "") -> None:
    """Add a GitHub action, folding it into any action for the same key that was never sent."""
    mine = [a for a in state["pending"] if (a["endpoint"], a["path"]) == (endpoint, path)]
    issue = alert["issue"]
    if op == "close":
        data = {"reason": reason}
        for action in mine:
            if action["op"] != "close":
                state["pending"].remove(action)
        if any(a["op"] == "close" and a["issue"] == issue for a in mine):
            return
    else:
        data = {k: v for k, v in alert.items() if k not in ("issue", "url")}
        unsent = {a["op"]: a for a in mine}
        folded = unsent.get("create") or unsent.get("comment")
        if folded or (op == "update" and "update" in unsent):
            (folded or unsent["update"])["data"] = data
            return
        if op == "comment" and "update" in unsent:
            state["pending"].remove(unsent["update"])
    state["pending"].append({"op": op, "endpoint": endpoint, "path": path, "issue": issue,
                             "data": data, "commented": False})


def _new_alert(kind, first_seen, now, run_url, json_type, expected, reason=None) -> dict:
    return {"kind": kind, "issue": None, "url": None, "first_seen": first_seen, "latest_seen": now,
            "run_url": run_url, "json_type": json_type, "expected": expected, "reason": reason}


def _close(state, endpoint_id, path, holder, reason):
    if holder["alert"]:
        _queue(state, "close", endpoint_id, path, holder["alert"], reason)
        holder["alert"] = None


def _close_all(state, endpoint_id, endpoint, reason):
    _close(state, endpoint_id, ENDPOINT, endpoint, reason)
    for path, field in endpoint["fields"].items():
        _close(state, endpoint_id, path, field, reason)


def _fetch_result(state, endpoint_id, endpoint, spec, fetched, config, now, run_url):
    endpoint.update(checked_at=now, status="OK" if fetched.ok else "CHECK_FAILED", reason=fetched.reason)
    alert = endpoint["alert"]
    if fetched.ok:
        endpoint["fails"] = 0
        if alert:
            endpoint["successes"] += 1
            if endpoint["successes"] >= config.confirm_after:
                _close(state, endpoint_id, ENDPOINT, endpoint, "recovered")
                endpoint["successes"] = 0
        return
    endpoint["fails"] += 1
    endpoint["successes"] = 0
    if endpoint["fails"] == 1:
        endpoint["first_failure"] = now
    if alert:
        alert.update(latest_seen=now, reason=fetched.reason)
        _queue(state, "update", endpoint_id, ENDPOINT, alert)
    elif endpoint["fails"] >= config.failure_after:
        alert = _new_alert("CHECK_FAILED", endpoint["first_failure"], now, run_url, None,
                           f"status {spec.expected_status}", fetched.reason)
        endpoint["alert"] = alert
        _queue(state, "create", endpoint_id, ENDPOINT, alert)


def _field_result(state, endpoint_id, spec, field, result, config, now, run_url):
    field.update(result=result.result, json_type=result.json_type, checked_at=now)
    if result.result == "UNVERIFIED":
        field["unverified"] += 1
        return
    field["unverified"] = 0
    alert = field["alert"]
    if result.result == "OK":
        field.update(kind=None, count=0)
        if alert:
            field["ok"] += 1
            if field["ok"] >= config.confirm_after:
                _close(state, endpoint_id, spec.path, field, "recovered")
                field["ok"] = 0
        return
    field["ok"] = 0
    if result.result == field["kind"]:
        field["count"] += 1
    else:
        field.update(kind=result.result, count=1, first_seen=now)
    if field["count"] < config.confirm_after:
        return
    if not alert:
        field["alert"] = alert = _new_alert(result.result, field["first_seen"], now, run_url,
                                            result.json_type, spec.type)
        _queue(state, "create", endpoint_id, spec.path, alert)
        return
    op = "comment" if alert["kind"] != result.result else "update"
    alert.update(kind=result.result, latest_seen=now, json_type=result.json_type)
    _queue(state, op, endpoint_id, spec.path, alert)


def update(state: dict, config: Config, observed: dict, now: str, run_url: str) -> None:
    """Fold one run into the state. observed: {endpoint_id: (Fetched, {path: Result})}."""
    endpoints = state["endpoints"]
    for gone in set(endpoints) - {e.id for e in config.endpoints}:
        _close_all(state, gone, endpoints.pop(gone), "no longer monitored")

    summary = {}
    for spec in config.endpoints:
        endpoint = endpoints.get(spec.id)
        if endpoint:
            for path in set(endpoint["fields"]) - {f.path for f in spec.fields}:
                _close(state, spec.id, path, endpoint["fields"].pop(path), "no longer monitored")
            if endpoint["hash"] != spec.hash:
                _close_all(state, spec.id, endpoint, "rule changed")
                endpoint = None
        if not endpoint:
            endpoint = endpoints[spec.id] = {
                "hash": spec.hash, "fails": 0, "successes": 0, "alert": None, "checked_at": None,
                "status": None, "reason": None, "first_failure": None, "fields": {}}

        fetched, results = observed[spec.id]
        _fetch_result(state, spec.id, endpoint, spec, fetched, config, now, run_url)

        for item in spec.fields:
            rule = f"{item.type}|{item.optional}|{item.nullable}"
            field = endpoint["fields"].get(item.path)
            if field and field["rule"] != rule:
                _close(state, spec.id, item.path, field, "rule changed")
                field = None
            if not field:
                field = endpoint["fields"][item.path] = {
                    "rule": rule, "kind": None, "count": 0, "ok": 0, "unverified": 0, "result": None,
                    "json_type": None, "checked_at": None, "first_seen": None, "alert": None}
            if fetched.ok:
                _field_result(state, spec.id, item, field, results[item.path], config, now, run_url)

        summary[spec.id] = ({p: r.result for p, r in results.items()} if fetched.ok
                            else {ENDPOINT: "CHECK_FAILED"})

    state["runs"] = [*state["runs"], {"at": now, "run_url": run_url, "results": summary}][-KEPT_RUNS:]
