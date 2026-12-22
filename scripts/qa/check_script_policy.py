#!/usr/bin/env python3
"""GitHub #384 §2: reject unapproved executable/script/tool additions.

Flags any new script/tool file (under scripts/, backend/scripts/,
frontend/scripts/), any newly executable file, any new CI workflow file,
or any new package.json lifecycle command that isn't already present in
the reviewed baseline (`scripts/qa/script_policy_allowlist.json`).

The decisive design point (GitHub #384's own "prove enforcement" table,
row "Modify the allowlist to approve the same change"): the baseline is
always read via `--baseline-ref` — the PR's *base* commit, already
merged and reviewed — never from the candidate's own working tree or
HEAD. A PR cannot self-approve a new script by editing the allowlist in
the same diff; that edit only takes effect for the *next* PR, once this
one has itself been reviewed and merged. See
test_check_script_policy.py::test_baseline_is_read_from_the_trusted_ref_
not_the_candidates_own_edit for a worked proof of this.

Usage:
    python scripts/qa/check_script_policy.py \\
        --repo-root . --baseline-ref origin/main --candidate-ref HEAD
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

_SCRIPT_DIRS = ("scripts/", "backend/scripts/", "frontend/scripts/")
_IGNORED_SUFFIXES = ("/CLAUDE.md", "/CHANGELOG.md", "/__init__.py", ".json")
_PACKAGE_JSON_PATHS = ("frontend/package.json",)
_WORKFLOW_DIR = ".github/workflows/"
_EXECUTABLE_MODE = "100755"


@dataclass(frozen=True)
class Violation:
    path: str
    rule: str

    def __str__(self) -> str:
        return f"{self.path}: {self.rule}"


def _run_git(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def list_tracked_files_at_ref(repo_root: Path, ref: str) -> dict[str, str]:
    """path -> git file mode ("100755", "100644", ...) at the given ref."""
    out = _run_git(repo_root, "ls-tree", "-r", ref)
    files: dict[str, str] = {}
    for line in out.splitlines():
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode = meta.split()[0]
        files[path] = mode
    return files


def read_file_at_ref(repo_root: Path, ref: str, path: str) -> str | None:
    try:
        return _run_git(repo_root, "show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return None


def _script_tool_paths(files: dict[str, str]) -> set[str]:
    return {
        path
        for path in files
        if any(path.startswith(d) for d in _SCRIPT_DIRS)
        and not path.endswith(_IGNORED_SUFFIXES)
    }


def _executable_paths(files: dict[str, str]) -> set[str]:
    return {path for path, mode in files.items() if mode == _EXECUTABLE_MODE}


def _workflow_paths(files: dict[str, str]) -> set[str]:
    return {path for path in files if path.startswith(_WORKFLOW_DIR)}


def _package_json_script_keys(repo_root: Path, ref: str) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for rel in _PACKAGE_JSON_PATHS:
        content = read_file_at_ref(repo_root, ref, rel)
        if content is None:
            continue
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            continue
        result[rel] = set(data.get("scripts", {}).keys())
    return result


def compute_inventory(repo_root: Path, ref: str) -> dict:
    files = list_tracked_files_at_ref(repo_root, ref)
    return {
        "scripts": sorted(_script_tool_paths(files)),
        "executables": sorted(_executable_paths(files)),
        "workflows": sorted(_workflow_paths(files)),
        "package_json_scripts": {
            path: sorted(keys) for path, keys in _package_json_script_keys(repo_root, ref).items()
        },
    }


def diff_against_baseline(current: dict, baseline: dict) -> list[Violation]:
    violations: list[Violation] = []
    for path in sorted(set(current["scripts"]) - set(baseline.get("scripts", []))):
        violations.append(Violation(path, "new script/tool file not in the reviewed baseline (GitHub #384)"))
    for path in sorted(set(current["executables"]) - set(baseline.get("executables", []))):
        violations.append(Violation(path, "new executable file not in the reviewed baseline (GitHub #384)"))
    for path in sorted(set(current["workflows"]) - set(baseline.get("workflows", []))):
        violations.append(Violation(path, "new CI workflow file not in the reviewed baseline (GitHub #384)"))
    for path, keys in current["package_json_scripts"].items():
        baseline_keys = set(baseline.get("package_json_scripts", {}).get(path, []))
        for key in sorted(set(keys) - baseline_keys):
            violations.append(
                Violation(
                    f"{path}#scripts.{key}",
                    "new package lifecycle command not in the reviewed baseline (GitHub #384)",
                )
            )
    return violations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-root", default=".")
    parser.add_argument(
        "--baseline-ref",
        required=True,
        help="trusted ref to read the policy baseline from (e.g. the PR base SHA)",
    )
    parser.add_argument("--candidate-ref", default="HEAD", help="ref to check (e.g. the PR head SHA)")
    parser.add_argument("--baseline-path", default="scripts/qa/script_policy_allowlist.json")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    baseline_content = read_file_at_ref(repo_root, args.baseline_ref, args.baseline_path)
    baseline = json.loads(baseline_content) if baseline_content else {}

    current = compute_inventory(repo_root, args.candidate_ref)
    violations = diff_against_baseline(current, baseline)

    if violations:
        print(f"Script/tool policy check FAILED - {len(violations)} unapproved addition(s):")
        for v in violations:
            print(f"  - {v}")
        print(
            "\nTo approve: add the path to "
            f"{args.baseline_path} in a SEPARATE, independently reviewed PR that merges to "
            "the base branch first. Editing the allowlist in this same PR has no effect - "
            "the baseline is always read from the base ref, never the candidate's own diff."
        )
        raise SystemExit(1)

    print(
        f"Script/tool policy check passed - {len(current['scripts'])} script(s), "
        f"{len(current['executables'])} executable(s), {len(current['workflows'])} workflow(s) "
        "baselined."
    )


if __name__ == "__main__":
    main()
