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
