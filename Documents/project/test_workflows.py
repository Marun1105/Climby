# test_workflows.py — the GitHub Actions workflows run with the repository's
# token, so each one says what that token may do, and every action it pulls in
# is pinned to a commit rather than a tag that can be moved (SEC-24).
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parent.parent.parent / ".github" / "workflows").glob("*.yml"))


def test_the_workflows_are_found():
    assert WORKFLOWS, "no workflows under .github/workflows"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_workflow_declares_its_permissions(path):
    flow = yaml.safe_load(path.read_text(encoding="utf-8"))
    jobs = flow.get("jobs", {})
    assert "permissions" in flow or all("permissions" in job for job in jobs.values()), (
        "without a permissions block the token gets the repository default"
    )


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*-?\s*uses:\s*(\S+)", line)
        if not match or match.group(1).startswith("./"):
            continue
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", match.group(1)), line.strip()
        assert "#" in line, f"say which version the SHA is: {line.strip()}"


def test_the_nightly_backup_encrypts_before_anything_leaves_the_job():
    """GAP-02: the artifacts of a public repository are readable by anyone
    signed in to GitHub, so the dump is encrypted and deleted before upload,
    and the secrets reach only the steps that need them."""
    path = WORKFLOWS[0].parent / "db-backup.yml"
    flow = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert flow["permissions"] == {"contents": "read"}
    job = flow["jobs"]["dump"]
    assert "env" not in job, "secrets at job level would reach the upload action too"
    steps = job["steps"]
    dump = next(s for s in steps if s.get("name") == "Dump, check and encrypt")["run"]
    assert dump.index("pg_dump") < dump.index("--symmetric --cipher-algo AES256") < dump.index("shred -u climby.dump")
    assert "grep -q 'TABLE DATA public users '" in dump
    upload = next(s for s in steps if "upload-artifact" in s.get("uses", ""))
    assert "env" not in upload and upload["with"]["retention-days"] == 14
    assert upload["with"]["path"] == "${{ env.ARTIFACT }}"


def test_the_restore_drill_never_writes_over_a_database_with_tables():
    script = (Path(__file__).resolve().parent / "tools" / "restore_drill.sh").read_text(encoding="utf-8")
    guard, restore = script.index("refusing: the target database already has"), script.index("pg_restore --no-owner")
    assert guard < restore
    assert "set -euo pipefail" in script and "trap 'rm -rf \"$work\"' EXIT" in script


def _triggers(name):
    flow = yaml.safe_load((WORKFLOWS[0].parent / name).read_text(encoding="utf-8"))
    # PyYAML reads a bare `on:` key as the boolean True.
    return flow, flow.get("on", flow.get(True)) or {}


def test_ci_runs_on_every_push_and_pull_request_without_a_path_filter():
    # GAP-04: the suite reads the frontend, the site and the workflows too, so a
    # path filter would let a change to any of them through untested.
    _, on = _triggers("ci.yml")
    for event in ("push", "pull_request"):
        assert event in on, f"CI must run on {event}"
        settings = on[event] or {}
        for key in ("paths", "paths-ignore", "branches", "branches-ignore"):
            assert key not in settings, f"{event} must not be narrowed by {key}"
    assert "workflow_call" in on, "the deploy reuses CI rather than its own copy"


def test_the_deploy_waits_for_the_same_suite_ci_runs():
    flow, _ = _triggers("deploy-backend.yml")
    assert flow["jobs"]["test"].get("uses") == "./.github/workflows/ci.yml"
    assert flow["jobs"]["deploy"]["needs"] == "test"


