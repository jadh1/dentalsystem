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

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aggregate_execution_report import (  # noqa: E402
    EXPECTED_SUITES,
    SUITE_CATEGORY,
    build_backend_suite,
    build_simple_suite,
    dedupe_junit_tests,
    main as aggregate_main,
    parse_junit,
    parse_playwright,
    parse_pyright,
    parse_sarif,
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
    tests, errors = parse_vitest(p)
    assert len(tests) == 2
    assert errors == []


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
    tests, errors = parse_playwright(p)
    assert len(tests) == 1
    assert tests[0]["status"] == "passed"
    assert tests[0]["retries"] == 2
    assert errors == []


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


# -------------------------------------------- security/typecheck/a11y categories


def test_parse_sarif_maps_error_results_to_failed(tmp_path):
    sarif = {
        "runs": [
            {
                "results": [
                    {
                        "ruleId": "R1",
                        "level": "error",
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": "a.py"},
                                    "region": {"startLine": 10},
                                }
                            }
                        ],
                    },
                    {
                        "ruleId": "R2",
                        "level": "note",
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": "b.py"},
                                    "region": {"startLine": 5},
                                }
                            }
                        ],
                    },
                ]
            }
        ]
    }
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(sarif))
    tests, errors = parse_sarif(path)
    assert tests[0] == {"name": "R1 @ a.py:10", "status": "failed", "duration_s": 0.0}
    assert tests[1]["status"] == "skipped"
    assert errors == []


def test_parse_sarif_result_with_no_location_falls_back(tmp_path):
    sarif = {"runs": [{"results": [{"ruleId": "R3", "level": "error", "locations": []}]}]}
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(sarif))
    tests, _ = parse_sarif(path)
    assert tests[0]["name"] == "R3 @ ?:0"


def test_parse_pyright_maps_error_severity_to_failed(tmp_path):
    report = {
        "generalDiagnostics": [
            {
                "rule": "reportGeneralTypeIssues",
                "severity": "error",
                "file": "x.py",
                "range": {"start": {"line": 9}},
            },
            {
                "rule": "reportUnusedVariable",
                "severity": "warning",
                "file": "y.py",
                "range": {"start": {"line": 3}},
            },
        ],
        "summary": {"errorCount": 1},
    }
    path = tmp_path / "pyright.json"
    path.write_text(json.dumps(report))
    tests, errors = parse_pyright(path)
    assert tests[0]["status"] == "failed"
    assert tests[0]["name"] == "reportGeneralTypeIssues @ x.py:10"
    assert tests[1]["status"] == "skipped"
    assert errors == []


def test_expected_suites_now_includes_security_and_typecheck_and_a11y():
    assert EXPECTED_SUITES == (
        "backend_pytest",
        "frontend_vitest",
        "frontend_playwright",
        "frontend_accessibility",
        "security_semgrep",
        "security_trivy",
        "typecheck_pyright",
    )


def test_every_suite_category_key_matches_expected_suites():
    assert set(SUITE_CATEGORY) == set(EXPECTED_SUITES)


def test_a11y_is_categorized_as_test_not_a_separate_domain():
    assert SUITE_CATEGORY["frontend_accessibility"] == "test"
    assert SUITE_CATEGORY["security_semgrep"] == "security"
    assert SUITE_CATEGORY["security_trivy"] == "security"
    assert SUITE_CATEGORY["typecheck_pyright"] == "typecheck"


def test_main_wires_new_suites_as_not_executed_when_absent(tmp_path, monkeypatch):
    out = tmp_path / "execution.json"
    monkeypatch.setattr(sys, "argv", ["prog", "--out", str(out)])
    aggregate_main()
    report = json.loads(out.read_text())
    for name in (
        "frontend_accessibility",
        "security_semgrep",
        "security_trivy",
        "typecheck_pyright",
    ):
        assert report["suites"][name]["status"] == "not_executed"
        assert report["suites"][name]["category"] == SUITE_CATEGORY[name]


def test_main_ingests_a_pyright_report_into_the_typecheck_category(tmp_path, monkeypatch):
    pyright_path = tmp_path / "pyright.json"
    pyright_path.write_text(
        json.dumps(
            {
                "generalDiagnostics": [
                    {
                        "rule": "reportGeneralTypeIssues",
                        "severity": "error",
                        "file": "x.py",
                        "range": {"start": {"line": 9}},
                    }
                ],
                "summary": {"errorCount": 1},
            }
        )
    )
    out = tmp_path / "execution.json"
    monkeypatch.setattr(sys, "argv", ["prog", "--pyright", str(pyright_path), "--out", str(out)])
    aggregate_main()
    report = json.loads(out.read_text())
    assert report["suites"]["typecheck_pyright"]["status"] == "ok"
    assert report["suites"]["typecheck_pyright"]["category"] == "typecheck"
    assert report["suites"]["typecheck_pyright"]["failed"] == 1

# ------------------------------- runner-level failures outside individual
# ------------------------------- test results (GitHub #134, DF-130)
#
# Before this fix, a runner-level problem that wasn't attached to any
# individual test record — a Vitest file that crashed before producing any
# assertion, a Playwright worker that was interrupted mid-test, a global
# setup error in Playwright's own top-level `errors[]`, or a valid-JSON
# report simply missing the collection this script reads — was invisible:
# it either silently dropped out of the counts (contributing nothing, no
# warning) or got miscategorized as a harmless "skipped"/"empty" result.
# These four tests are exactly the ticket's acceptance-criteria scenarios.


