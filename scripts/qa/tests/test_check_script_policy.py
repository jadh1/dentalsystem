"""Regression tests for scripts/qa/check_script_policy.py (GitHub #384 §2).

Run with: python -m pytest scripts/qa/tests/test_check_script_policy.py -v
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from check_script_policy import (  # noqa: E402
    compute_inventory,
    diff_against_baseline,
    read_file_at_ref,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")


def _head_sha(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_compute_inventory_reads_scripts_executables_and_package_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "scripts").mkdir()
    (repo / "scripts" / "existing.py").write_text("print(1)\n")
    (repo / "frontend").mkdir()
    (repo / "frontend" / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    inventory = compute_inventory(repo, "HEAD")
    assert "scripts/existing.py" in inventory["scripts"]
    assert inventory["package_json_scripts"]["frontend/package.json"] == ["build"]


def test_compute_inventory_tracks_executable_bit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    exe = repo / "hooks_runner.sh"
    exe.write_text("#!/bin/sh\necho hi\n")
    exe.chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    inventory = compute_inventory(repo, "HEAD")
    assert "hooks_runner.sh" in inventory["executables"]


def test_compute_inventory_ignores_the_allowlist_json_itself(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "scripts" / "qa").mkdir(parents=True)
    (repo / "scripts" / "qa" / "script_policy_allowlist.json").write_text("{}")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    inventory = compute_inventory(repo, "HEAD")
    assert "scripts/qa/script_policy_allowlist.json" not in inventory["scripts"]


def test_diff_against_baseline_flags_a_new_script_as_a_violation() -> None:
    current = {
        "scripts": ["scripts/new_tool.py"],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {},
    }
    baseline = {"scripts": [], "executables": [], "workflows": [], "package_json_scripts": {}}
    violations = diff_against_baseline(current, baseline)
    assert any(v.path == "scripts/new_tool.py" for v in violations)


def test_diff_against_baseline_allows_an_already_approved_script() -> None:
    current = {
        "scripts": ["scripts/existing.py"],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {},
    }
    baseline = {
        "scripts": ["scripts/existing.py"],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {},
    }
    assert diff_against_baseline(current, baseline) == []


def test_diff_against_baseline_flags_a_new_package_json_lifecycle_command() -> None:
    current = {
        "scripts": [],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {"frontend/package.json": ["build", "postinstall"]},
    }
    baseline = {
        "scripts": [],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {"frontend/package.json": ["build"]},
    }
    violations = diff_against_baseline(current, baseline)
    assert any("postinstall" in v.path for v in violations)


def test_diff_against_baseline_flags_a_new_ci_workflow_file() -> None:
    current = {
        "scripts": [],
        "executables": [],
        "workflows": [".github/workflows/new-unreviewed.yml"],
        "package_json_scripts": {},
    }
    baseline = {"scripts": [], "executables": [], "workflows": [], "package_json_scripts": {}}
    violations = diff_against_baseline(current, baseline)
    assert any(v.path == ".github/workflows/new-unreviewed.yml" for v in violations)


def test_baseline_is_read_from_the_trusted_ref_not_the_candidates_own_edit(tmp_path: Path) -> None:
    """GitHub #384's own 'prove enforcement' table: modifying the allowlist
    to approve the same change must not let a PR self-approve. The checker
    must read the baseline from --baseline-ref (the reviewed base branch),
    never from the candidate's own working tree/HEAD, even when the
    candidate commit also edits the baseline file in the same diff."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "scripts" / "qa").mkdir(parents=True)
    baseline_path = repo / "scripts" / "qa" / "script_policy_allowlist.json"
    empty_baseline = {"scripts": [], "executables": [], "workflows": [], "package_json_scripts": {}}
    baseline_path.write_text(json.dumps(empty_baseline))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline: nothing approved yet")
    base_sha = _head_sha(repo)

    # The "attack": the same candidate commit adds an unapproved script
    # AND edits the allowlist to approve it, hoping the checker trusts
    # the candidate's own copy of the policy file.
    (repo / "scripts" / "sneaky.py").write_text("print('unapproved')\n")
    self_approved_baseline = {
        "scripts": ["scripts/sneaky.py"],
        "executables": [],
        "workflows": [],
        "package_json_scripts": {},
    }
    baseline_path.write_text(json.dumps(self_approved_baseline))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add script and self-approve via the allowlist")

    baseline_content = read_file_at_ref(repo, base_sha, "scripts/qa/script_policy_allowlist.json")
    assert baseline_content is not None
    baseline = json.loads(baseline_content)
    current = compute_inventory(repo, "HEAD")
    violations = diff_against_baseline(current, baseline)

    assert any(v.path == "scripts/sneaky.py" for v in violations), (
        "self-approval via editing the allowlist in the same commit must still fail"
    )


def test_a_separately_merged_baseline_update_does_approve_the_script(tmp_path: Path) -> None:
    """The flip side of the test above: once the allowlist update has
    itself landed on the base branch (a separate, already-reviewed
    commit), the same script is no longer flagged - the mechanism
    doesn't block legitimate, properly-sequenced approvals."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "scripts" / "qa").mkdir(parents=True)
    baseline_path = repo / "scripts" / "qa" / "script_policy_allowlist.json"
    baseline_path.write_text(
        json.dumps({"scripts": ["scripts/new_tool.py"], "executables": [], "workflows": [], "package_json_scripts": {}})
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline: approve scripts/new_tool.py ahead of time")
    base_sha = _head_sha(repo)

    (repo / "scripts" / "new_tool.py").write_text("print('now actually added')\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add the already-approved script")

    baseline_content = read_file_at_ref(repo, base_sha, "scripts/qa/script_policy_allowlist.json")
    assert baseline_content is not None
    baseline = json.loads(baseline_content)
    current = compute_inventory(repo, "HEAD")
    violations = diff_against_baseline(current, baseline)

    assert violations == []
