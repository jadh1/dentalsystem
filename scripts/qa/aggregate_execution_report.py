#!/usr/bin/env python3
"""Merge pytest/vitest/Playwright reports into one execution.json.

Each input is optional — a suite that didn't run (or whose job failed before
producing a report) is simply omitted from the output rather than causing
this script to fail, since CI downloads artifacts with `continue-on-error`
and a partial run is still worth recording.

Usage:
    python scripts/qa/aggregate_execution_report.py \
        --junit backend/junit-shard-0.xml --junit backend/junit-shard-1.xml \
        --vitest frontend/vitest-report.json \
        --playwright frontend/playwright-report.json \
        --out execution.json
"""

from __future__ import annotations

import argparse
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def parse_junit(path: Path) -> dict[str, Any]:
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
    return {
        "total": len(tests),
        "passed": sum(1 for t in tests if t["status"] == "passed"),
        "failed": sum(1 for t in tests if t["status"] == "failed"),
        "skipped": sum(1 for t in tests if t["status"] == "skipped"),
        "tests": tests,
    }


def parse_vitest(path: Path) -> dict[str, Any]:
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
    return {
        "total": data.get("numTotalTests", len(tests)),
        "passed": data.get("numPassedTests", 0),
        "failed": data.get("numFailedTests", 0),
        "skipped": data.get("numPendingTests", 0),
        "tests": tests,
    }


def parse_playwright(path: Path) -> dict[str, Any]:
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
                # Evidence paths (trace/screenshot/video), only present on
                # a failure — this is what lets a dashboard deep-link into
                # the actual Playwright artifact instead of just a verdict.
                evidence = [
                    a.get("path")
                    for a in last.get("attachments", [])
                    if a.get("path")
                ]
                tests.append(
                    {
                        "name": f"{title} > {spec.get('title', '')}",
                        "status": status,
                        "duration_s": (last.get("duration") or 0) / 1000,
                        "evidence": evidence,
                    }
                )
        for child in suite.get("suites", []):
            walk(child, title)

    for suite in data.get("suites", []):
        walk(suite, "")

    stats = data.get("stats", {})
    return {
        "total": len(tests),
        "passed": stats.get("expected", sum(1 for t in tests if t["status"] == "passed")),
        "failed": stats.get("unexpected", sum(1 for t in tests if t["status"] == "failed")),
        "skipped": stats.get("skipped", sum(1 for t in tests if t["status"] == "skipped")),
        "tests": tests,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", action="append", default=[], help="pytest JUnit XML (repeatable)")
    parser.add_argument("--vitest", help="Vitest JSON reporter output")
    parser.add_argument("--playwright", help="Playwright JSON reporter output")
    parser.add_argument("--out", required=True, help="Path to write execution.json")
    args = parser.parse_args()

    suites: dict[str, Any] = {}

    junit_tests: list[dict[str, Any]] = []
    for junit_path in args.junit:
        p = Path(junit_path)
        if p.exists():
            parsed = parse_junit(p)
            junit_tests.extend(parsed["tests"])
    if junit_tests:
        suites["backend_pytest"] = {
            "total": len(junit_tests),
            "passed": sum(1 for t in junit_tests if t["status"] == "passed"),
            "failed": sum(1 for t in junit_tests if t["status"] == "failed"),
            "skipped": sum(1 for t in junit_tests if t["status"] == "skipped"),
            "tests": junit_tests,
        }

    if args.vitest and Path(args.vitest).exists():
        suites["frontend_vitest"] = parse_vitest(Path(args.vitest))

    if args.playwright and Path(args.playwright).exists():
        suites["frontend_playwright"] = parse_playwright(Path(args.playwright))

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
        "suites": suites,
        "totals": totals,
    }

    Path(args.out).write_text(json.dumps(report, indent=2))
    print(
        f"wrote {args.out}: {totals['total']} tests "
        f"({totals['passed']} passed, {totals['failed']} failed, {totals['skipped']} skipped) "
        f"across {len(suites)} suite(s)"
    )


if __name__ == "__main__":
    main()
