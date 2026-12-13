# test_workflows.py — the GitHub Actions workflows run with the repository's
# token, so each one says what that token may do, and every action it pulls in
# is pinned to a commit rather than a tag that can be moved (SEC-24).
import re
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
