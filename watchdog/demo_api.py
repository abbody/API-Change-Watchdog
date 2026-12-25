"""A tiny API that breaks on demand: DEMO_MODE=ok|missing|type|null|empty|error."""

import os

from fastapi import FastAPI, HTTPException

app = FastAPI()


@app.get("/users")
def users():
    mode = os.environ.get("DEMO_MODE", "ok")
    if mode == "error":
        raise HTTPException(500, "demo failure")
    data = [{"id": 1, "email": "ada@example.test", "phone": "555-0100"},
            {"id": 2, "email": None}]
    if mode == "missing":
        for user in data:
            del user["email"]
    elif mode == "type":
        data[0]["id"] = "1"
    elif mode == "null":
        data[0]["id"] = None
    elif mode == "empty":
        data = []
    return {"data": data}
