# API Change Watchdog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A scheduled checker that raises a GitHub Issue when a declared API field goes missing, changes type or becomes unexpectedly null.

**Architecture:** One package, `watchdog/`. Config, field evaluation and alert state are network-free; fetch, GitHub, CLI and the two FastAPI apps are thin layers around them. GitHub Actions stores state on the `watchdog-state` branch.

**Tech Stack:** Python 3.12, httpx, PyYAML, FastAPI, uvicorn; dev: pytest, ruff. No other dependencies.

**Spec:** `docs/requirements.md` and `docs/superpowers/specs/2026-12-25-api-change-watchdog-design.md`

## Global Constraints

- `requires-python = ">=3.12"`; CI runs 3.12. MIT license. No paid services, no AI API.
- A8: no response value, body, header value, parameter value or full request URL in any output, including exception text. Never print `str(exc)` or a traceback for anything that touched a request, the env or a file's content.
- Tests use no outside network and no real GitHub account. Inject `httpx.MockTransport`, `sleep` and `now`.
- Exit codes: 0 ok, 1 confirmed problem active, 2 tool error (2 wins over 1).
- Default label `api-watchdog`, overridden by env `WATCHDOG_LABEL`. State branch `watchdog-state`.
- Commit after each task, ending with `Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>`.

## Review Focus

1. A URL that already has a query string plus `params`: both must be sent (httpx replaces the query by default). Test in Task 3.
2. A secret env value with a trailing newline or non-ASCII character: exit 2 naming the header, secret never printed. Test in Task 1.
3. `check` with a state file whose JSON is valid but the shape is wrong (`{"version":1,"endpoints":[]}`): exit 2, file unchanged. Test in Task 4.
4. An issue comment succeeds and the close fails: the retry closes without commenting twice. Test in Task 5.
5. State branch fetch fails for network or auth reasons: the workflow fails, it does not start empty. Test in Task 8.

---

### Task 1: Project setup and configuration

**Files:** Create `pyproject.toml`, `.gitignore`, `.gitattributes` (`*.sh text eol=lf`), `LICENSE`, `watchdog/__init__.py`, `watchdog/config.py`, `tests/test_config.py`

**Interfaces — Produces:**
```python
class ConfigError(Exception): ...
@dataclass(frozen=True) class Field:    path: str; segments: tuple[str | None, ...]; type: str; nullable: bool; optional: bool
@dataclass(frozen=True) class Endpoint: id: str; url: str; expected_status: int; timeout_seconds: float; headers: dict; params: dict; fields: tuple[Field, ...]; hash: str
@dataclass(frozen=True) class Config:   confirm_after: int; failure_after: int; endpoints: tuple[Endpoint, ...]
def parse_path(path: str) -> tuple[str | None, ...]      # None means "[]"
def load_config(path: str, env: Mapping[str, str]) -> Config
```
`pyproject.toml` defines the script `watchdog = "watchdog.cli:main"`, extras `dev`, pytest and ruff settings.

- [ ] Set up the venv on Python 3.12: `py -m pip install --user uv`, `py -m uv venv --python 3.12`, `py -m uv pip install -e ".[dev]"` (set `UV_LINK_MODE=copy` if hard links fail under OneDrive).
- [ ] Write the failing tests:
  - `parse_path("data[].id") == ("data", None, "id")`, `"[].id" -> (None, "id")`, `"tags[]" -> ("tags", None)`, `"a[][]" -> ("a", None, None)`.
  - `ConfigError` for paths `""`, `"a..b"`, `".a"`, `"a."`, `"a.[]"`, `"a[0]"`, `"a[]b"`, `"_endpoint"`, `"a-->b"`, and a path with a control character.
  - C2: unknown key at each level, duplicate YAML key, duplicate id, duplicate path, empty `endpoints`, empty `fields`, bad id, bad type, `version: true`, `confirm_after: 0` and `11`, `expected_status: 300`, `timeout_seconds: 61`, `nullable: "yes"`, non-string header value. Each message names the entry (`endpoints[0] 'demo-users': ...`).
  - C3: `${TOKEN}` expands in header and param values; unset or empty is an error naming the variable; `${` in `url` is an error.
  - An expanded header value with a control or non-ASCII character (trailing newline, `é`) is a `ConfigError` naming the header, never the value.
  - C4/C5: `http://example.com` and `https://u:p@example.com` rejected; `http://localhost:1` and `http://127.0.0.1` accepted.
  - No error message contains a header value, param value or URL (including a YAML syntax error on a line holding a secret: report line number only).
  - `hash` is unchanged when only the env value changes, and changes when `url`, `params` or `expected_status` changes.
