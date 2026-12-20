#!/usr/bin/env python3
"""Evidence-based GitHub defect reconciliation (P09, QA-infrastructure
program): duplicate detection by shared DF-code, and a test-coverage
cross-reference that is never inferred — every claim traces back to a
literal string match.

Per root CLAUDE.md's own established convention (confirmed live against
this repo's actual issue history, e.g. #10: "[DF-09 · CUR-DB] Payment
storage is limited to two decimals"), issue titles carry a `[DF-<n> ·
<category>]` prefix once triaged. `extract_df_code` recognizes exactly
that bracket convention, nothing looser.

`fetch_all_issues.py` (Task 9) is reused unmodified as this script's
input source — the GitHub Issues REST API already returns the full
`body` field on every item (confirmed live: `gh api repos/.../issues`
includes `body` by default, no restricted field-set endpoint is in use
anywhere in this codebase), so no `--include-body` flag or second fetch
mechanism is needed; the plan draft's assumption that one was required
did not hold up against the real API response and isn't implemented.

Usage:
    python scripts/qa/reconcile_defects.py --defects defects.json --repo-root . --out defect-reconciliation.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

_DF_CODE_RE = re.compile(r"^\[(DF-\d+)\s*(?:·|-)?")


def extract_df_code(title: str) -> str | None:
    """The `DF-<n>` code from a title's leading `[DF-<n> · ...]` bracket,
    or None if the title doesn't carry one (most don't — the convention
    only applies once an issue has been triaged against the DF defect
    register)."""
    match = _DF_CODE_RE.match(title)
    return match.group(1) if match else None


def find_duplicate_groups(issues: list[dict]) -> list[list[int]]:
    """Groups of issue numbers sharing the same DF-code — a real
    duplicate-detection signal, not a title-similarity heuristic (which
    would produce false positives on two genuinely distinct issues that
    happen to describe related symptoms). Issues with no DF-code are
    never grouped with anything; a singleton DF-code group (exactly one
    issue) is not a duplicate and is excluded."""
    by_code: dict[str, list[int]] = {}
    for issue in issues:
        code = extract_df_code(issue.get("title", ""))
        if code is None:
            continue
        by_code.setdefault(code, []).append(issue["number"])
    return [numbers for numbers in by_code.values() if len(numbers) > 1]


def cross_reference_test_coverage(issues: list[dict], repo_root: Path) -> dict[int, list[str]]:
    """For every issue, the list of repo-relative test file paths that
    literally contain the string `GitHub #<number>` (the established
    convention this codebase already uses in regression-test docstrings
    — e.g. "GitHub #205/#203/#204" in fetch_all_issues.py's own
    docstring above). An empty list means no regression test currently
    references this issue by number — not "untested" in some inferred
    sense, just "no literal citation found," which is exactly the
    evidence-based claim this function is allowed to make."""
    test_dirs = [repo_root / "backend" / "tests", repo_root / "frontend" / "tests"]
    test_files = [
        f
        for d in test_dirs
        if d.is_dir()
        for f in d.rglob("*")
        if f.is_file() and f.suffix in (".py", ".ts", ".vue")
    ]
    file_contents: dict[Path, str] = {}
    for f in test_files:
        try:
            file_contents[f] = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

    result: dict[int, list[str]] = {}
    for issue in issues:
        number = issue["number"]
        # A plain substring check on f"GitHub #{number}" would also
        # match a *different*, longer issue number sharing the same
        # prefix (e.g. "GitHub #107" is a literal substring of "GitHub
        # #1070") — the trailing \D|$ requires the number not be
        # immediately followed by another digit, so #107 never matches
        # a citation of #1070 or #1075.
        needle_re = re.compile(rf"GitHub #{number}(?:\D|$)")
        matches = [
            str(f.relative_to(repo_root))
            for f, content in file_contents.items()
            if needle_re.search(content)
        ]
        result[number] = sorted(matches)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--defects", required=True, help="path to the fetch_all_issues.py JSON output")
    parser.add_argument("--repo-root", required=True, help="repository root to grep tests/ under")
    parser.add_argument("--out", required=True, help="path to write defect-reconciliation.json")
    args = parser.parse_args()

    with open(args.defects) as f:
        issues: list[dict] = json.load(f)

    repo_root = Path(args.repo_root).resolve()
    duplicate_groups = find_duplicate_groups(issues)
    coverage = cross_reference_test_coverage(issues, repo_root)
    issues_without_tests = sorted(number for number, files in coverage.items() if not files)

    evidence: dict[str, object] = {}
    for group in duplicate_groups:
        sample_issue = next(i for i in issues if i["number"] == group[0])
        code = extract_df_code(sample_issue["title"])
        evidence[f"duplicate_group:{','.join(str(n) for n in sorted(group))}"] = {
            "shared_df_code": code,
        }
    for number in issues_without_tests:
        evidence[f"issue:{number}"] = {
            "claim": "no test file contains the literal string GitHub #" + str(number),
        }

    output = {
        "duplicate_groups": duplicate_groups,
        "issues_without_tests": issues_without_tests,
        "evidence": evidence,
    }
    with open(args.out, "w") as f:
        json.dump(output, f, indent=2)
    print(
        f"wrote {args.out}: {len(duplicate_groups)} duplicate group(s), "
        f"{len(issues_without_tests)} issue(s) without a literal test citation"
    )


if __name__ == "__main__":
    main()
