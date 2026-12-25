# API Change Watchdog: design

Approved 2026-12-25. Intent, goals, non-goals, anti-goals and constraints are in
[requirements.md](../../requirements.md). This note records only what was added.

## Approaches

Detection approach A (declare the fields you use) was chosen in the requirements,
section 2. For the code there is one sensible shape: a single Python package with
network-free logic (config, field rules, alert state) and thin layers around it
(fetch, GitHub, command line, two FastAPI apps). The logic is testable without a
network, so the acceptance tests map onto it directly.

## Decisions on gaps in the requirements

1. **Local runs.** Without `GITHUB_TOKEN` and `GITHUB_REPOSITORY`, outside GitHub
   Actions, `check` saves state, prints what it would alert on and keeps the
   actions pending. Exit codes are 0 or 1 as usual. Inside GitHub Actions
   (`GITHUB_ACTIONS=true`) missing values are exit code 2, before any request.
2. **Demo label.** Set by the `WATCHDOG_LABEL` environment variable (default
   `api-watchdog`); `demo.yml` sets `api-watchdog-demo`.
3. **Shared state branch.** `watch.yml` and `demo.yml` can overlap each other, so a
   rejected state push is fetched and retried.
4. **Latest detection (A7).** While a problem persists the issue *body* is updated.
   This adds no issue and no comment (A4) and does not reopen a closed issue (A6).
5. **Orphaned issues (A5).** *Added after the final review, not part of the approval.* If the state is not saved after an issue is created,
   nothing would remember it. Each real run lists the open issues and closes one
   whose field has had `confirm_after` OK results but has no alert.

## Known limitations (go in the README)

- If a person closes an issue and state is then lost, a new issue can be created:
  A3 searches open issues only.
- Issues created by a local run with a personal token are not authored by
  `github-actions[bot]`, so A3 does not find them.

## Left to the builder

Status page look. The public example API (checked live, terms read, at build time).
