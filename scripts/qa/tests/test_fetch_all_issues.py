"""Regression tests for scripts/qa/fetch_all_issues.py.

Run with: python -m pytest scripts/qa/tests/ -v

GitHub #205/#203/#204: the previous CI step (`gh issue list --limit 200`)
silently truncated a repo that already had 204+ issues. These tests pin
down the two properties that fix depends on: real pagination (not a
hardcoded limit) and a loud failure on a genuine `gh` execution error
(never a silent empty list indistinguishable from "zero issues").
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fetch_all_issues import fetch_all_issues, main  # noqa: E402


def _issue(number: int, is_pr: bool = False) -> dict:
    item = {"number": number, "title": f"issue {number}", "state": "open"}
    if is_pr:
        item["pull_request"] = {"url": "https://example.com"}
    return item


def _fake_run(stdout: str, returncode: int = 0):
    def _run(*args, **kwargs):
        if returncode != 0:
            raise subprocess.CalledProcessError(returncode, args[0], output=stdout, stderr="boom")
        return subprocess.CompletedProcess(args[0], returncode, stdout=stdout, stderr="")

    return _run


def test_fetch_all_issues_follows_pagination(monkeypatch):
    # Simulates `gh api --paginate --slurp` across what would be 3 real
    # pages at per_page=100 — 250 issues worth, well past any hardcoded
    # --limit 200 — and asserts every one of them comes back, not just
    # the first page's worth.
    pages = [[_issue(n) for n in range(start, start + 100)] for start in (1, 101, 201)]
    # Last page only has 50 (250 total).
    pages[-1] = [_issue(n) for n in range(201, 251)]
    stdout = json.dumps(pages)
    monkeypatch.setattr(subprocess, "run", _fake_run(stdout))

    issues = fetch_all_issues("owner/repo")
    assert len(issues) == 250
    assert {i["number"] for i in issues} == set(range(1, 251))


def test_fetch_all_issues_filters_out_pull_requests(monkeypatch):
    pages = [[_issue(1), _issue(2, is_pr=True), _issue(3)]]
    monkeypatch.setattr(subprocess, "run", _fake_run(json.dumps(pages)))

    issues = fetch_all_issues("owner/repo")
    assert {i["number"] for i in issues} == {1, 3}


def test_fetch_all_issues_raises_loudly_on_gh_failure(monkeypatch):
    # An execution failure (auth, rate-limit, network) must never look
    # identical to "this repo genuinely has zero issues" — it must raise,
    # not return [].
    monkeypatch.setattr(subprocess, "run", _fake_run("", returncode=1))

    with pytest.raises(subprocess.CalledProcessError):
        fetch_all_issues("owner/repo")


def test_fetch_all_issues_on_a_genuinely_empty_repo_returns_empty_list(monkeypatch):
    # The one legitimate case that DOES return [] — gh succeeded
    # (returncode 0) and the repo really does have zero issues.
    monkeypatch.setattr(subprocess, "run", _fake_run(json.dumps([[]])))

    assert fetch_all_issues("owner/repo") == []


def test_main_writes_the_full_list_to_out(tmp_path, monkeypatch):
    pages = [[_issue(1), _issue(2)]]
    monkeypatch.setattr(subprocess, "run", _fake_run(json.dumps(pages)))
    out = tmp_path / "defects.json"
    monkeypatch.setattr(sys, "argv", ["prog", "--repo", "owner/repo", "--out", str(out)])

    main()

    written = json.loads(out.read_text())
    assert {i["number"] for i in written} == {1, 2}