- [ ] Run `pytest tests/test_config.py`: fails on import.
- [ ] Implement by hand (no pydantic, so messages never echo input). `yaml.SafeLoader` subclass that rejects duplicate keys. `bool` is not accepted where an int is wanted. Params values may be str, int or float. `hash` = sha256 of `json.dumps([url, unexpanded params, expected_status], sort_keys=True)`.
- [ ] Run tests: pass. Commit.

### Task 2: Field evaluation

**Files:** Create `watchdog/evaluate.py`, `tests/test_evaluate.py`

**Interfaces — Consumes:** `Field`, `parse_path`. **Produces:**
```python
@dataclass(frozen=True) class Result: result: str; json_type: str | None   # OK | MISSING | WRONG_TYPE | UNEXPECTED_NULL | UNVERIFIED
def evaluate(doc: object, fields: Sequence[Field]) -> dict[str, Result]     # keyed by field.path
```

- [ ] Write the failing tests: acceptance 6 to 10 by name (`test_at06_one_of_100_wrong_type` etc.); one test per row of 5.2 including `bool` against `integer`/`number` and `"5"` against `integer`; `1e5` against `integer` is `WRONG_TYPE`; one test per rule of 5.3 in order; absent intermediate with an `optional` leaf is `MISSING`; skip through a declared `data[]` `nullable` element; empty array is `UNVERIFIED`; severity order of E2; non-object root is `WRONG_TYPE`. `json_type` is the offending value's JSON type, `None` when missing.
- [ ] Run: fail. Implement as a recursive walk; "declared ancestor" means another field whose `segments` is a proper prefix of this one's. Docs are built with `json.loads` in tests so `1.0` stays a float.
- [ ] Run: pass. Commit.

### Task 3: Fetching

**Files:** Create `watchdog/fetch.py`, `tests/test_fetch.py`

**Interfaces — Consumes:** `Endpoint`. **Produces:**
```python
@dataclass(frozen=True) class Fetched: ok: bool; doc: object; reason: str | None
def fetch(endpoint: Endpoint, client: httpx.Client, sleep=time.sleep) -> Fetched
```
`reason` is only one of: `"connection error"`, `"timeout"`, `"status <code>"`, `"redirect"`, `"body too large"`, `"invalid JSON"`, `"request error"`.

- [ ] Write the failing tests with `httpx.MockTransport`: each F1 case, including `NaN`, `Infinity`, 100000 nested arrays and a 5000-digit integer; a body of exactly 5 MiB passes and one byte more fails (also gzip-encoded); redirect is not followed; 429, 500, timeout and connect error call `sleep` with 5 then 15 and make 3 requests; 404 makes 1; success on the second try is ok; a slow streamed body exceeds the total deadline; existing URL query plus params are both sent; a read or protocol error halfway through the body is `"connection error"` and is retried; method is GET.
- [ ] Run: fail. Implement with `client.stream("GET", ..., follow_redirects=False)`, merging params via `httpx.URL(url).copy_merge_params`, counting decoded bytes from `iter_bytes`, total deadline of `timeout_seconds` per attempt, `json.loads(parse_constant=...)`, catching `ValueError` and `RecursionError`, then a final `except Exception` returning `"request error"`. Never set `verify`.
- [ ] Run: pass. Commit.

### Task 4: State and alert logic

**Files:** Create `watchdog/state.py`, `tests/test_state.py`

**Interfaces — Consumes:** `Config`, `Result`, `Fetched`. **Produces:**
```python
class StateError(Exception): ...
def load_state(path: str) -> dict            # missing -> empty_state(); invalid -> StateError
def save_state(path: str, state: dict) -> None   # temp file + os.replace
def empty_state() -> dict   # {"version": 1, "endpoints": {}, "pending": [], "runs": []}
def update(state: dict, config: Config, observed: dict[str, tuple[Fetched, dict[str, Result]]], now: str, run_url: str) -> None   # mutates
def active_problems(state: dict) -> list[tuple[str, str]]     # (endpoint_id, path or "_endpoint")
```
Shapes:
- `endpoints[id]`: `hash, fails, successes, alert, checked_at, status ("OK"|"CHECK_FAILED"), reason, fields`
- `fields[path]`: `rule, kind, count, ok, unverified, result, json_type, checked_at, first_seen, alert`
- `alert`: `kind, issue (int|None), url (str|None), first_seen, latest_seen, run_url, json_type, expected`
- pending action: `op ("create"|"update"|"comment"|"close"), endpoint, path, issue (int|None), data (dict), commented (bool)`

