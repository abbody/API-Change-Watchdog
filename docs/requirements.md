# API Change Watchdog: Requirements

Version 1.0. "Must" marks a requirement. Anything listed under non-goals is out of scope.

## 1. Intent

Apps break when an outside API removes a field or changes its type. This tool checks, on a schedule, the fields your app uses and raises a GitHub Issue when one breaks. It is also a public portfolio project, so it must be easy to understand, run and demo.

### Goals
- Detect a missing field, a wrong type or an unexpected `null` in declared fields.
- Avoid false alarms and duplicate alerts.
- Never expose secrets or response values.
- Let a new user run the demo in under 10 minutes.

### Non-goals (version 1)
- Watching undeclared fields, or reporting new fields.
- Learning a schema automatically, or reading OpenAPI specs.
- POST/PUT/DELETE requests, GraphQL, XML, pagination, OAuth token refresh.
- Checking values (ranges, formats, business rules).
- Email, Slack or other alert channels.
- A hosted website, user accounts or a database server.

### Anti-goals
The project has failed if it cries wolf, leaks a secret, or stays silent while a field is never actually checked.

## 2. Approaches considered

| Approach | Benefit | Cost |
|---|---|---|
| **A. Declare the fields you use (chosen)** | Precise, little noise | You write the list |
| B. Learn from real responses | Easy setup | Optional fields cause false alarms |
| C. Compare OpenAPI specs | Clean comparison | Specs may be absent or differ from reality |

A was chosen because its pass/fail rules can be stated exactly.

## 3. Constraints
- Python 3.12, FastAPI, GitHub Actions.
- Public repository, MIT license.
- No paid services and no AI API.

## 4. Configuration (`watchdog.yml`)

```yaml
version: 1
confirm_after: 2      # optional, 1-10, default 2
failure_after: 3      # optional, 1-10, default 3
endpoints:
  - id: demo-users            # unique, ^[a-z0-9-]{1,50}$
    url: http://127.0.0.1:8000/users
    expected_status: 200      # optional, 200-299, default 200
    timeout_seconds: 10       # optional, 1-60, default 10
    headers:                  # optional
      Authorization: "Bearer ${DEMO_TOKEN}"
    params: {}                # optional query parameters
    fields:                   # at least one
      - path: "data[].id"
        type: integer
      - path: "data[].email"
        type: string
        nullable: true        # default false
      - path: "data[].phone"
        type: string
        optional: true        # default false
```

- **C1.** Requests are GET only.
- **C2.** The whole file must be validated before any request. Unknown keys, duplicate keys, duplicate endpoint ids, duplicate paths within an endpoint, an empty endpoint or field list, or an invalid value are errors (exit code 2). The message names the offending entry.
- **C3.** `${NAME}` is allowed only in header and parameter values. It is read from an environment variable. An unset or empty variable is a configuration error.
- **C4.** URLs must use HTTPS. Plain HTTP is allowed only for `127.0.0.1` and `localhost`.
- **C5.** URLs must not contain a username or password.

## 5. Field rules

### 5.1 Path syntax
- `.` separates object keys: `user.name`.
- `[]` means every element of an array: `data[].id`, `[].id` (the response is an array), `tags[]` (each tag).
- Keys are case-sensitive. Keys containing `.`, `[` or `]` are not supported.
- An invalid path is a configuration error.

### 5.2 Types

| `type` | Accepts |
|---|---|
| `string` | JSON string, including empty |
| `integer` | number written without a decimal point or exponent (`1`, not `1.0`) |
| `number` | any JSON number |
| `boolean` | `true` or `false` only |
| `object` | JSON object, including empty |
| `array` | JSON array, including empty |

No conversion is done: `"5"` is not an integer, `0` is not a boolean. `null` is controlled only by `nullable`.

### 5.3 Evaluating one branch
Each array element is a separate branch. Apply the first rule that matches.

1. An ancestor that is itself declared `optional` is absent, or one declared `nullable` is `null`: **skip** the branch.
2. An intermediate value is `null`: `UNEXPECTED_NULL`.
3. An intermediate value is the wrong container (not an object where a key is expected, not an array where `[]` is expected): `WRONG_TYPE`.
4. An intermediate or final key is absent: `OK` if it is the final key and the field is `optional`, otherwise `MISSING`.
5. The final value is `null`: `OK` if `nullable`, otherwise `UNEXPECTED_NULL`.
6. The final value has the wrong type: `WRONG_TYPE`. This applies to optional fields too.
7. Otherwise: `OK`.

