"""Read-only status page: uvicorn watchdog.web:app (binds 127.0.0.1 by default)."""

import os
from html import escape

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from watchdog.report import rows
from watchdog.state import StateError, load_state

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def status() -> dict:
    path = os.environ.get("WATCHDOG_STATE", "state.json")
    try:
        checks = rows(load_state(path))
    except StateError:
        return {"message": "State file is invalid", "checks": []}
    return {"message": None if checks else "No checks yet", "checks": checks}


@app.get("/api/status")
def api_status():
    return status()


STYLE = """
:root { color-scheme: light dark; background: Canvas; color: CanvasText; }
body { font: 15px/1.5 system-ui, sans-serif; margin: 2rem; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: .4rem .8rem; border-bottom: 1px solid #8884; }
.bad { color: #c62828; font-weight: 600; } .good { color: #2e7d32; }
"""


def _row(check: dict) -> str:
    result = str(check["result"])
    neutral = result in ("UNVERIFIED", "not checked", "None")
    tone = "good" if result == "OK" else "" if neutral else "bad"
    url = check["issue_url"]
    link = f'<a href="{escape(url)}">issue</a>' if url and url.startswith("https://") else ""
    cells = [escape(check["endpoint"]), f"<code>{escape(check['field'])}</code>",
             f'<span class="{tone}">{escape(result)}</span>', escape(check["checked_at"] or "never"),
             escape("; ".join(check["warnings"])), link]
    return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


@app.get("/", response_class=HTMLResponse)
def page():
    data = status()
    if data["message"]:
        body = f"<p>{escape(data['message'])}</p>"
    else:
        head = "".join(f"<th>{h}</th>" for h in
                       ("Endpoint", "Field", "Latest result", "Last checked (UTC)", "Warnings", "Issue"))
        body = f"<table><tr>{head}</tr>{''.join(map(_row, data['checks']))}</table>"
    return (f'<!doctype html><html lang="en"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>API Change Watchdog</title><style>{STYLE}</style>"
            f"<h1>API Change Watchdog</h1>{body}</html>")
