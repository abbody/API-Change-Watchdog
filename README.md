# API Change Watchdog

Apps break when an outside API removes a field or changes its type. You list the fields your app
uses; once a day this checks them and opens a GitHub Issue when one breaks. It needs no server,
database or paid service: it runs in GitHub Actions.

It reports a field that is **missing**, has the **wrong type**, or is unexpectedly **null**, and an
endpoint that stays **unreachable**. A problem must repeat before it is reported, each problem gets
one issue, and the issue closes itself on recovery. Response values, secrets and full URLs are never
written to issues, logs, state or the status page.

> **Not a real-time monitor.** Scheduled GitHub Actions runs can be delayed or skipped. With the
> defaults and one run a day, a broken field is reported on the second day and an unreachable
> endpoint on the third.

## What an alert looks like

Title: `[demo-users] data[].email: MISSING`

The issue lists the endpoint id, field path, expected type, observed result and JSON type, first and
latest detection (UTC) and a link to the run that created it.

<!-- TODO before publishing: add a screenshot of a real alert (see docs/manual-checklist.md). -->

## Quick start (local demo, no GitHub account needed)

You need Python 3.12 or newer and Git.

```bash
git clone https://github.com/abbody/API-Change-Watchdog.git api-change-watchdog
cd api-change-watchdog
python -m venv .venv
source .venv/bin/activate      # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install .
```

In a second terminal (activate the venv there too), start the demo API with a broken field:

```bash
DEMO_MODE=missing uvicorn watchdog.demo_api:app
# PowerShell: $env:DEMO_MODE="missing"; uvicorn watchdog.demo_api:app
```

Back in the first terminal, check it:

```bash
watchdog check --config watchdog.demo.yml --state demo-state.json
```

`data[].email` shows `MISSING`, the run says which issue it would create, and the exit code is 1.
See the same result on the status page at <http://127.0.0.1:8001>:

```bash
WATCHDOG_STATE=demo-state.json uvicorn watchdog.web:app --port 8001
# PowerShell: $env:WATCHDOG_STATE="demo-state.json"; uvicorn watchdog.web:app --port 8001
```

The status page is read-only and has no login: keep it on 127.0.0.1. `GET /api/status` returns the
same data as JSON.

Restart the demo API with another `DEMO_MODE` and check again:

| `DEMO_MODE` | What the demo API does | Result |
|---|---|---|
| `ok` | All fields correct | No problem; an earlier one recovers |
| `missing` | Removes `email` | `MISSING` |
| `type` | Makes one `id` a string | `WRONG_TYPE` |
| `null` | Makes one `id` null | `UNEXPECTED_NULL` |
| `empty` | Returns `data: []` | `UNVERIFIED` |
| `error` | Returns status 500 | `CHECK_FAILED` |

## Use it on GitHub

1. Put this repository on your GitHub account. Issues and Actions must be enabled (both are off or
   limited by default on forks).
2. Edit [watchdog.yml](watchdog.yml) to describe your API.
3. Open **Actions**, choose **watch**, and press **Run workflow**. After that it runs daily at
   01:17 UTC.

To see a real issue without touching your own config, run the **demo** workflow with mode `missing`,
then again with `ok` to watch it close. Demo issues use the label `api-watchdog-demo`.

The first run creates a `watchdog-state` branch holding counts, open issue numbers and recent
results. Do not edit it.

### Secrets

Write `${NAME}` in a header or parameter value:

```yaml
headers:
  Authorization: "Bearer ${MY_API_TOKEN}"
```

Add the secret under **Settings > Secrets and variables > Actions**, then pass it to the job in
[.github/workflows/watch.yml](.github/workflows/watch.yml):

```yaml
jobs:
  check:
    runs-on: ubuntu-latest
    env:
      MY_API_TOKEN: ${{ secrets.MY_API_TOKEN }}
```

Never put a secret directly in `watchdog.yml`, a URL, an endpoint `id` or a field `path`.

### If GitHub disables the schedule

GitHub turns off scheduled workflows in a public repository after 60 days without activity. To turn
it back on, open **Actions > watch** and press **Enable workflow**.

## Configuration

```yaml
version: 1
confirm_after: 2      # optional, 1-10: runs in a row before a problem is reported or cleared
failure_after: 3      # optional, 1-10: failed runs in a row before "unreachable"
endpoints:
  - id: users                 # unique; a-z, 0-9 and "-", up to 50 characters
    url: https://api.example.com/users
    expected_status: 200      # optional, 200-299
    timeout_seconds: 10       # optional, 1-60
    headers: {}               # optional
    params: {}                # optional query parameters
    fields:                   # at least one
      - path: "data[].id"
        type: integer         # string, integer, number, boolean, object, array
        nullable: false       # optional: may the value be null?
        optional: false       # optional: may the key be absent?
```

Only GET requests are sent. URLs must use HTTPS, except `127.0.0.1` and `localhost`.

**Paths.** `.` separates keys (`user.name`), `[]` means every element (`data[].id`, `[].id`,
`tags[]`). Keys are case-sensitive and cannot contain `.`, `[` or `]`.

**Types.** Nothing is converted: `"5"` is not an integer, `1.0` is not an integer, `0` is not a
boolean.

**Parents.** If `user` is itself declared `optional` and is absent, or `nullable` and is null, the
fields below it are skipped. An undeclared missing parent counts as `MISSING`.

**`UNVERIFIED`** means there was nothing to check, for example an empty array. After 7 fetches in a
row the run summary and status page warn you.

**Changing the config.** Changing a field's type or flags, or an endpoint's URL, params or expected
status, restarts the counting and closes its issue with "rule changed". Removing a field or endpoint
closes its issue with "no longer monitored".

### Command line

```
watchdog validate --config watchdog.yml
watchdog check --config watchdog.yml --state state.json [--dry-run]
```

| Exit code | Meaning |
|---|---|
| 0 | Completed, no confirmed problem |
| 1 | Completed, at least one confirmed problem |
| 2 | Tool error: configuration, state or GitHub |

`--dry-run` sends the requests and prints what it would do, changing no issues or state.
Outside GitHub Actions, without `GITHUB_TOKEN` and `GITHUB_REPOSITORY`, a normal check saves state
and prints what it would alert on.

## Limitations

- Only declared fields are watched. New fields are not reported, and values (ranges, formats) are not
  checked.
- No POST/PUT/DELETE, GraphQL, XML, pagination or OAuth token refresh. Alerts are GitHub Issues only.
- If you close an issue while the problem persists it stays closed. But if the state is then lost, a
  new issue can be created, because only open issues are searched.
- Do not reopen a recovered alert issue by hand: a later run closes it again.
- Issues created by a local run with a personal token are not authored by `github-actions[bot]`, so
  they are not recognised as existing alerts.
- In a public repository, issues and the state branch show your endpoint ids and field paths.

## Development

```bash
pip install -e ".[dev]"
ruff check
pytest
```

Requirements are in [docs/requirements.md](docs/requirements.md). Tests use no network and no GitHub
account. MIT licence.

Example data: [Weather data by Open-Meteo.com](https://open-meteo.com/),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the free API is for non-commercial use.