Rules:
- A problem equal to `kind` increments `count`, else sets `kind`, `count=1`, `first_seen=now`. Any problem sets `ok=0`. Once `count >= confirm_after`: no alert -> alert + `create`; alert with another kind -> change kind + `comment`; same kind -> `update`.
- `OK` sets `kind=None, count=0`; with an alert, `ok+=1`, and once `ok >= confirm_after` -> `close` ("recovered"), alert removed.
- Every evaluated result updates `result`, `json_type` and `checked_at`. `UNVERIFIED` also increments `unverified` and leaves `kind`/`count`/`ok` alone; any other result zeroes `unverified`. `CHECK_FAILED` changes no field, but the summary and status page show that endpoint's fields as not checked this run, never their old `OK`.
- Endpoint: failure -> `fails+=1, successes=0`, alert once `fails >= failure_after`; success -> `fails=0`, close after `confirm_after` successes.
- Changed `rule` -> reset field, close "rule changed". Changed `hash` -> reset endpoint and all fields, close all "rule changed". Removed field or endpoint -> close "no longer monitored", delete entry.
- A `close` for a key replaces its unsent `create`/`update`/`comment` actions and carries `issue=None` if none is known (the executor finds it by marker). While a `create` is unsent, `update`/`comment` refresh its `data` instead of queueing.
- `runs` keeps the last 30 `{at, run_url, results}`.

- [ ] Write the failing tests: S1 to S9, acceptance 1 to 5 and 11, 12 at the pending-action level, E4 counter reaching 7 across a `CHECK_FAILED`, `OK` then `UNVERIFIED` storing `UNVERIFIED`, lowering `confirm_after` mid-streak still alerting, the coalescing rules, `runs` trimmed to 30; `load_state` on missing file, non-JSON, wrong shapes (`[]`, `{"version":2}`, `endpoints` as list, a field entry missing `count`), a directory path.
- [ ] Run: fail. Implement. `load_state` validates every key and type that `update` reads.
- [ ] Run: pass. Commit.

### Task 5: GitHub issues

**Files:** Create `watchdog/github.py`, `tests/test_github.py`, `tests/fake_github.py`

**Interfaces — Consumes:** pending actions from Task 4. **Produces:**
```python
class GitHubError(Exception): ...             # message: operation and status code only
def marker(endpoint: str, path: str) -> str   # "<!-- watchdog:<endpoint>:<path> -->"
class GitHub:
    def __init__(self, repo: str, token: str, label: str, client: httpx.Client)
    def find_open(self, marker: str) -> dict | None
    def create(self, title: str, body: str) -> dict        # {"number", "html_url"}
    def set_issue(self, number: int, title: str, body: str) -> None
    def comment(self, number: int, text: str) -> None
    def close(self, number: int) -> None
def execute(state: dict, github: GitHub) -> list[str]      # error strings; [] when all sent
```
`tests/fake_github.py`: an in-memory `MockTransport` handler for those REST calls, with switches to fail an operation; authors created issues as `github-actions[bot]`.

Title: `[<endpoint>] <path>: <KIND>`; endpoint alert `[<endpoint>] endpoint: CHECK_FAILED`. Body: marker, then A7's rows. A kind change refreshes title and body as well as commenting. A 410 or 404 on an existing issue (deleted) drops the action; 403, 5xx and network errors keep it pending.

- [ ] Write the failing tests: A2 marker; A3 ignores wrong author, missing label, pull requests, closed issues, and paginates past 100; A7 body content; adopting an existing issue instead of creating; `alert.issue` and `url` set; `close` comments then closes; Review Focus 4; a deleted issue does not block its key; a failed action stays pending, later actions for the same key are skipped, other keys proceed; `close` with `issue=None` and no match is dropped; label from constructor used in both search and create; error strings contain no token or URL.
- [ ] Run: fail. Implement. List with `GET /repos/{repo}/issues?state=open&labels=...&per_page=100&page=N` (not the search API, its index lags).
- [ ] Run: pass. Commit.

### Task 6: Command line, summary and acceptance tests

**Files:** Create `watchdog/cli.py`, `watchdog/report.py`, `tests/test_cli.py`, `tests/test_acceptance.py`, `watchdog.demo.yml`

**Interfaces — Consumes:** all above. **Produces:**
```python
def main(argv: list[str] | None = None, *, env=None, transport=None, sleep=time.sleep, now=None) -> int
def summary(state: dict, errors: list[str]) -> str     # markdown: endpoint | field | result | warnings
```
`transport` serves both the checked APIs and GitHub in tests.

Order for `check`: load config, load state, require GitHub settings if `GITHUB_ACTIONS=true` (not for `--dry-run`), fetch and evaluate, `update`, `execute`, `save_state`. `--dry-run` runs `update` on a deep copy, prints the would-be actions, sends and saves nothing. `run_url` = `{GITHUB_SERVER_URL}/{GITHUB_REPOSITORY}/actions/runs/{GITHUB_RUN_ID}` or `"local run"`. Summary goes to stdout and `GITHUB_STEP_SUMMARY`; escape `|` in cells. Warnings: unverified >= 7, pending GitHub actions.