def test_ci_also_runs_on_postgres_and_runs_the_js_tests():
    # GAP-05: production is Postgres and the frontend has logic of its own.
    flow, _ = _triggers("ci.yml")
    pg = flow["jobs"]["tests-postgres"]
    assert pg["services"]["postgres"]["image"].startswith("postgres:16")
    url = pg["env"]["CLIMBY_TEST_DATABASE_URL"]
    assert url.rsplit("/", 1)[-1].startswith("climby_test"), "conftest refuses any other name"
    assert any("pytest" in (step.get("run") or "") for step in pg["steps"])
    js = flow["jobs"]["js"]
    runs = " ".join(step.get("run") or "" for step in js["steps"])
    assert "npm ci --ignore-scripts" in runs and "npm test" in runs
    assert (Path(__file__).resolve().parent / "js-tests" / "package-lock.json").is_file()


def test_the_backup_pings_its_dead_man_switch_only_when_one_is_set():
    """GAP-03: a backup that silently stops running must alert someone. The
    ping runs even after a failure, and skips while the secret is unset so the
    job doesn't fail before the user has set it."""
    flow = yaml.safe_load((WORKFLOWS[0].parent / "db-backup.yml").read_text(encoding="utf-8"))
    steps = flow["jobs"]["dump"]["steps"]
    ping = steps[-1]
    assert ping["name"] == "Tell the dead-man switch" and ping["if"] == "always()"
    assert ping["env"]["PING"] == "${{ secrets.BACKUP_HEALTHCHECK_URL }}"
    assert 'if [ -z "$PING" ]' in ping["run"] and "exit 0" in ping["run"] and '$PING/fail' in ping["run"]
    assert all("BACKUP_HEALTHCHECK_URL" not in str(s.get("env", {})) for s in steps[:-1])


