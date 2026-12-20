#!/usr/bin/env python3
"""Merge pytest/vitest/Playwright reports into one execution.json.

Every one of the four known suites (backend_pytest, frontend_vitest,
frontend_playwright, frontend_accessibility) always appears in the output
with an explicit `status`:

- "ok"           — a report was found and parsed, with 1+ tests in it, and
                    nothing else went wrong.
- "incomplete"   — a report was found and parsed, and whatever per-test
                    results it did contain are preserved and counted
                    normally (even if that's zero), but a runner-level
                    problem was ALSO recorded in `errors` — a Vitest file
                    that crashed before producing any assertions, a
                    Playwright `interrupted` result, or a global/
                    setup-level error the JSON report carries outside any
                    individual test (GitHub #134, DF-130). This status
                    exists so a worker crash or a runner-level error can
                    never look identical to a clean, genuinely-empty run
                    or to a fully passing one — it is never folded into
                    "ok" by only reading individual test records.
- "empty"        — a report was found and parsed, but contained zero tests
                    and zero runner-level errors. Different from
                    "not_executed": the suite genuinely ran and reported
                    nothing, vs. never producing a report at all.
- "not_executed" — no report path was given, or the given path doesn't exist.
                    This suite contributes nothing to `totals` — it is never
                    folded into "passing" by omission.
- "error"        — a report path existed but couldn't be parsed at all
                    (malformed XML/JSON, or valid JSON missing a top-level
                    collection this script requires, e.g. no `testResults`/
                    `suites` key — a wrong-shaped report, not a runner
                    failure inside an otherwise-valid one). The parse error
                    is recorded in `error`; this suite also contributes
                    nothing to `totals`. Distinct from "incomplete": this
                    is "the report itself can't be trusted," not "the
                    report is trustworthy but says something broke."

Cross-shard duplicate detection (backend JUnit only): `--junit` is repeatable
because pytest runs are sharded (backend/ci_shard.py hashes each test's
nodeid to exactly one shard — shards are supposed to be disjoint). If the
same test name shows up in more than one `--junit` file, that is *always* a
real integrity problem — either a sharding bug, or (as happened once in this
program) two shard arguments accidentally pointing at the same report file.
Duplicates are never silently double-counted: the test is counted once in
totals, any disagreement between occurrences is resolved by preferring
"failed" over "passed" (so a flaky-looking pass can never hide a real
failure), and every duplicate is recorded in `integrity_warnings` so it is
visible, not swept under the rug.

Retries: Playwright's own `results[]` array already holds every attempt for
a single test; this script records the final attempt's status plus a
`retries` count (`len(results) - 1`), so a test that failed twice then
passed is reported as passed-with-2-retries, not as three separate tests.

Parameterized pytest/Vitest cases are already distinct by construction —
pytest's own JUnit `name` attribute and Vitest's `title` both include the
`[param]`/parametrize suffix, so two cases of the same parameterized test
never collide as long as their parameters differ (verified by
scripts/qa/tests/test_aggregate_execution_report.py).

Accessibility (GitHub #130, DF-126): the axe-core a11y suite runs as a
separate Playwright invocation from the main e2e run (its own JSON report,
`playwright-report-a11y.json`) and is advisory — CI runs it with
`continue-on-error: true` so a violation never blocks a merge. That gating
policy lives entirely in the CI workflow and is untouched here; this script
only controls whether the suite's *outcome* is visible. Before this suite
existed, a failing or entirely missing accessibility run was invisible in
the combined report — only `frontend_playwright` (the main e2e run) was
represented. `--accessibility` is parsed with the same `parse_playwright`
reader as `--playwright` (identical JSON shape) but reported under its own
`frontend_accessibility` key, with its own independent `not_executed`/
`error`/`empty`/`ok` status — never merged into `frontend_playwright`'s
counts, so a passing e2e run can never mask a failing or absent a11y run,
and a 2x-counted test can never happen since the two suites never see the
same report file.

Usage:
    python scripts/qa/aggregate_execution_report.py \
        --junit backend/junit-shard-0.xml --junit backend/junit-shard-1.xml \
        --vitest frontend/vitest-report.json \
        --playwright frontend/playwright-report-e2e.json \
        --accessibility frontend/playwright-report-a11y.json \
        --out execution.json
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

EXPECTED_SUITES = (
    "backend_pytest",
    "frontend_vitest",
    "frontend_playwright",
    "frontend_accessibility",
    "security_semgrep",
    "security_trivy",
    "typecheck_pyright",
)

# Every suite belongs to exactly one of three domains for dashboard
# presentation — "test" (pass/fail execution statistics, including a11y:
# axe-core findings via Playwright are still pass/fail test assertions, not
# a fourth parallel domain), "security" (SARIF findings), or "typecheck"
# (Pyright diagnostics). A cross-cutting "infrastructure failures" view is
# derived separately (any suite whose own `status` is "not_executed"/"error",
# regardless of which domain it belongs to) — it is not a fourth key here.
#
# Reconciled 2026-12-20: this branch's own checkpoint (0f0922a9) named the
# accessibility suite "frontend_playwright_a11y" / `--playwright-a11y`,
# independently of GitHub #130 (DF-126) landing on `main` under the name
# "frontend_accessibility" / `--accessibility` in the meantime. Kept main's
# name — it's already the live CI contract (`ci.yml` already invokes
# `--accessibility reports/playwright-report-a11y.json`) — and dropped the
# duplicate flag/key from this branch rather than carrying two names for
# one suite.
SUITE_CATEGORY: dict[str, str] = {
    "backend_pytest": "test",
    "frontend_vitest": "test",
    "frontend_playwright": "test",
    "frontend_accessibility": "test",
    "security_semgrep": "security",
    "security_trivy": "security",
    "typecheck_pyright": "typecheck",
}


class MalformedReportError(ValueError):
    """Raised when a report is valid JSON but missing a collection this script requires.

    Distinct from a file-level/runner error *inside* an otherwise-usable
    report (see `parse_vitest`/`parse_playwright`'s `errors` return value) —
    this means the report's top-level shape itself can't be trusted, e.g. a
    bare `{}` with no `testResults`/`suites` key at all (GitHub #134).
    """


def parse_junit(path: Path) -> list[dict[str, Any]]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    tests: list[dict[str, Any]] = []
    for suite in suites:
        for case in suite.findall("testcase"):
            status = "passed"
            if case.find("failure") is not None or case.find("error") is not None:
                status = "failed"
            elif case.find("skipped") is not None:
                status = "skipped"
            tests.append(
                {
                    "name": f"{case.get('classname', '')}::{case.get('name', '')}",
                    "status": status,
                    "duration_s": float(case.get("time", 0.0)),
                }
            )
    return tests


def parse_vitest(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (tests, errors).

    `errors` (GitHub #134) holds one entry per test FILE that crashed before
    producing any individual assertion (a syntax error, an unhandled
    rejection, a hook that threw) — Vitest's own JSON reporter still lists
    that file in `testResults` with `status: "failed"` and an empty/missing
    `assertionResults`, which previously vanished silently: iterating zero
    assertions contributes nothing to `tests`, so the whole file's failure
    never surfaced anywhere. A completely missing `testResults` key (wrong
    report shape entirely, not a runner failure inside a valid one) raises
    `MalformedReportError` instead of defaulting to `[]` and looking like a
    clean, genuinely empty run.
    """
    data = json.loads(path.read_text())
    if "testResults" not in data:
        raise MalformedReportError(f"{path}: no 'testResults' key — not a Vitest JSON report")
    tests: list[dict[str, Any]] = []
    errors: list[str] = []
    for file_result in data["testResults"]:
        file_name = file_result.get("name", "<unknown file>")
        assertions = file_result.get("assertionResults", [])
        if not assertions and file_result.get("status") == "failed":
            message = file_result.get("message") or "file failed before any test ran (no assertions recorded)"
            errors.append(f"{file_name}: {message}")
            continue
        for assertion in assertions:
            status = {"passed": "passed", "failed": "failed"}.get(
                assertion.get("status"), "skipped"
            )
            tests.append(
                {
                    "name": f"{file_name}::{assertion.get('title', '')}",
                    "status": status,
                    "duration_s": (assertion.get("duration") or 0) / 1000,
                }
            )
    return tests, errors


def parse_playwright(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (tests, errors).

    `errors` (GitHub #134) holds Playwright's own top-level `errors[]` —
    global setup/teardown failures the JSON report carries outside any
    individual test, previously read nowhere at all. The per-test status
    map also now maps `"interrupted"` (a worker crashed or the run was
    cancelled mid-test) to `"failed"` explicitly — it used to fall through
    to the same default as a genuine, voluntary skip, which is exactly the
    kind of runner-level failure this script must never silently relabel
    as uninteresting. A completely missing `suites` key (wrong report shape
    entirely) raises `MalformedReportError` instead of defaulting to `[]`.
    """
    data = json.loads(path.read_text())
    if "suites" not in data:
        raise MalformedReportError(f"{path}: no 'suites' key — not a Playwright JSON report")
    tests: list[dict[str, Any]] = []

    def walk(suite: dict[str, Any], prefix: str) -> None:
        title = f"{prefix} > {suite.get('title', '')}" if prefix else suite.get("title", "")
        for spec in suite.get("specs", []):
            for t in spec.get("tests", []):
                results = t.get("results", [])
                last = results[-1] if results else {}
                status = {
                    "passed": "passed",
                    "failed": "failed",
                    "timedOut": "failed",
                    "interrupted": "failed",
                }.get(last.get("status"), "skipped")
                evidence = [a.get("path") for a in last.get("attachments", []) if a.get("path")]
                tests.append(
                    {
                        "name": f"{title} > {spec.get('title', '')}",
                        "status": status,
                        "duration_s": (last.get("duration") or 0) / 1000,
                        "retries": max(len(results) - 1, 0),
                        "evidence": evidence,
                    }
                )
        for child in suite.get("suites", []):
            walk(child, title)

    for suite in data["suites"]:
        walk(suite, "")

    errors = [
        (e.get("message") or json.dumps(e)) if isinstance(e, dict) else str(e)
        for e in data.get("errors", [])
    ]
    return tests, errors


def parse_sarif(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (tests, errors) — the second element is always [] for SARIF;
    kept for signature parity with parse_vitest/parse_playwright so
    build_simple_suite can call every parser the same way."""
    data = json.loads(path.read_text())
    tests: list[dict[str, Any]] = []
    for run in data.get("runs", []):
        for result in run.get("results", []):
            rule_id = result.get("ruleId", "?")
            uri, line = "?", 0
            locations = result.get("locations") or []
            if locations:
                physical = locations[0].get("physicalLocation", {})
                uri = physical.get("artifactLocation", {}).get("uri", "?")
                line = physical.get("region", {}).get("startLine", 0)
            status = "failed" if result.get("level") == "error" else "skipped"
            tests.append(
                {"name": f"{rule_id} @ {uri}:{line}", "status": status, "duration_s": 0.0}
            )
    return tests, []


def parse_pyright(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (tests, errors) — see parse_sarif's docstring."""
    data = json.loads(path.read_text())
    tests: list[dict[str, Any]] = []
    for diagnostic in data["generalDiagnostics"]:
        rule_or_severity = diagnostic.get("rule", diagnostic.get("severity"))
        file_name = diagnostic["file"]
        line = diagnostic["range"]["start"]["line"] + 1
        status = "failed" if diagnostic["severity"] == "error" else "skipped"
        tests.append(
            {
                "name": f"{rule_or_severity} @ {file_name}:{line}",
                "status": status,
                "duration_s": 0.0,
            }
        )
    return tests, []


def dedupe_junit_tests(
    files_and_tests: list[tuple[Path, list[dict[str, Any]]]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Merge tests from multiple shard files, detecting cross-shard overlap.

    Returns (deduped_tests, warnings). A test name seen in more than one
    file is counted once — "failed" wins over any other status if the
    occurrences disagree — and every such name is reported in `warnings`.
    """
    by_name: dict[str, dict[str, Any]] = {}
    origin: dict[str, list[str]] = {}
    for path, tests in files_and_tests:
        for t in tests:
            name = t["name"]
            origin.setdefault(name, []).append(str(path))
            if name not in by_name:
                by_name[name] = t
            elif t["status"] == "failed" or by_name[name]["status"] != "failed":
                # Keep a failure if either occurrence failed; otherwise keep
                # whichever was already recorded — either way the test is
                # represented exactly once in the output.
                if t["status"] == "failed":
                    by_name[name] = t

    warnings = [
        f"test '{name}' appeared in {len(paths)} shard files ({', '.join(paths)}) — "
        "shards are expected to be disjoint (backend/ci_shard.py); counted once, "
        f"recorded status '{by_name[name]['status']}'"
        for name, paths in origin.items()
        if len(paths) > 1
    ]
    return list(by_name.values()), warnings


def summarize(tests: list[dict[str, Any]], errors: list[str] | None = None) -> dict[str, Any]:
    errors = errors or []
    # "incomplete" wins over both "ok" and "empty": a runner-level error
    # (a crashed file, an interrupted run, a global setup failure) must
    # never look identical to a clean suite just because the tests that DID
    # run are preserved and counted normally below (GitHub #134) — "empty"
    # specifically means nothing went wrong AND nothing ran.
    status = "incomplete" if errors else ("ok" if tests else "empty")
    return {
        "status": status,
        "total": len(tests),
        "passed": sum(1 for t in tests if t["status"] == "passed"),
        "failed": sum(1 for t in tests if t["status"] == "failed"),
        "skipped": sum(1 for t in tests if t["status"] == "skipped"),
        "tests": tests,
        "errors": errors,
    }


def not_executed() -> dict[str, Any]:
    return {
        "status": "not_executed",
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "tests": [],
        "errors": [],
    }


def errored(message: str) -> dict[str, Any]:
    return {
        "status": "error",
        "error": message,
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "tests": [],
        "errors": [],
    }


def build_backend_suite(junit_paths: list[str]) -> tuple[dict[str, Any], list[str]]:
    if not junit_paths:
        return not_executed(), []

    files_and_tests: list[tuple[Path, list[dict[str, Any]]]] = []
    parse_errors: list[str] = []
    for junit_path in junit_paths:
        p = Path(junit_path)
        if not p.exists():
            parse_errors.append(f"{p}: file does not exist")
            continue
        try:
            files_and_tests.append((p, parse_junit(p)))
        except ET.ParseError as exc:
            parse_errors.append(f"{p}: malformed XML ({exc})")

    if not files_and_tests:
        # Every given path was missing or malformed — not a silent omission.
        if parse_errors:
            return errored("; ".join(parse_errors)), []
        return not_executed(), []

    tests, dup_warnings = dedupe_junit_tests(files_and_tests)
    suite = summarize(tests)
    warnings = dup_warnings + [f"{e} (that shard's tests are missing from this report)" for e in parse_errors]
    return suite, warnings


def build_simple_suite(path_str: str | None, parse_fn) -> tuple[dict[str, Any], list[str]]:
    if not path_str:
        return not_executed(), []
    p = Path(path_str)
    if not p.exists():
        return not_executed(), []
    try:
        tests, errors = parse_fn(p)
    except json.JSONDecodeError as exc:
        return errored(f"{p}: invalid JSON ({exc})"), []
    except (KeyError, TypeError, MalformedReportError) as exc:
        return errored(f"{p}: unexpected report shape ({exc})"), []
    return summarize(tests, errors), []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--junit", action="append", default=[], help="pytest JUnit XML (repeatable)")
    parser.add_argument("--vitest", help="Vitest JSON reporter output")
    parser.add_argument("--playwright", help="Playwright JSON reporter output (main e2e run)")
    parser.add_argument(
        "--accessibility",
        help="Playwright JSON reporter output for the separate axe-core a11y run (GitHub #130)",
    )
    parser.add_argument("--semgrep", help="Semgrep SARIF output")
    parser.add_argument("--trivy", action="append", default=[], help="Trivy SARIF output (repeatable)")
    parser.add_argument("--pyright", help="Pyright JSON output")
    parser.add_argument("--out", required=True, help="Path to write execution.json")
    args = parser.parse_args()

    integrity_warnings: list[str] = []

    backend_suite, backend_warnings = build_backend_suite(args.junit)
    integrity_warnings.extend(backend_warnings)

    vitest_suite, _ = build_simple_suite(args.vitest, parse_vitest)
    playwright_suite, _ = build_simple_suite(args.playwright, parse_playwright)
    accessibility_suite, _ = build_simple_suite(args.accessibility, parse_playwright)
    semgrep_suite, _ = build_simple_suite(args.semgrep, parse_sarif)
    pyright_suite, _ = build_simple_suite(args.pyright, parse_pyright)

    # --trivy is repeatable (backend + frontend image scans) and concatenated
    # into one suite — the two images are scanned independently, so no
    # cross-file name collision is expected (unlike --junit's sharded tests).
    if not args.trivy:
        trivy_suite: dict[str, Any] = not_executed()
    else:
        trivy_tests: list[dict[str, Any]] = []
        trivy_errors: list[str] = []
        for trivy_path in args.trivy:
            p = Path(trivy_path)
            if not p.exists():
                continue
            try:
                tests, _ = parse_sarif(p)
                trivy_tests.extend(tests)
            except json.JSONDecodeError as exc:
                trivy_errors.append(f"{p}: invalid JSON ({exc})")
        if trivy_errors:
            trivy_suite = errored("; ".join(trivy_errors))
        elif not any(Path(p).exists() for p in args.trivy):
            trivy_suite = not_executed()
        else:
            trivy_suite = summarize(trivy_tests)

    suites = {
        "backend_pytest": backend_suite,
        "frontend_vitest": vitest_suite,
        "frontend_playwright": playwright_suite,
        "frontend_accessibility": accessibility_suite,
        "security_semgrep": semgrep_suite,
        "security_trivy": trivy_suite,
        "typecheck_pyright": pyright_suite,
    }
    assert set(suites) == set(EXPECTED_SUITES)
    for name, suite in suites.items():
        suite["category"] = SUITE_CATEGORY[name]

    # "ok"/"empty"/"incomplete" suites all count their real test totals —
    # "incomplete" still has usable per-test results (GitHub #134), so those
    # must not be dropped just because the suite also recorded a
    # runner-level error. Only "not_executed" and "error" are real zeros,
    # never folded into "passing" by omission.
    totals = {
        "total": sum(s["total"] for s in suites.values()),
        "passed": sum(s["passed"] for s in suites.values()),
        "failed": sum(s["failed"] for s in suites.values()),
        "skipped": sum(s["skipped"] for s in suites.values()),
    }

    report = {
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "branch": os.environ.get("GITHUB_REF_NAME", "local"),
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "environment": "ci" if os.environ.get("GITHUB_ACTIONS") == "true" else "local",
        "suites": suites,
        "totals": totals,
        "integrity_warnings": integrity_warnings,
    }

    Path(args.out).write_text(json.dumps(report, indent=2))
    not_run = [name for name, s in suites.items() if s["status"] in ("not_executed", "error")]
    incomplete = [name for name, s in suites.items() if s["status"] == "incomplete"]
    print(
        f"wrote {args.out}: {totals['total']} tests "
        f"({totals['passed']} passed, {totals['failed']} failed, {totals['skipped']} skipped)"
        + (f" — NOT EXECUTED/ERRORED: {', '.join(not_run)}" if not_run else "")
        + (f" — INCOMPLETE (runner-level errors, see 'errors'): {', '.join(incomplete)}" if incomplete else "")
        + (f" — {len(integrity_warnings)} integrity warning(s)" if integrity_warnings else "")
    )


if __name__ == "__main__":
    main()
