# Manual checklist

These need a real GitHub repository, so no automated test covers them.

- [ ] Push to a public repository; **ci** passes on `main`.
- [ ] Run **watch** by hand: it succeeds, shows a summary table and creates `watchdog-state`.
- [ ] Run **demo** with `missing`: one issue, label `api-watchdog-demo`, author `github-actions[bot]`.
- [ ] Run **demo** with `missing` again: no new issue or comment.
- [ ] Run **demo** with `ok`: the issue gets a comment and closes.
- [ ] Run **demo** with `error`: one "endpoint: CHECK_FAILED" issue; the workflow stays green.
- [ ] Add a screenshot of a real alert to the README (save it as `docs/alert.png`).
- [ ] Replace `<your-repository-url>` in the README quick start.
- [ ] Add a test secret to `watch.yml` and confirm it never appears in the run log.
- [ ] A pull request run of **ci** has no secrets.
- [ ] Time the quick start on a clean machine: under 10 minutes.
- [ ] After the schedule is first disabled, confirm the README's re-enable steps.
