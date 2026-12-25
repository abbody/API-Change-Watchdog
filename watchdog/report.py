"""One view of the state, shared by the run summary and the status page."""

from watchdog.state import ENDPOINT

UNVERIFIED_WARNING = 7


def rows(state: dict) -> list[dict]:
    out = []
    for endpoint_id, endpoint in state["endpoints"].items():
        failed = endpoint["status"] == "CHECK_FAILED"

        def row(field, result, checked_at, alert, warnings, endpoint_id=endpoint_id):
            out.append({"endpoint": endpoint_id, "field": field, "result": result, "checked_at": checked_at,
                        "warnings": warnings, "issue_url": alert["url"] if alert else None})

        if failed or endpoint["alert"]:
            result = f"CHECK_FAILED ({endpoint['reason']})" if failed else "OK"
            warnings = ["alert open"] if endpoint["alert"] else []
            row("endpoint", result, endpoint["checked_at"], endpoint["alert"], warnings)
        for path, field in endpoint["fields"].items():
            warnings = []
            if field["unverified"] >= UNVERIFIED_WARNING:
                warnings.append(f"unverified for {field['unverified']} fetches")
            if field["alert"]:
                warnings.append(f"alert open: {field['alert']['kind']}")
            # After a failed fetch the last result is history, not the current answer.
            result = "not checked" if failed else field["result"]
            row(path, result, field["checked_at"], field["alert"], warnings)
    return out


def planned(state: dict) -> list[str]:
    """The pending GitHub actions that a person would notice, as text."""
    return [f"would {a['op']}: [{a['endpoint']}] {'endpoint' if a['path'] == ENDPOINT else a['path']}"
            for a in state["pending"] if a["op"] != "update"]


def summary(state: dict, errors: list[str]) -> str:
    def cell(value):
        return str(value).replace("|", "\\|")

    lines = ["| Endpoint | Field | Result | Warnings |", "|---|---|---|---|"]
    lines += [f"| {cell(r['endpoint'])} | {cell(r['field'])} | {cell(r['result'])} | "
              f"{cell('; '.join(r['warnings']))} |" for r in rows(state)]
    lines += [""] + [f"- {error}" for error in errors]
    return "\n".join(lines) + "\n"
