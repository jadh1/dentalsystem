"""Regression tests for scripts/qa/aggregate_execution_report.py.

Run with: python -m pytest scripts/qa/tests/ -v
No app/backend dependencies — this script and its tests are pure stdlib,
deliberately runnable without the full DentisFlow dev stack.

This file exists directly because of a real incident: a published QA
dashboard reported 46 passing tests built from only 27 unique test
identifiers, traced to two `--junit` shard arguments that pointed at
identical report content. test_cross_shard_duplicate_is_counted_once below
is the regression test for exactly that incident.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aggregate_execution_report import (  # noqa: E402
    build_backend_suite,
    build_simple_suite,
    dedupe_junit_tests,
    main as aggregate_main,
    parse_junit,
    parse_playwright,
    parse_vitest,
)
from render_dashboard import main as render_main  # noqa: E402

JUNIT_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="{count}">
{cases}
</testsuite></testsuites>
"""


def junit_case(classname: str, name: str, status: str = "passed", time: float = 0.01) -> str:
    body = ""
    if status == "failed":
        body = '<failure message="boom">traceback</failure>'
    elif status == "skipped":
        body = "<skipped/>"
    return f'<testcase classname="{classname}" name="{name}" time="{time}">{body}</testcase>'


def write_junit(path: Path, cases: list[str]) -> Path:
    path.write_text(JUNIT_TEMPLATE.format(count=len(cases), cases="\n".join(cases)))
    return path


# ---------------------------------------------------------------- parsing


def test_parse_junit_basic_statuses(tmp_path):
    p = write_junit(
        tmp_path / "j.xml",
        [
            junit_case("t", "test_a", "passed"),
            junit_case("t", "test_b", "failed"),
            junit_case("t", "test_c", "skipped"),
        ],
    )
    tests = parse_junit(p)
    statuses = {t["name"]: t["status"] for t in tests}
    assert statuses == {
        "t::test_a": "passed",
        "t::test_b": "failed",
        "t::test_c": "skipped",
    }


def test_parameterized_cases_are_distinct_not_merged(tmp_path):
    # pytest's own XML `name` already includes the [param] suffix — two
    # parametrize cases of the same function must never collide.
    p = write_junit(
        tmp_path / "j.xml",
        [
            junit_case("t", "test_currency[usd]", "passed"),
            junit_case("t", "test_currency[lbp]", "failed"),
        ],
    )
    tests = parse_junit(p)
    assert len(tests) == 2
    names = {t["name"] for t in tests}
    assert names == {"t::test_currency[usd]", "t::test_currency[lbp]"}
    by_name = {t["name"]: t["status"] for t in tests}
    assert by_name["t::test_currency[usd]"] == "passed"
    assert by_name["t::test_currency[lbp]"] == "failed"


