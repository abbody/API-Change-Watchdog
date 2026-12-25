import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPT = ROOT / ".github" / "scripts" / "state.sh"


def workflow(name):
    data = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))
    data["on"] = data.pop(True)  # YAML reads the key "on" as a boolean
    return data


def steps(data):
    return [step for job in data["jobs"].values() for step in job["steps"]]


def test_triggers():
    watch, demo, ci = workflow("watch"), workflow("demo"), workflow("ci")
    assert watch["on"]["schedule"] == [{"cron": "17 1 * * *"}]
    assert set(watch["on"]) == {"schedule", "workflow_dispatch"}
    assert set(demo["on"]) == {"workflow_dispatch"}
    assert demo["on"]["workflow_dispatch"]["inputs"]["mode"]["options"] == [
        "ok", "missing", "type", "null", "empty", "error"]
    assert set(ci["on"]) == {"push", "pull_request"}


def test_g1_permissions():
    write = {"contents": "write", "issues": "write"}
    assert workflow("watch")["permissions"] == write
    assert workflow("demo")["permissions"] == write
    assert workflow("ci")["permissions"] == {"contents": "read"}
    for name in ("watch", "demo", "ci"):
        assert all("permissions" not in job for job in workflow(name)["jobs"].values())


@pytest.mark.parametrize("name", ["watch", "demo"])
def test_g2_g4_runs(name):
    data = workflow(name)
    assert data["concurrency"] == {"group": "${{ github.workflow }}", "cancel-in-progress": False}
    scripts = [s.get("run", "") for s in steps(data)]
    order = [next(i for i, run in enumerate(scripts) if text in run)
             for text in ("watchdog validate", "state.sh pull", "watchdog check", "state.sh push", "exit 1")]
    assert order == sorted(order) and len(set(order)) == 5
    assert "|| code=$?" in scripts[order[2]]
    gate = steps(data)[order[4]]["if"]
    assert gate == "steps.check.outputs.code != '0' && steps.check.outputs.code != '1'"


def test_g3_no_secrets_on_pull_requests():
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "pull_request_target" not in text
        if "pull_request" in text:
            assert "secrets." not in text


def test_demo_label_and_state():
    text = (WORKFLOWS / "demo.yml").read_text(encoding="utf-8")
    assert "WATCHDOG_LABEL: api-watchdog-demo" in text and "demo-state.json" in text
    assert "${{ inputs.mode }}" not in "".join(s.get("run", "") for s in steps(workflow("demo")))


def find_bash():
    if sys.platform != "win32":
        return shutil.which("bash")
    git = shutil.which("git")  # PATH's bash may be the WSL stub
    for folder in Path(git).parents if git else ():
        if (folder / "bin" / "bash.exe").exists():
            return str(folder / "bin" / "bash.exe")
    return None


class Remote:
    def __init__(self, tmp_path):
        self.bash = find_bash()
        if not self.bash:
            assert not os.environ.get("CI"), "bash is required in CI"
            pytest.skip("bash not found")
        self.tmp = tmp_path
        self.bare = tmp_path / "remote.git"
        self.git(tmp_path, "init", "--quiet", "--bare", str(self.bare))

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout

    def clone(self, name):
        path = self.tmp / name
        self.git(self.tmp, "clone", "--quiet", str(self.bare), str(path))
        return path

    def script(self, cwd, *args):
        return subprocess.run([self.bash, SCRIPT.as_posix(), *args], cwd=cwd, capture_output=True, text=True)

    def show(self, name):
        return self.git(self.bare, "show", f"watchdog-state:{name}")


def test_state_branch(tmp_path):
    remote = Remote(tmp_path)
    first = remote.clone("first")
    assert remote.script(first, "pull", "state.json").returncode == 0
    assert not (first / "state.json").exists()
    assert remote.script(first, "push", "state.json").returncode == 0  # nothing to push

    (first / "state.json").write_text("one")
    done = remote.script(first, "push", "state.json")
    assert done.returncode == 0, done.stderr
    tip = remote.git(remote.bare, "rev-parse", "watchdog-state")
    assert remote.script(first, "push", "state.json").returncode == 0
    assert remote.git(remote.bare, "rev-parse", "watchdog-state") == tip  # unchanged

    second = remote.clone("second")
    assert remote.script(second, "pull", "demo-state.json").returncode == 0  # branch exists, file not
    assert not (second / "demo-state.json").exists()
    (second / "demo-state.json").write_text("demo")
    assert remote.script(second, "push", "demo-state.json").returncode == 0
    assert (remote.show("state.json"), remote.show("demo-state.json")) == ("one", "demo")

    third = remote.clone("third")
    assert remote.script(third, "pull", "state.json").returncode == 0
    assert (third / "state.json").read_text() == "one"
    assert remote.git(third, "status", "--porcelain").split() == ["??", "state.json"]  # checkout untouched


def test_rejected_push_is_retried(tmp_path):
    remote = Remote(tmp_path)
    hook = remote.bare / "hooks" / "pre-receive"
    hook.write_text('#!/bin/sh\n[ -f rejected ] && exit 0\ntouch rejected\nexit 1\n', newline="\n")
    hook.chmod(0o755)
    clone = remote.clone("c")
    (clone / "state.json").write_text("x")
    done = remote.script(clone, "push", "state.json")
    assert done.returncode == 0, done.stderr
    assert (remote.bare / "rejected").exists() and remote.show("state.json") == "x"


def test_unreachable_remote_is_not_an_empty_state(tmp_path):
    remote = Remote(tmp_path)
    clone = remote.clone("c")
    remote.git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    assert remote.script(clone, "pull", "state.json").returncode != 0