### 5.4 Combining branches
- **E1.** All elements must be checked, not a sample.
- **E2.** The field result is the worst branch result: `WRONG_TYPE`, then `MISSING`, then `UNEXPECTED_NULL`, then `OK`.
- **E3.** If no branch was evaluated (empty array, or every branch skipped), the result is `UNVERIFIED`. It is neither pass nor fail.
- **E4.** A field that is `UNVERIFIED` for 7 successful fetches in a row must show a warning in the run summary and on the status page.

## 6. Fetching

- **F1.** These give `CHECK_FAILED` for the endpoint: DNS, connection or TLS error; timeout; status other than `expected_status`; redirect (never followed); body over 5 MB; body that is not valid JSON (including `NaN` or `Infinity`).
- **F2.** On a connection error, timeout, 429 or 5xx, retry twice, after 5 and 15 seconds.
- **F3.** `CHECK_FAILED` means no fields are evaluated. It must never be reported as `MISSING`.
- **F4.** One failing endpoint must not stop the others.
- **F5.** TLS verification must not be disabled.

## 7. Confirmation and alert state

Every non-dry run counts, whether scheduled or manual.

### Fields
- **S1.** A problem is **confirmed** when the same result (`MISSING`, `WRONG_TYPE` or `UNEXPECTED_NULL`) is seen `confirm_after` times in a row.
- **S2.** A different problem restarts the count at 1. If an alert is already open, it stays open, and a comment is added once the new problem is confirmed.
- **S3.** An open problem is **recovered** after `confirm_after` `OK` results in a row.
- **S4.** `UNVERIFIED` and `CHECK_FAILED` neither raise nor reset either count.

### Endpoints
- **S5.** `failure_after` consecutive `CHECK_FAILED` runs raise one "endpoint unreachable" alert.
- **S6.** `confirm_after` consecutive successful fetches close it. A successful fetch also resets the failure count.

### Configuration changes
- **S7.** Changing a field's `type`, `optional` or `nullable` resets its counts. Any open issue is closed with the comment "rule changed".
- **S8.** Removing a field or endpoint closes its issues with the comment "no longer monitored".
- **S9.** Changing an endpoint's `url`, `params` or `expected_status` resets its counts and closes its issues with the same "rule changed" comment. The state stores only a hash of these values.

## 8. Alerts (GitHub Issues)

- **A1.** One issue per broken field, and one per unreachable endpoint. Label: `api-watchdog`.
- **A2.** Each issue carries a hidden marker: `<!-- watchdog:<endpoint-id>:<path or _endpoint> -->`.
- **A3.** Before creating an issue, search open issues for the same marker. Only issues with the label **and** authored by `github-actions[bot]` count.
- **A4.** While a problem stays the same, add no new issue and no comment.
- **A5.** On recovery, comment and close the issue.
- **A6.** If a person closes an issue while the problem persists, do not reopen or recreate it. A new issue is allowed only after recovery and a new failure.
- **A7.** The issue shows: endpoint id, field path, expected type, observed result and JSON type, first and latest detection (UTC), and a link to the run that created it.
- **A8.** Issues, logs, summaries, state and pages must never contain response values, response bodies, header values, parameter values or full request URLs. Exception messages must be cleaned to meet this.
- **A9.** If creating, commenting on or closing an issue fails, keep the action pending in state, retry next run, and exit with code 2.

Example title: `[demo-users] data[].email: MISSING`

## 9. State

- **T1.** State is stored as `state.json` on a separate branch, `watchdog-state`. The workflow creates it on the first run.
- **T2.** It holds counts, open issue numbers, pending actions and the last 30 run results. It holds no response data.
- **T3.** If the branch or file does not exist, start empty. If the file is unreadable or invalid, stop with exit code 2. Never reset silently.
- **T4.** Order: evaluate, update issues, save state. The marker search (A3) prevents duplicates if saving fails.

## 10. Command line

```
watchdog validate --config watchdog.yml
watchdog check --config watchdog.yml --state state.json [--dry-run]
```

