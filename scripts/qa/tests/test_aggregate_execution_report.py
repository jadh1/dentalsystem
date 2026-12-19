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
    EXPECTED_SUITES,
    SUITE_CATEGORY,
    build_backend_suite,
    build_simple_suite,
    dedupe_junit_tests,
    main,
    parse_junit,
    parse_playwright,
    parse_pyright,
    parse_sarif,
    parse_vitest,
)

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
    tests = parse_sarif(path)
    assert tests[0] == {"name": "R1 @ a.py:10", "status": "failed", "duration_s": 0.0}
    assert tests[1]["status"] == "skipped"


def test_parse_sarif_result_with_no_location_falls_back(tmp_path):
    sarif = {"runs": [{"results": [{"ruleId": "R3", "level": "error", "locations": []}]}]}
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(sarif))
    tests = parse_sarif(path)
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
    tests = parse_pyright(path)
    assert tests[0]["status"] == "failed"
    assert tests[0]["name"] == "reportGeneralTypeIssues @ x.py:10"
    assert tests[1]["status"] == "skipped"


def test_expected_suites_now_includes_security_and_typecheck_and_a11y():
    assert EXPECTED_SUITES == (
        "backend_pytest",
        "frontend_vitest",
        "frontend_playwright",
        "frontend_playwright_a11y",
        "security_semgrep",
        "security_trivy",
        "typecheck_pyright",
    )


def test_every_suite_category_key_matches_expected_suites():
    assert set(SUITE_CATEGORY) == set(EXPECTED_SUITES)


def test_a11y_is_categorized_as_test_not_a_separate_domain():
    assert SUITE_CATEGORY["frontend_playwright_a11y"] == "test"
    assert SUITE_CATEGORY["security_semgrep"] == "security"
    assert SUITE_CATEGORY["security_trivy"] == "security"
    assert SUITE_CATEGORY["typecheck_pyright"] == "typecheck"


def test_main_wires_new_suites_as_not_executed_when_absent(tmp_path, monkeypatch):
    out = tmp_path / "execution.json"
    monkeypatch.setattr(sys, "argv", ["prog", "--out", str(out)])
    main()
    report = json.loads(out.read_text())
    for name in (
        "frontend_playwright_a11y",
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
    main()
    report = json.loads(out.read_text())
    assert report["suites"]["typecheck_pyright"]["status"] == "ok"
    assert report["suites"]["typecheck_pyright"]["category"] == "typecheck"
    assert report["suites"]["typecheck_pyright"]["failed"] == 1
