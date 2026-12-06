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
