"""In-memory stand-in for the GitHub REST calls the tool makes."""

import json

import httpx

BOT = "github-actions[bot]"


class FakeGitHub:
    def __init__(self):
        self.issues: list[dict] = []
        self.fail: dict[str, int] = {}  # operation -> status code
        self.requests: list[httpx.Request] = []

    def add(self, body="", labels=("api-watchdog",), author=BOT, state="open", **extra):
        number = len(self.issues) + 1
        issue = {"number": number, "title": "", "body": body, "labels": [{"name": n} for n in labels],
                 "user": {"login": author}, "state": state, "comments": [],
                 "html_url": f"https://github.com/o/r/issues/{number}", **extra}
        self.issues.append(issue)
        return issue

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        parts = request.url.path.strip("/").split("/")[3:]  # after repos/o/r
        data = json.loads(request.content) if request.content else {}
        if request.method == "GET":
            op = "list"
        elif len(parts) == 1:
            op = "create"
        elif len(parts) == 3:
            op = "comment"
        else:
            op = "close" if data.get("state") == "closed" else "edit"
        if op in self.fail:
            return httpx.Response(self.fail[op], json={"message": "secret-in-github-error"})
        if op == "list":
            label = request.url.params["labels"]
            page, size = int(request.url.params["page"]), int(request.url.params["per_page"])
            found = [i for i in self.issues
                     if i["state"] == "open" and label in [x["name"] for x in i["labels"]]]
            return httpx.Response(200, json=found[(page - 1) * size : page * size])
        if op == "create":
            issue = self.add(data["body"], tuple(data["labels"]))
            issue["title"] = data["title"]
            return httpx.Response(201, json=issue)
        number = int(parts[1])
        if number > len(self.issues):
            return httpx.Response(410)
        issue = self.issues[number - 1]
        if op == "comment":
            issue["comments"].append(data["body"])
            return httpx.Response(201, json={})
        issue.update(data)
        return httpx.Response(200, json=issue)

    def open(self):
        return [i for i in self.issues if i["state"] == "open"]

    def writes(self):
        return [r for r in self.requests if r.method != "GET"]