def test_parse_vitest_basic(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(
        json.dumps(
            {
                "numTotalTests": 2,
                "numPassedTests": 1,
                "numFailedTests": 1,
                "numPendingTests": 0,
                "testResults": [
                    {
                        "name": "foo.test.ts",
                        "assertionResults": [
                            {"title": "does a thing", "status": "passed", "duration": 5},
                            {"title": "does another thing", "status": "failed", "duration": 10},
                        ],
                    }
                ],
            }
        )
    )
    tests = parse_vitest(p)
    assert len(tests) == 2


def test_parse_playwright_retries_recorded_not_duplicated(tmp_path):
    # Two failed attempts then a pass: must be ONE test entry, status
    # "passed", retries == 2 — not three separate test records.
    p = tmp_path / "pw.json"
    p.write_text(
        json.dumps(
            {
                "stats": {"expected": 1, "unexpected": 0, "skipped": 0},
                "suites": [
                    {
                        "title": "rbac.spec.ts",
                        "specs": [
                            {
                                "title": "dentist sees nav",
                                "tests": [
                                    {
                                        "results": [
                                            {"status": "failed", "duration": 100, "attachments": []},
                                            {"status": "failed", "duration": 120, "attachments": []},
                                            {"status": "passed", "duration": 90, "attachments": []},
                                        ]
                                    }
                                ],
                            }
                        ],
                        "suites": [],
                    }
                ],
            }
        )
    )
    tests = parse_playwright(p)
    assert len(tests) == 1
    assert tests[0]["status"] == "passed"
    assert tests[0]["retries"] == 2


# ------------------------------------------------------- dedup / shards


def test_cross_shard_duplicate_is_counted_once(tmp_path):
    """The actual incident: two shard files with identical test content."""
    shard0 = write_junit(tmp_path / "shard-0.xml", [junit_case("tests.test_currency", "test_a", "passed")])
    shard1 = write_junit(tmp_path / "shard-1.xml", [junit_case("tests.test_currency", "test_a", "passed")])

    suite, warnings = build_backend_suite([str(shard0), str(shard1)])

    assert suite["total"] == 1, "a test duplicated across shards must be counted once, not twice"
    assert suite["passed"] == 1
    assert len(warnings) == 1
    assert "appeared in 2 shard files" in warnings[0]


def test_disjoint_shards_do_not_trigger_a_warning(tmp_path):
    shard0 = write_junit(tmp_path / "shard-0.xml", [junit_case("t", "test_a", "passed")])
    shard1 = write_junit(tmp_path / "shard-1.xml", [junit_case("t", "test_b", "passed")])

    suite, warnings = build_backend_suite([str(shard0), str(shard1)])

    assert suite["total"] == 2
    assert warnings == []


def test_disagreeing_duplicate_prefers_failed_over_passed():
    files_and_tests = [
        (Path("shard-0.xml"), [{"name": "t::test_a", "status": "passed", "duration_s": 0.1}]),
        (Path("shard-1.xml"), [{"name": "t::test_a", "status": "failed", "duration_s": 0.1}]),
    ]
    tests, warnings = dedupe_junit_tests(files_and_tests)
    assert len(tests) == 1
    assert tests[0]["status"] == "failed", "a real failure must never be hidden by a passing duplicate"
    assert len(warnings) == 1


# --------------------------------------------------- missing / malformed


def test_missing_junit_path_is_not_executed_not_silently_zero():
    suite, warnings = build_backend_suite(["/no/such/file.xml"])
    assert suite["status"] == "error"  # path given but unreadable — distinct from never-given
    assert suite["total"] == 0


def test_no_junit_args_is_not_executed():
    suite, warnings = build_backend_suite([])
    assert suite["status"] == "not_executed"
    assert suite["total"] == 0
    assert suite["passed"] == 0, "a suite that never ran must never contribute to a passing count"


def test_malformed_junit_xml_is_error_not_crash(tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<not valid xml")
    suite, warnings = build_backend_suite([str(bad)])
    assert suite["status"] == "error"
    assert "bad.xml" in suite["error"]


def test_malformed_vitest_json_is_error_not_crash(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json")
    suite, _ = build_simple_suite(str(bad), parse_vitest)
    assert suite["status"] == "error"
    assert "invalid JSON" in suite["error"]


def test_missing_vitest_path_is_not_executed(tmp_path):
    suite, _ = build_simple_suite(str(tmp_path / "missing.json"), parse_vitest)
    assert suite["status"] == "not_executed"


def test_no_vitest_arg_is_not_executed():
    suite, _ = build_simple_suite(None, parse_vitest)
    assert suite["status"] == "not_executed"


# --------------------------------------------------------------- empty


def test_junit_file_with_zero_cases_is_empty_not_not_executed(tmp_path):
    p = write_junit(tmp_path / "empty.xml", [])
    suite, warnings = build_backend_suite([str(p)])
    assert suite["status"] == "empty", "ran and produced nothing is not the same as never running"
    assert suite["total"] == 0
    assert warnings == []


# ------------------------------------------- accessibility suite (GitHub #130)
#
# The axe-core a11y run is a separate Playwright invocation (its own JSON
# report file) from the main e2e run, and CI runs it with
# `continue-on-error: true` — advisory, never gating. Before this fix, only
# `--playwright` (the main e2e report) was ever passed into the aggregator,
# so a failing or entirely missing accessibility run was invisible in
# execution.json and the rendered dashboard. These tests cover the four
# cases from the ticket's acceptance criteria: passing e2e alongside a
# failing a11y run, a missing a11y report, both present and passing, and
# that neither suite's test count ever leaks into the other's.


def write_playwright(path: Path, spec_title: str, status: str) -> Path:
    path.write_text(
        json.dumps(
            {
                "suites": [
                    {
                        "title": "suite.spec.ts",
                        "specs": [
                            {
                                "title": spec_title,
                                "tests": [{"results": [{"status": status, "duration": 10, "attachments": []}]}],
                            }
                        ],
                        "suites": [],
                    }
                ]
            }
        )
    )
    return path


def test_accessibility_report_parsed_as_its_own_suite_independent_of_playwright(tmp_path):
    a11y = write_playwright(tmp_path / "a11y.json", "no color-contrast violations", "failed")
    suite, _ = build_simple_suite(str(a11y), parse_playwright)
    assert suite["status"] == "ok"
    assert suite["total"] == 1
    assert suite["failed"] == 1


def test_missing_accessibility_report_is_not_executed_never_merged_into_playwright(tmp_path):
    e2e = write_playwright(tmp_path / "e2e.json", "admin sees nav", "passed")
    out = tmp_path / "execution.json"
    aggregate_main_with_args(
        [
            "--vitest",
            str(write_vitest_empty(tmp_path)),
            "--playwright",
            str(e2e),
            "--out",
            str(out),
        ]
    )
    report = json.loads(out.read_text())
    assert report["suites"]["frontend_accessibility"]["status"] == "not_executed"
    assert report["suites"]["frontend_accessibility"]["total"] == 0
    # The real e2e suite's own passing test must still be counted —
    # a missing accessibility report must never suppress or merge into it.
    assert report["suites"]["frontend_playwright"]["total"] == 1
    assert report["suites"]["frontend_playwright"]["passed"] == 1


def test_passing_e2e_and_failing_accessibility_are_both_visible_not_merged(tmp_path):
    e2e = write_playwright(tmp_path / "e2e.json", "admin sees nav", "passed")
    a11y = write_playwright(tmp_path / "a11y.json", "login page has no violations", "failed")
    out = tmp_path / "execution.json"
    aggregate_main_with_args(
        [
            "--vitest",
            str(write_vitest_empty(tmp_path)),
            "--playwright",
            str(e2e),
            "--accessibility",
            str(a11y),
            "--out",
            str(out),
        ]
    )
    report = json.loads(out.read_text())
    # A passing e2e run must never hide a failing accessibility run — each
    # suite carries its own independent status.
    assert report["suites"]["frontend_playwright"]["status"] == "ok"
    assert report["suites"]["frontend_playwright"]["failed"] == 0
    assert report["suites"]["frontend_accessibility"]["status"] == "ok"
    assert report["suites"]["frontend_accessibility"]["failed"] == 1
    # Totals count each suite's own test once — no double counting across
    # the two Playwright-shaped suites.
    assert report["totals"]["total"] == 2
    assert report["totals"]["passed"] == 1
    assert report["totals"]["failed"] == 1

    html = render_dashboard_html(out)
    assert "frontend_playwright" in html
    assert "frontend_accessibility" in html
    assert html.count("admin sees nav") == 1
    assert html.count("login page has no violations") == 1


def test_both_playwright_suites_present_and_passing_counted_independently(tmp_path):
    e2e = write_playwright(tmp_path / "e2e.json", "admin sees nav", "passed")
    a11y = write_playwright(tmp_path / "a11y.json", "login page has no violations", "passed")
    out = tmp_path / "execution.json"
    aggregate_main_with_args(
        [
            "--vitest",
            str(write_vitest_empty(tmp_path)),
            "--playwright",
            str(e2e),
            "--accessibility",
            str(a11y),
            "--out",
            str(out),
        ]
    )
    report = json.loads(out.read_text())
    assert report["suites"]["frontend_playwright"]["total"] == 1
    assert report["suites"]["frontend_accessibility"]["total"] == 1
    assert report["totals"]["total"] == 2
    assert report["totals"]["passed"] == 2
    assert report["totals"]["failed"] == 0


def write_vitest_empty(tmp_path: Path) -> Path:
    p = tmp_path / "vitest.json"
    p.write_text(json.dumps({"testResults": []}))
    return p


def aggregate_main_with_args(argv: list[str]) -> None:
    import sys as _sys

    old_argv = _sys.argv
    _sys.argv = ["aggregate_execution_report.py", *argv]
    try:
        aggregate_main()
    finally:
        _sys.argv = old_argv


def render_dashboard_html(execution_path: Path) -> str:
    import sys as _sys

    out = execution_path.parent / "qa-dashboard.html"
    old_argv = _sys.argv
    _sys.argv = [
        "render_dashboard.py",
        "--execution",
        str(execution_path),
        "--out",
        str(out),
    ]
    try:
        render_main()
    finally:
        _sys.argv = old_argv
    return out.read_text()
