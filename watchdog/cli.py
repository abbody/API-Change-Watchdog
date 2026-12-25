"""watchdog validate | check. Exit codes: 0 ok, 1 confirmed problem active, 2 tool error."""

import argparse
import copy
import logging
import os
import sys
import time
from datetime import UTC, datetime

import httpx

from watchdog.config import ConfigError, load_config
from watchdog.evaluate import evaluate
from watchdog.fetch import fetch
from watchdog.github import GitHub, close_orphans, execute
from watchdog.report import planned, summary
from watchdog.state import StateError, active_problems, load_state, save_state, update

DEFAULT_LABEL = "api-watchdog"


def _check(args, config, env, transport, sleep, now) -> int:
    state = load_state(args.state)
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if env.get("GITHUB_ACTIONS") == "true" and not args.dry_run and not (token and repo):
        print("error: GITHUB_TOKEN and GITHUB_REPOSITORY are required in GitHub Actions", file=sys.stderr)
        return 2

    run_url = "local run"
    if repo and env.get("GITHUB_RUN_ID"):
        run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{env['GITHUB_RUN_ID']}"
    now = now or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    errors = []
    with httpx.Client(transport=transport) as client:
        observed = {}
        for endpoint in config.endpoints:
            fetched = fetch(endpoint, client, sleep=sleep)
            observed[endpoint.id] = (fetched, evaluate(fetched.doc, endpoint.fields) if fetched.ok else {})

        if args.dry_run:
            state = copy.deepcopy(state)
            state["pending"] = []
        update(state, config, observed, now, run_url)

        if token and repo and not args.dry_run:
            github = GitHub(repo, token, env.get("WATCHDOG_LABEL") or DEFAULT_LABEL, client,
                            env.get("GITHUB_API_URL") or "https://api.github.com")
            errors = close_orphans(state, github, config.confirm_after)
            errors += execute(state, github)

    if not args.dry_run:  # before any output: a failed print must not lose what was just sent
        save_state(args.state, state)

    report = summary(state, errors)
    if args.dry_run or not (token and repo):
        why = "Dry run" if args.dry_run else "No GitHub token"
        report += "".join(f"- {why}, {line}\n" for line in planned(state))
    elif state["pending"]:
        report += f"- {len(state['pending'])} GitHub action(s) pending, will retry next run\n"
    print(report)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(report)

    if errors:
        return 2
    return 1 if active_problems(state) else 0


def main(argv=None, *, env=None, transport=None, sleep=time.sleep, now=None) -> int:
    parser = argparse.ArgumentParser(prog="watchdog")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate").add_argument("--config", required=True)
    check = commands.add_parser("check")
    check.add_argument("--config", required=True)
    check.add_argument("--state", required=True)
    check.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a redirected Windows console cannot encode every path
        sys.stdout.reconfigure(errors="replace")
    env = os.environ if env is None else env
    for name in ("httpx", "httpcore"):  # their messages contain full URLs
        logging.getLogger(name).setLevel(logging.WARNING)

    try:
        config = load_config(args.config, env)
        if args.command == "validate":
            print(f"OK: {len(config.endpoints)} endpoint(s)")
            return 0
        return _check(args, config, env, transport, sleep, now)
    except (ConfigError, StateError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # the message could hold a secret or a response value
        print(f"error: unexpected {type(error).__name__}", file=sys.stderr)
        return 2
