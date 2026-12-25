"""Send pending alert actions to GitHub Issues (requirements section 8)."""

import re

import httpx

from watchdog.state import ENDPOINT

BOT = "github-actions[bot]"
_MARKER = re.compile(r"<!-- watchdog:([a-z0-9-]+):(.+?) -->")


class GitHubError(Exception):
    def __init__(self, operation: str, status: int | None = None):
        super().__init__(f"GitHub {operation} failed" + (f" (status {status})" if status else ""))
        self.status = status


class IssueGone(GitHubError):
    """The issue was deleted or moved, so there is nothing left to do to it."""


def marker(endpoint: str, path: str) -> str:
    return f"<!-- watchdog:{endpoint}:{path} -->"


class GitHub:
    def __init__(self, repo: str, token: str, label: str, client: httpx.Client,
                 api_url: str = "https://api.github.com"):
        self._base = f"{api_url}/repos/{repo}/issues"
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        self._label = label
        self._client = client

    def _call(self, operation: str, method: str, suffix: str = "", **kwargs):
        try:
            response = self._client.request(method, self._base + suffix, headers=self._headers,
                                            timeout=30, **kwargs)
            if suffix and response.status_code in (301, 404, 410):
                raise IssueGone(operation, response.status_code)
            if not response.is_success:
                raise GitHubError(operation, response.status_code)
            return response.json()
        except GitHubError:
            raise
        except Exception:  # the message could hold the token
            raise GitHubError(operation) from None

    def list_open(self):
        """Open issues that count (A3): ours by label and written by the Actions bot."""
        # Listing, not the search API: its index lags and would allow duplicates.
        page = 1
        while True:
            issues = self._call("search", "GET", params={
                "state": "open", "labels": self._label, "per_page": 100, "page": page})
            for issue in issues:
                if ("pull_request" not in issue and (issue["user"] or {}).get("login") == BOT
                        and any(label["name"] == self._label for label in issue["labels"])):
                    yield issue
            if len(issues) < 100:
                return
            page += 1

    def find_open(self, wanted: str) -> dict | None:
        return next((i for i in self.list_open() if wanted in (i["body"] or "")), None)

    def create(self, title: str, body: str) -> dict:
        return self._call("create", "POST", json={"title": title, "body": body, "labels": [self._label]})

    def set_issue(self, number: int, title: str, body: str) -> None:
        self._call("edit", "PATCH", f"/{number}", json={"title": title, "body": body})

    def comment(self, number: int, text: str) -> None:
        self._call("comment", "POST", f"/{number}/comments", json={"body": text})

    def close(self, number: int) -> None:
        self._call("close", "PATCH", f"/{number}", json={"state": "closed"})


def _render(endpoint: str, path: str, data: dict) -> tuple[str, str]:
    field = "endpoint" if path == ENDPOINT else path
    title = f"[{endpoint}] {field}: {data['kind']}"
    observed = data["kind"] + (f" ({data['reason']})" if data["reason"] else "")
    rows = [
        ("Endpoint", endpoint),
        ("Field", "`" + field.replace("`", "'") + "`"),  # code span: no @mentions
        ("Expected status" if path == ENDPOINT else "Expected type", data["expected"]),
        ("Observed result", observed),
        ("Observed JSON type", data["json_type"] or "none"),
        ("First detected (UTC)", data["first_seen"]),
        ("Latest detected (UTC)", data["latest_seen"]),
        ("Created by run", data["run_url"]),
    ]
    table = "\n".join(f"| {name} | {str(value).replace('|', chr(92) + '|')} |" for name, value in rows)
    return title, f"{marker(endpoint, path)}\n\n| | |\n|---|---|\n{table}\n"


def _alert(state: dict, endpoint: str, path: str) -> dict | None:
    holder = state["endpoints"].get(endpoint)
    if holder and path != ENDPOINT:
        holder = holder["fields"].get(path)
    return holder["alert"] if holder else None


def _send(state: dict, github: GitHub, action: dict) -> None:
    endpoint, path, op = action["endpoint"], action["path"], action["op"]
    alert = _alert(state, endpoint, path)
    number = action["issue"]
    if number is None and op != "close" and alert:
        number = alert["issue"]
    found = None
    if number is None:
        found = github.find_open(marker(endpoint, path))
        number = found["number"] if found else None

    if op == "close":
        if number is None:
            return
        if not action["commented"]:
            github.comment(number, action["data"]["reason"])
            action["commented"] = True
        github.close(number)
        return

    title, body = _render(endpoint, path, action["data"])
    if op == "create":
        if number is None:
            found = github.create(title, body)
        else:
            github.set_issue(number, title, body)
        if alert and found:
            alert.update(issue=found["number"], url=found["html_url"])
    elif number is not None:
        github.set_issue(number, title, body)
        if op == "comment":
            github.comment(number, f"The problem changed. Now observed: {action['data']['kind']}")


def close_orphans(state: dict, github: GitHub, confirm_after: int) -> list[str]:
    """Queue a close for an open issue the state has no alert for, once its field has recovered.

    That happens when the state was not saved after the issue was created.
    """
    try:
        issues = list(github.list_open())
    except GitHubError as error:
        return [str(error)]
    pending = {(a["endpoint"], a["path"]) for a in state["pending"]}
    for issue in issues:
        found = _MARKER.match(issue["body"] or "")
        if not found or found.groups() in pending:
            continue
        endpoint, path = found.groups()
        holder = state["endpoints"].get(endpoint)
        streak = "successes"
        if holder and path != ENDPOINT:
            holder, streak = holder["fields"].get(path), "ok"
        if holder and not holder["alert"] and holder[streak] >= confirm_after:
            state["pending"].append({"op": "close", "endpoint": endpoint, "path": path,
                                     "issue": issue["number"], "data": {"reason": "recovered"},
                                     "commented": False})
    return []


def execute(state: dict, github: GitHub) -> list[str]:
    """Send what can be sent. Failed actions stay pending; later ones for the same key wait."""
    errors, blocked = [], set()
    for action in list(state["pending"]):
        key = (action["endpoint"], action["path"])
        if key in blocked:
            continue
        try:
            _send(state, github, action)
        except IssueGone:
            pass
        except GitHubError as error:
            errors.append(f"[{key[0]}] {key[1]}: {error}")
            blocked.add(key)
            continue
        state["pending"].remove(action)
    return errors
