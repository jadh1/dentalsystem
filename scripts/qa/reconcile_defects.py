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
import ast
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
    # scripts/qa/tests (this QA-infrastructure program's own test suite,
    # e.g. test_check_script_policy.py citing "GitHub #384 §2") lives
    # outside both backend/tests and frontend/tests — omitting it produced
    # a real false positive in issues_without_tests for any issue whose
    # only regression coverage is QA-tooling-level rather than application-
    # level (found during #387's own triage, 2026-12-24: #384 already had
    # a literal citation this scan was never looking for).
    test_dirs = [
        repo_root / "backend" / "tests",
        repo_root / "frontend" / "tests",
        repo_root / "scripts" / "qa" / "tests",
    ]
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


def discover_backend_modules(repo_root: Path) -> list[str]:
    """Every module directory under backend/app/modules/ that has its own
    __init__.py — the actual current module inventory, read live from the
    tree, never a hand-maintained list (GitHub #383's own caution: "Do not
    assume the previous module count remains accurate")."""
    modules_dir = repo_root / "backend" / "app" / "modules"
    if not modules_dir.is_dir():
        return []
    return sorted(
        p.name
        for p in modules_dir.iterdir()
        if p.is_dir() and (p / "__init__.py").is_file() and not p.name.startswith("_")
    )


def _references_module(content: str, module: str) -> bool:
    """A file "attributes" to a module if it imports from it, hits its
    API path, or names it as a path segment — the same three signals
    GitHub #383's own static inventory used ("module directory, import
    or API path"). Deliberately a substring/regex check, not AST
    resolution — GitHub #383's own register is explicit that this
    counts overlap, incidental references, and misses aliases; this is
    a review signal, not a precise coverage claim, and is documented as
    such everywhere this function's output is used."""
    patterns = (
        rf"app\.modules\.{re.escape(module)}\b",
        rf"/api/v1/{re.escape(module)}\b",
        rf"modules/{re.escape(module)}/",
        rf"module_layers/{re.escape(module)}/",
    )
    return any(re.search(p, content) for p in patterns)


def _iter_test_functions(tree: ast.Module) -> list[ast.AsyncFunctionDef | ast.FunctionDef]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test")
    ]


def _direct_asserts(func: ast.AST) -> list[ast.Assert]:
    """Every `assert` statement in `func`'s own body — never descending
    into a nested function/class def, so an assert made by a *helper*
    defined inside the test (or any function it merely calls) is never
    counted as the test's own "direct" assert. `ast.walk` alone doesn't
    stop at nested scopes, so this walks manually instead."""
    found: list[ast.Assert] = []

    def _visit(node: ast.AST, is_root: bool) -> None:
        if not is_root and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.Assert):
            found.append(node)
        for child in ast.iter_child_nodes(node):
            _visit(child, is_root=False)

    _visit(func, is_root=True)
    return found


def _is_status_code_only(func: ast.AST) -> bool:
    """True if `func` has at least one direct assert, and EVERY direct
    assert's source text mentions `status_code` — the "S" column GitHub
    #383 asks for: a test that only ever checks an HTTP status code,
    never the actual persisted/business outcome."""
    asserts = _direct_asserts(func)
    if not asserts:
        return False
    return all("status_code" in ast.dump(a.test) for a in asserts)


def module_test_inventory(repo_root: Path) -> dict[str, dict[str, int]]:
    """Per-module B/F/E/S/N counts, matching GitHub #383's own column
    definitions exactly — computed live from the current tree on every
    run (never hand-retyped, so it can't go stale the way a written
    table immediately does). B = backend test files referencing the
    module; F = non-E2E frontend test files; E = frontend E2E spec
    files; S = backend test functions with direct asserts that only
    ever mention status_code; N = backend test functions with no direct
    assert at all.
    """
    modules = discover_backend_modules(repo_root)
    inventory: dict[str, dict[str, int]] = {m: {"B": 0, "F": 0, "E": 0, "S": 0, "N": 0} for m in modules}

    backend_tests = repo_root / "backend" / "tests"
    if backend_tests.is_dir():
        for f in backend_tests.rglob("test_*.py"):
            try:
                content = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            matched_modules = [m for m in modules if _references_module(content, m)]
            if not matched_modules:
                continue
            try:
                tree = ast.parse(content, filename=str(f))
            except SyntaxError:
                tree = None
            s_count = n_count = 0
            if tree is not None:
                for func in _iter_test_functions(tree):
                    if not _direct_asserts(func):
                        n_count += 1
                    elif _is_status_code_only(func):
                        s_count += 1
            for m in matched_modules:
                inventory[m]["B"] += 1
                inventory[m]["S"] += s_count
                inventory[m]["N"] += n_count

    frontend_tests = repo_root / "frontend" / "tests"
    if frontend_tests.is_dir():
        for f in frontend_tests.rglob("*"):
            if not f.is_file() or f.suffix != ".ts":
                continue
            is_e2e = f.name.endswith(".spec.ts")
            is_unit = f.name.endswith(".test.ts")
            if not (is_e2e or is_unit):
                continue
            try:
                content = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in modules:
                if _references_module(content, m):
                    inventory[m]["E" if is_e2e else "F"] += 1

    return inventory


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
    module_inventory = module_test_inventory(repo_root)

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
        "module_test_inventory": module_inventory,
        "evidence": evidence,
    }
    with open(args.out, "w") as f:
        json.dump(output, f, indent=2)
    print(
        f"wrote {args.out}: {len(duplicate_groups)} duplicate group(s), "
        f"{len(issues_without_tests)} issue(s) without a literal test citation, "
        f"{len(module_inventory)} module(s) in the test inventory"
    )


if __name__ == "__main__":
    main()
