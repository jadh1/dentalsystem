#!/usr/bin/env python3
"""Merge pytest/vitest/Playwright reports into one execution.json.

Every one of the three known suites (backend_pytest, frontend_vitest,
frontend_playwright) always appears in the output with an explicit `status`:

- "ok"           — a report was found and parsed, with 1+ tests in it.
- "empty"        — a report was found and parsed, but contained zero tests.
                    Different from "not_executed": the suite genuinely ran
                    and reported nothing, vs. never producing a report at all.
- "not_executed" — no report path was given, or the given path doesn't exist.
                    This suite contributes nothing to `totals` — it is never
                    folded into "passing" by omission.
- "error"        — a report path existed but couldn't be parsed (malformed
                    XML/JSON, or valid JSON missing the keys this script
                    expects). The parse error is recorded in `error`; this
                    suite also contributes nothing to `totals`.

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

Usage:
    python scripts/qa/aggregate_execution_report.py \
        --junit backend/junit-shard-0.xml --junit backend/junit-shard-1.xml \
        --vitest frontend/vitest-report.json \
        --playwright frontend/playwright-report.json \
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
    "frontend_playwright_a11y",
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
SUITE_CATEGORY: dict[str, str] = {
    "backend_pytest": "test",
    "frontend_vitest": "test",
    "frontend_playwright": "test",
    "frontend_playwright_a11y": "test",
    "security_semgrep": "security",
    "security_trivy": "security",
    "typecheck_pyright": "typecheck",
}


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


def parse_vitest(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    tests: list[dict[str, Any]] = []
    for file_result in data.get("testResults", []):
        file_name = file_result.get("name", "")
        for assertion in file_result.get("assertionResults", []):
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
    return tests


def parse_playwright(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    tests: list[dict[str, Any]] = []

    def walk(suite: dict[str, Any], prefix: str) -> None:
        title = f"{prefix} > {suite.get('title', '')}" if prefix else suite.get("title", "")
        for spec in suite.get("specs", []):
            for t in spec.get("tests", []):
                results = t.get("results", [])
                last = results[-1] if results else {}
                status = {"passed": "passed", "failed": "failed", "timedOut": "failed"}.get(
                    last.get("status"), "skipped"
                )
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

    for suite in data.get("suites", []):
        walk(suite, "")
    return tests


def parse_sarif(path: Path) -> list[dict[str, Any]]:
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
    return tests


def parse_pyright(path: Path) -> list[dict[str, Any]]:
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
    return tests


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


def summarize(tests: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "status": "ok" if tests else "empty",
        "total": len(tests),
        "passed": sum(1 for t in tests if t["status"] == "passed"),
        "failed": sum(1 for t in tests if t["status"] == "failed"),
        "skipped": sum(1 for t in tests if t["status"] == "skipped"),
        "tests": tests,
    }


def not_executed() -> dict[str, Any]:
    return {"status": "not_executed", "total": 0, "passed": 0, "failed": 0, "skipped": 0, "tests": []}


def errored(message: str) -> dict[str, Any]:
    return {
        "status": "error",
        "error": message,
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "tests": [],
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
        tests = parse_fn(p)
    except json.JSONDecodeError as exc:
        return errored(f"{p}: invalid JSON ({exc})"), []
    except (KeyError, TypeError) as exc:
        return errored(f"{p}: unexpected report shape ({exc})"), []
    return summarize(tests), []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--junit", action="append", default=[], help="pytest JUnit XML (repeatable)")
    parser.add_argument("--vitest", help="Vitest JSON reporter output")
    parser.add_argument("--playwright", help="Playwright JSON reporter output")
    parser.add_argument("--playwright-a11y", help="Playwright a11y (axe-core) JSON reporter output")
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
    playwright_a11y_suite, _ = build_simple_suite(args.playwright_a11y, parse_playwright)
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
                trivy_tests.extend(parse_sarif(p))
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
        "frontend_playwright_a11y": playwright_a11y_suite,
        "security_semgrep": semgrep_suite,
        "security_trivy": trivy_suite,
        "typecheck_pyright": pyright_suite,
    }
    assert set(suites) == set(EXPECTED_SUITES)
    for name, suite in suites.items():
        suite["category"] = SUITE_CATEGORY[name]

    # Only "ok"/"empty" suites count toward totals — "not_executed" and
    # "error" suites are real zeros, never folded into "passing" by omission.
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
    print(
        f"wrote {args.out}: {totals['total']} tests "
        f"({totals['passed']} passed, {totals['failed']} failed, {totals['skipped']} skipped)"
        + (f" — NOT EXECUTED/ERRORED: {', '.join(not_run)}" if not_run else "")
        + (f" — {len(integrity_warnings)} integrity warning(s)" if integrity_warnings else "")
    )


if __name__ == "__main__":
    main()