- [ ] Write the failing tests: `validate` exit 0/2; acceptance 1 to 5 and 11 to 17 end to end through `main` with the fake transports (15 greps stdout, stderr, state file, summary file, issue bodies and comments, captured logs for a planted token, param, header and response value); A9 exit 2 then retried; T4 save failure then no duplicate; local mode per design decision 1; Actions without token exits 2 with zero requests; F4; `--dry-run` leaves no state file, makes no GitHub call and needs no token even in Actions; a `CHECK_FAILED` run shows no field as `OK` in the summary; an unexpected exception prints only its class name and exits 2.
- [ ] Run: fail. Implement with `argparse`; set the `httpx` and `httpcore` loggers to WARNING.
- [ ] Run: pass. Commit.

### Task 7: Demo API and status page

**Files:** Create `watchdog/demo_api.py`, `watchdog/web.py`, `tests/test_web.py`

**Interfaces — Produces:** `watchdog.demo_api:app`, `watchdog.web:app`; `status(state: dict | None) -> dict`. State path from env `WATCHDOG_STATE` (default `state.json`).

- [ ] Write the failing tests (`fastapi.testclient`): each `DEMO_MODE` yields its expected result through `evaluate` with `watchdog.demo.yml`; P1 columns; P2 equals the data behind P1; POST is 405; a path `<script>` is escaped; a non-`https://` issue URL is not linked; missing file says "No checks yet"; invalid file says "State file is invalid" and is unchanged; E4 warning shown; fields of a `CHECK_FAILED` endpoint show as not checked.
- [ ] Run: fail. Implement; HTML built with `html.escape`, no template engine.
- [ ] Run: pass. Commit.
- [ ] Manual: start both with uvicorn (default host 127.0.0.1) via the Browser pane and screenshot each demo mode's status page.

### Task 8: Workflows and state branch

**Files:** Create `.github/scripts/state.sh`, `.github/workflows/{ci,watch,demo}.yml`, `tests/test_workflows.py`

**Interfaces:** `state.sh pull <file>` and `state.sh push <file>`, run inside a clone with remote `origin`.

- `pull`: `git ls-remote --exit-code origin refs/heads/watchdog-state`; exit 2 from git means start empty, any other failure fails the script. Branch present but file absent also means start empty.
- `push`: no file or unchanged tree -> exit 0; commit with a temporary index (never touching the checkout); set a git identity in the script (runners have none); on rejection refetch, rebuild on the new tip replacing only this file, retry 5 times.
- `watch.yml` and `demo.yml`: pull; run `watchdog validate` as its own step with the same env; run check with `code=0; watchdog check ... || code=$?`; push state; then fail unless the code is 0 or 1 (G4). `concurrency: {group: ${{ github.workflow }}, cancel-in-progress: false}`.
- `demo.yml` input `mode` (choice of the six), state file `demo-state.json`, `WATCHDOG_LABEL: api-watchdog-demo`. `mode` reaches the script through `env:`, and the job waits for the API to answer before checking.
- `ci.yml`: `ruff check` and `pytest` on 3.12, `push` and `pull_request`, no secrets.

- [ ] Write the failing tests: parse the YAML and assert cron, triggers, the validate step and the 0-or-1 exit gate, exact permissions (G1), concurrency (G2), no `secrets.` or `pull_request_target` in PR-triggered workflows (G3); run `state.sh` against a local bare repo: first run, round trip, unchanged, `demo-state.json` preserving `state.json` (including pulling a file the existing branch lacks), rejected push retried, unreachable remote fails (Review Focus 5). Locate Git Bash explicitly on Windows (PATH may give the WSL stub). Skip when absent only locally; fail if `CI` is set.
- [ ] Run: fail. Implement. Run: pass. Commit.

### Task 9: Real example, README, checklist

**Files:** Create `watchdog.yml`, `README.md`, `docs/manual-checklist.md`

- [ ] Pick a public no-key API (Open-Meteo is the first candidate): read its terms online, confirm non-commercial daily use is allowed, call it, declare fields. Run `watchdog check --config watchdog.yml --state state.json --dry-run`; expect every field `OK`.
- [ ] Write the README with every item in section 14 and the two limitations from the design note; time the quick start from a fresh clone (under 10 minutes).
- [ ] Write the manual checklist: real issue created and closed via `demo.yml`, screenshot added, CI green on main, schedule re-enable steps, secret added to `watch.yml`. Mark these as needing the user's GitHub repository.
- [ ] Run `ruff check` and `pytest`: pass. `watchdog validate` on both configs: exit 0. Commit.
