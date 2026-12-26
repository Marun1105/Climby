# test_health_check.py — the "Жив ли е Climby" workflow emails the owner when it
# fails, so a false alarm costs as much as a missed one. These run its real
# scripts, with a stand-in for curl and a small repository of their own.
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parent.parent.parent / ".github" / "workflows" / "climby-health.yml"
pytestmark = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the workflow runs on Linux")

UP = (200, '{"status":"ok","db":"ok"}')
DB_DOWN = (503, '{"status":"degraded","db":"down"}')
SILENCE = (0, "")          # nobody answered before curl gave up: no file, exit code 28

# Plays back the answers in $ANSWERS, one per call, the last one for good.
CURL = '''#!/usr/bin/env python3
import json, os, sys
calls = os.environ["CALLS"]
n = len(open(calls).read()) if os.path.exists(calls) else 0
open(calls, "a").write("x")
answers = json.loads(os.environ["ANSWERS"])
code, body = answers[min(n, len(answers) - 1)]
if code and body:
    open(sys.argv[sys.argv.index("-o") + 1], "w").write(body)
if "-w" in sys.argv:
    print(f"{code:03d}", end="")
sys.exit(0 if code else 28)
'''


def _script(part):
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["check"]["steps"]
    (script,) = [s["run"] for s in steps if part in s.get("run", "")]
    return script


def _run(script, cwd, tmp_path, answers):
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name, text in (("curl", CURL), ("sleep", "#!/bin/sh\n")):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.unlink(missing_ok=True)
    # GitHub runs a step with `bash -e`: the first failing command ends it.
    done = subprocess.run(["bash", "-e", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "CALLS": str(calls),
                               "ANSWERS": json.dumps(answers)})
    return done.returncode, len(calls.read_text()) if calls.exists() else 0, done.stdout


@pytest.mark.parametrize("answers, code, tries", [
    ([UP], 0, 1),
    ([SILENCE, UP], 0, 2),                 # it was asleep, and the first try woke it
    ([SILENCE, SILENCE, UP], 0, 3),
    ([(503, ""), UP], 0, 2),               # Render's own 503, not Climby's
    ([(429, ""), UP], 0, 2),
    ([SILENCE], 1, 3),                     # really down
    ([(429, "")], 1, 3),
    ([DB_DOWN], 1, 1),                     # Climby says its database is gone: no point in waiting
], ids=["up", "asleep", "slow to wake", "render 503", "render 429", "down", "always 429", "database down"])
def test_the_server_gets_three_tries_before_anyone_is_emailed(tmp_path, answers, code, tries):
    work = tmp_path / "work"
    work.mkdir()
    got, calls, out = _run(_script("опит $i"), work, tmp_path, answers)
    assert (got, calls) == (code, tries), out


@pytest.mark.parametrize("email, warns", [("idle", False), ("ok", False), ("failing", True)])
def test_the_private_numbers_never_reach_the_public_log(tmp_path, monkeypatch, email, warns):
    monkeypatch.setenv("ADMIN_STATS_KEY", "k" * 24)
    stats = {"ai_today": {"calls": 86421}, "funnel_7d": {"signed_up": 97531}, "email": email}
    got, _, out = _run(_script("/admin/stats"), tmp_path, tmp_path, [(200, json.dumps(stats, indent=1))])
    assert got == 0 and ("::warning::" in out) == warns
    assert not any(secret in out for secret in ("86421", "97531", "signed_up", "k" * 24)), out


def _repo(tmp_path, *changed):
    """One commit the server runs, then one more that changes these files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.com", f"GIT_{who}_DATE": "2026-01-01T00:00:00Z"}

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout

    def commit(files):
        for name in files:
            path = repo / "Documents" / "project" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(path.read_text() + "x" if path.exists() else "x")
        git("add", "-A")
        git("commit", "-q", "-m", "c")
        return git("rev-parse", "HEAD").strip()

    git("init", "-q")
    first = commit(["server.py", "frontend/app.js", "site/index.html", "desktop/main.js", "docs/plan.md", "README.md"])
    if changed:
        commit(changed)
    return repo, first


@pytest.mark.parametrize("changed, code", [
    ([], 0),
    (["frontend/app.js", "site/index.html", "desktop/main.js", "docs/plan.md", "README.md"], 0),
    (["server.py"], 1),
    (["frontend/app.js", "server.py"], 1),
], ids=["same commit", "nothing the server runs", "server changed", "both"])
def test_old_code_means_the_servers_own_files_are_behind(tmp_path, changed, code):
    repo, first = _repo(tmp_path, *changed)
    got, _, out = _run(_script("git rev-parse HEAD"), repo, tmp_path, [(200, json.dumps({"commit": first}))])
    assert got == code, out


@pytest.mark.parametrize("commit", ["f" * 40, ""], ids=["unknown to main", "not reported"])
def test_a_commit_that_cannot_be_checked_is_an_alarm(tmp_path, commit):
    repo, _ = _repo(tmp_path)
    got, _, out = _run(_script("git rev-parse HEAD"), repo, tmp_path, [(200, json.dumps({"commit": commit}))])
    assert got == 1, out
