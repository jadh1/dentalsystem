#!/usr/bin/env python3
"""Fetch every issue (open + closed) from a GitHub repo, with real pagination.

GitHub #205/#203/#204: the CI workflow's "Fetch DF defect backlog" step used
`gh issue list --state all --limit 200`, a single-shot request — this repo
already had 204 issues (confirmed live) before this was written, so 4+ were
silently missing from every QA dashboard, with no error of any kind.

`gh api --paginate` follows the REST `Link` header to every page on its own
(never a hardcoded page count); `--slurp` wraps the pages into one outer
JSON array, one element per page (each itself an array), so the result
needs exactly one flatten. The Issues REST endpoint
(`/repos/{repo}/issues`) also returns pull requests interleaved with
genuine issues — a PR response carries a `pull_request` key an issue never
does; this script's consumers want issues only, so those are filtered out
here rather than by every caller re-deriving the same check.

A non-zero `gh` exit code (auth failure, rate limit, network error) raises
`subprocess.CalledProcessError` — never silently returns `[]`, which would
be indistinguishable from "this repo genuinely has zero issues."

Usage:
    python scripts/qa/fetch_all_issues.py --repo owner/repo --out defects.json
"""

from __future__ import annotations

import argparse
import json
import subprocess


def fetch_all_issues(repo: str) -> list[dict]:
    result = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/issues?state=all&per_page=100"],
        capture_output=True,
        text=True,
        check=True,
    )
    pages: list[list[dict]] = json.loads(result.stdout) if result.stdout.strip() else []
    flat = [item for page in pages for item in page]
    return [item for item in flat if "pull_request" not in item]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="owner/repo")
    parser.add_argument("--out", required=True, help="path to write the JSON issue list")
    args = parser.parse_args()

    issues = fetch_all_issues(args.repo)
    with open(args.out, "w") as f:
        json.dump(issues, f, indent=2)
    print(f"wrote {args.out}: {len(issues)} issue(s) (pull requests excluded)")


if __name__ == "__main__":
    main()