def test_a_release_is_only_ever_started_by_hand_and_publishing_is_opt_in():
    _, on = _triggers("release.yml")
    assert list(on) == ["workflow_dispatch"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["version"]["required"] is True
    assert inputs["publish"]["type"] == "boolean" and inputs["publish"]["default"] is False


def test_only_the_job_without_npm_can_write_a_release():
    """SEC-06: a bad npm package may spoil a build, never a published file."""
    flow, _ = _triggers("release.yml")
    assert flow["permissions"] == {"contents": "read"}
    build, publish = flow["jobs"]["build"], flow["jobs"]["publish"]
    assert build["permissions"] == {"contents": "read"}
    checkout = next(s for s in build["steps"] if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["persist-credentials"] is False
    runs = [s.get("run", "") for s in build["steps"]]
    assert "npm ci --ignore-scripts" in runs
    assert "npx electron-builder --win --publish never" in runs, "electron-builder must not publish (1.2.0)"
    assert publish["permissions"] == {"contents": "write"}
    assert not any("checkout" in s.get("uses", "") or re.search(r"\bnp[mx]\b", s.get("run", "")) for s in publish["steps"])


def test_nothing_is_published_before_the_tests_and_the_checks_pass():
    flow, _ = _triggers("release.yml")
    jobs = flow["jobs"]
    assert jobs["tests"]["uses"] == "./.github/workflows/ci.yml"
    assert jobs["publish"]["if"] == "inputs.publish" and set(jobs["publish"]["needs"]) == {"tests", "build"}
    runs = " ; ".join(s.get("run", "") for s in jobs["build"]["steps"])
    assert runs.index("--publish never") < runs.index("node check-release.js") < runs.index("npm run smoke") < runs.index("SHA256SUMS")
    last = jobs["publish"]["steps"][-1]["run"]
    assert last.index("sha256sum -c SHA256SUMS") < last.index("gh release create")


HEAD, OTHER = "a" * 40, "b" * 40


def _run_release_step(name, tmp_path, tags="", live=HEAD, status="ahead", files=()):
    """Runs a step of release.yml as written, with curl, git and gh answering
    from here. Returns (did it pass, what it said)."""
    flow, _ = _triggers("release.yml")
    step = next(s for s in flow["jobs"]["build"]["steps"] if s.get("name") == name)
    desktop = Path(__file__).resolve().parent / "desktop"
    (tmp_path / "health").write_text(json.dumps({"status": "ok", "commit": live}))
    (tmp_path / "compare").write_text(json.dumps({"status": status, "files": [{"filename": f} for f in files]}))
    (tmp_path / "tags").write_text(tags)
    for tool, does in {
        "curl": 'cat "$FAKE/health"',
        "git": 'cat "$FAKE/tags"',
        "gh": '[ "$1" = api ] || exit 1; while [ "$1" != --jq ]; do shift; done; jq -r "$2" "$FAKE/compare"',
    }.items():
        (tmp_path / tool).write_text(f"#!/bin/bash\n{does}\n")
        (tmp_path / tool).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "FAKE": str(tmp_path),
           "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/main", "GITHUB_REPOSITORY": "o/r", "PUBLISH": "true",
           "VERSION": json.loads((desktop / "package.json").read_text(encoding="utf-8"))["version"]}
    done = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=desktop, env=env, capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("tags, passes", [
    ("", True),
    (f"{HEAD}\trefs/tags/v1\n", True),
    (f"{OTHER}\trefs/tags/v1\n", False),
    # an annotated tag: its own id first, then the commit it is on
    (f"{OTHER}\trefs/tags/v1\n{HEAD}\trefs/tags/v1^{{}}\n", True),
])
def test_a_leftover_tag_on_another_commit_stops_a_release(tmp_path, tags, passes):
    """gh release create ignores --target when the tag exists: the release and
    the Linux build would be of the tag's old commit."""
    ok, said = _run_release_step("Check the version", tmp_path, tags=tags)
    assert ok is passes, said
    assert passes or "already exists on another commit" in said


@pytest.mark.parametrize("server, passes", [
    ({"status": "identical"}, True),
    ({"files": ["Documents/project/frontend/chat.js", "Documents/project/desktop/main.js", "Documents/project/README.md", "README.md"]}, True),
    ({"files": ["Documents/project/frontend/chat.js", "Documents/project/support.py"]}, False),
    ({"status": "diverged"}, False),
    ({"files": [f"f{i}" for i in range(300)]}, False),
    ({"live": ""}, False),
])
def test_an_app_is_not_published_before_the_server_it_needs(tmp_path, server, passes):
    """An older server drops fields it does not know and still answers 201, so
    the words in a report would be lost without anyone noticing."""
    ok, said = _run_release_step("Check that the server is up to date", tmp_path, **server)
    assert ok is passes, said
    assert passes or "::error::" in said


def test_the_release_and_the_deploy_agree_on_what_the_server_is():
    _, deploy = _triggers("deploy-backend.yml")
    left_out = {p for p in deploy["push"]["paths"] if p.startswith("!")}
    assert left_out == {f"!Documents/project/{d}/**" for d in ("frontend", "site", "docs", "desktop")} | {"!Documents/project/**.md"}
    flow, _ = _triggers("release.yml")
    step = next(s for s in flow["jobs"]["build"]["steps"] if s.get("name") == "Check that the server is up to date")
    assert "(frontend|site|docs|desktop)/|[.]md$" in step["run"] and step["if"] == "inputs.publish"


def test_what_someone_types_never_becomes_part_of_a_script():
    for path in WORKFLOWS:
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
            for step in job.get("steps", []):
                assert "${{ inputs." not in step.get("run", ""), f"{path.name}: pass it through env"


def test_the_linux_build_follows_a_release_made_by_the_workflow():
    """A release made with the workflow's own token starts no other workflow."""
    flow, _ = _triggers("release.yml")
    linux = flow["jobs"]["linux"]
    assert linux["needs"] == "publish" and linux["uses"] == "./.github/workflows/linux-release.yml"
    _, on = _triggers("linux-release.yml")
    assert on["workflow_call"]["inputs"]["tag"]["required"] is True
    assert linux["with"]["tag"] == "v${{ inputs.version }}"


def test_a_test_build_has_a_linux_copy_that_cannot_publish():
    flow, _ = _triggers("release.yml")
    job = flow["jobs"]["linux-test"]
    assert job["if"] == "${{ !inputs.publish }}" and job["permissions"] == {"contents": "read"}
    assert any("--linux --publish never" in s.get("run", "") for s in job["steps"])