def test_vitest_global_level_oddity_does_not_hide_a_real_passing_test(tmp_path):
    # "a passed test plus a global error" — Playwright's shape, covered by
    # the mirror test below for parse_playwright; this one is the Vitest
    # side of the same principle: a passing assertion in one file must
    # survive even though this suite overall also recorded a problem.
    p = tmp_path / "v.json"
    p.write_text(
        json.dumps(
            {
                "success": True,
                "testResults": [
                    {
                        "name": "ok.test.ts",
                        "status": "passed",
                        "assertionResults": [
                            {"title": "renders", "status": "passed", "duration": 5},
                        ],
                    }
                ],
            }
        )
    )
    tests, errors = parse_vitest(p)
    assert len(tests) == 1
    assert tests[0]["status"] == "passed"
    assert errors == []


def test_failed_vitest_file_without_assertions_is_reported_as_an_error_not_silently_dropped(tmp_path):
    # The actual #134 finding: a file that crashed before any `it(...)`
    # ran still appears in `testResults` with status "failed" and an
    # empty/missing `assertionResults` — iterating zero assertions used to
    # contribute literally nothing, anywhere.
    p = tmp_path / "v.json"
    p.write_text(
        json.dumps(
            {
                "success": False,
                "testResults": [
                    {
                        "name": "crashed.test.ts",
                        "status": "failed",
                        "message": "SyntaxError: Unexpected token",
                        "assertionResults": [],
                    },
                    {
                        "name": "fine.test.ts",
                        "status": "passed",
                        "assertionResults": [{"title": "still works", "status": "passed", "duration": 2}],
                    },
                ],
            }
        )
    )
    tests, errors = parse_vitest(p)
    assert len(tests) == 1, "the crashed file contributes zero test records, not a fabricated one"
    assert tests[0]["name"] == "fine.test.ts::still works"
    assert len(errors) == 1
    assert "crashed.test.ts" in errors[0]
    assert "SyntaxError" in errors[0]

    suite, _ = build_simple_suite(str(p), parse_vitest)
    assert suite["status"] == "incomplete", "a runner-level failure must never look like a clean 'ok'/'empty' suite"
    assert suite["total"] == 1
    assert suite["passed"] == 1
    assert suite["errors"] == errors


def test_playwright_interrupted_result_counts_as_failed_not_skipped(tmp_path):
    p = tmp_path / "pw.json"
    p.write_text(
        json.dumps(
            {
                "suites": [
                    {
                        "title": "smoke.spec.ts",
                        "specs": [
                            {
                                "title": "worker crashed mid-test",
                                "tests": [
                                    {"results": [{"status": "interrupted", "duration": 50, "attachments": []}]}
                                ],
                            }
                        ],
                        "suites": [],
                    }
                ],
            }
        )
    )
    tests, errors = parse_playwright(p)
    assert len(tests) == 1
    assert tests[0]["status"] == "failed", "interrupted must never default to the same bucket as a voluntary skip"
    assert errors == []


def test_playwright_passing_test_plus_a_global_error_both_surface(tmp_path):
    # "a passed test plus a global error" — Playwright's own top-level
    # `errors[]` (e.g. a global setup/teardown failure) is not attached to
    # any individual test, so it used to be read nowhere at all.
    p = tmp_path / "pw.json"
    p.write_text(
        json.dumps(
            {
                "errors": [{"message": "global setup: could not reach the dev server"}],
                "suites": [
                    {
                        "title": "smoke.spec.ts",
                        "specs": [
                            {
                                "title": "logs in",
                                "tests": [{"results": [{"status": "passed", "duration": 30, "attachments": []}]}],
                            }
                        ],
                        "suites": [],
                    }
                ],
            }
        )
    )
    tests, errors = parse_playwright(p)
    assert len(tests) == 1
    assert tests[0]["status"] == "passed", "the global error must not suppress the real passing test"
    assert len(errors) == 1
    assert "global setup" in errors[0]

    suite, _ = build_simple_suite(str(p), parse_playwright)
    assert suite["status"] == "incomplete"
    assert suite["total"] == 1
    assert suite["passed"] == 1
    assert suite["errors"] == errors

    html = render_dashboard_html_from_suite("frontend_playwright", suite)
    assert "incomplete" in html
    assert "global setup: could not reach the dev server" in html
    assert "logs in" in html, "the one real passing test must still be rendered, not hidden by the error banner"


@pytest.mark.parametrize(
    ("parse_fn_name", "required_key"),
    [("vitest", "testResults"), ("playwright", "suites")],
)
def test_valid_json_missing_required_collection_is_error_not_empty(tmp_path, parse_fn_name, required_key):
    # A bare `{}` (or any object missing the collection this script reads)
    # is a wrong-shaped report, not a legitimately empty run — `.get(key,
    # [])` used to make the two indistinguishable.
    parse_fn = {"vitest": parse_vitest, "playwright": parse_playwright}[parse_fn_name]
    p = tmp_path / "bad_shape.json"
    p.write_text(json.dumps({"unrelated": "field"}))
    suite, _ = build_simple_suite(str(p), parse_fn)
    assert suite["status"] == "error"
    assert required_key in suite["error"]


def render_dashboard_html_from_suite(name: str, suite: dict) -> str:
    # Real execution.json always has `category` on every suite (aggregate_
    # execution_report.main() applies SUITE_CATEGORY unconditionally) — set
    # it here too so render_test_section doesn't filter this synthetic
    # suite out as uncategorized.
    suite = {**suite, "category": suite.get("category", "test")}
    execution = {
        "run_id": "local",
        "commit": "local",
        "branch": "local",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "environment": "local",
        "suites": {name: suite},
        "totals": {
            "total": suite["total"],
            "passed": suite["passed"],
            "failed": suite["failed"],
            "skipped": suite["skipped"],
        },
        "integrity_warnings": [],
    }
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        execution_path = Path(tmp) / "execution.json"
        execution_path.write_text(json.dumps(execution))
        return render_dashboard_html(execution_path)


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