| Exit code | Meaning |
|---|---|
| 0 | Completed, no confirmed problem currently active |
| 1 | Completed, at least one confirmed problem active (even if its issue was closed by hand) |
| 2 | Tool error: configuration, state or GitHub operation |

`--dry-run` sends requests and prints results, including what it would alert on. It changes no issues and no state.

## 11. GitHub Actions

| Workflow | Trigger | Does |
|---|---|---|
| `watch.yml` | daily `17 1 * * *` (09:17 Malaysia) and manual | Real check |
| `ci.yml` | push and pull request | Lint and tests, no secrets |
| `demo.yml` | manual, with a `mode` input | Starts the demo API on the runner and checks it |

- **G1.** `watch.yml` permissions: `contents: write`, `issues: write`, nothing else. `demo.yml` is the same. `ci.yml` is `contents: read`.
- **G2.** `watch.yml` and `demo.yml` must use concurrency groups so runs of the same workflow never overlap.
- **G3.** Secrets must never be available to pull request runs.
- **G4.** Exit code 1 leaves the workflow successful, since the issue is the alert. Exit code 2 fails it.
- **G5.** Each run writes a summary table: endpoint, field, result and warnings.

## 12. FastAPI

### Demo API
`GET /users`, with the behaviour set by `DEMO_MODE`:

| Mode | Response | Expected outcome |
|---|---|---|
| `ok` | All fields correct | No alert |
| `missing` | `email` removed | `MISSING` |
| `type` | `id` becomes a string | `WRONG_TYPE` |
| `null` | `id` becomes `null` | `UNEXPECTED_NULL` |
| `empty` | `data: []` | `UNVERIFIED` |
| `error` | Status 500 | `CHECK_FAILED` |

The demo uses its own configuration with `confirm_after: 1` and `failure_after: 1`, its own state file (`demo-state.json` on the state branch) and the label `api-watchdog-demo`, which replaces `api-watchdog` in A1 and A3.

### Status page
- **P1.** `GET /` shows each endpoint and field, its latest result, when it was last checked, warnings and open issue links.
- **P2.** `GET /api/status` returns the same data as JSON.
- **P3.** It is read-only, reads a local state file and binds to `127.0.0.1` by default.
- **P4.** All displayed text is HTML-escaped. With no state file, it says "No checks yet".

## 13. Acceptance tests

Unless stated, `confirm_after` is 2 and `failure_after` is 3.

| # | Scenario | Expected |
|---|---|---|
| 1 | Field missing once, then present | No issue |
| 2 | Missing on 2 runs | Exactly one issue |
| 3 | Still missing on run 3 | No new issue or comment |
| 4 | Then present on 2 runs | Issue closed with a comment |
| 5 | Missing, empty array, missing | One issue (S4) |
| 6 | One of 100 elements has the wrong type | `WRONG_TYPE` |
| 7 | Optional field absent | `OK` |
| 8 | Optional field present, wrong type | `WRONG_TYPE` |
| 9 | Nullable parent is `null` in every element | Child is `UNVERIFIED` |
| 10 | `1.0` where `integer` expected | `WRONG_TYPE` |
| 11 | HTTP 500 on 2 runs | No issue |
| 12 | HTTP 500 on 3 runs | One endpoint issue, no field issues |
| 13 | Person closes issue, field still broken | Not reopened, exit code 1 |
| 14 | State lost after an issue was created | No duplicate issue |
| 15 | Secret and unique response value planted | Neither appears in any output |
| 16 | Unknown configuration key | Exit code 2, no requests sent |
| 17 | Invalid state file | Exit code 2, file unchanged |

## 14. Definition of done
- Every numbered requirement and acceptance test has an automated test where it can be automated. The rest are on a manual checklist.
- Tests use no outside network and no real GitHub account.
- CI passes on the main branch.
- The README covers: the problem, a screenshot of a real alert, a quick start, configuration reference, how to add secrets, limitations, and how to re-enable a schedule that GitHub has disabled after 60 days of inactivity in a public repository.
- The README also says that scheduled runs can be delayed or skipped, so this is not a real-time monitor.
- The repository contains no real secrets and no private APIs.

## 15. Left to the builder
- Code structure and libraries.
- Look of the status page.
- One public, no-key API as the real example, checked to be working and its terms allowing this use.
