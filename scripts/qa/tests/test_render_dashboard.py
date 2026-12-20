"""Regression tests for scripts/qa/render_dashboard.py.

Run with: python -m pytest scripts/qa/tests/ -v
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from render_dashboard import (  # noqa: E402
    render_defects_section,
    render_infra_failures_section,
    render_security_section,
    render_suite_card,
    render_test_section,
    render_typecheck_section,
)


def test_render_suite_card_escapes_test_names():
    suite = {
        "status": "ok",
        "category": "test",
        "total": 1,
        "passed": 0,
        "failed": 1,
        "skipped": 0,
        "tests": [{"name": "<script>alert(1)</script>", "status": "failed", "duration_s": 0.1}],
    }
    html_out = render_suite_card("evil", suite)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;" in html_out


def test_render_suite_card_escapes_the_suite_name_itself():
    suite = {"status": "not_executed"}
    html_out = render_suite_card('<img src=x onerror=alert(1)>', suite)
    assert "<img src=x" not in html_out
    assert "&lt;img" in html_out


def test_render_suite_card_escapes_error_message():
    suite = {"status": "error", "error": "<b>boom</b>"}
    html_out = render_suite_card("broken", suite)
    assert "<b>boom</b>" not in html_out
    assert "&lt;b&gt;" in html_out


def test_render_suite_card_escapes_evidence_paths():
    suite = {
        "status": "ok",
        "category": "test",
        "total": 1,
        "passed": 1,
        "failed": 0,
        "skipped": 0,
        "tests": [
            {
                "name": "ok test",
                "status": "passed",
                "duration_s": 0.1,
                "evidence": ["<script>evil.png</script>"],
            }
        ],
    }
    html_out = render_suite_card("fine", suite)
    assert "<script>evil.png</script>" not in html_out
    assert "&lt;script&gt;evil.png" in html_out


def test_render_defects_section_escapes_issue_titles():
    defects = [{"number": 1, "title": "<b>pwned</b>", "state": "open", "labels": []}]
    html_out = render_defects_section(defects, None)
    assert "<b>pwned</b>" not in html_out
    assert "&lt;b&gt;" in html_out


def test_render_defects_section_escapes_labels_and_error():
    defects = [{"number": 1, "title": "ok", "state": "open", "labels": [{"name": "<i>x</i>"}]}]
    html_out = render_defects_section(defects, None)
    assert "<i>x</i>" not in html_out
    assert "&lt;i&gt;x&lt;/i&gt;" in html_out

    html_out_err = render_defects_section([], "<script>bad</script>")
    assert "<script>bad</script>" not in html_out_err
    assert "&lt;script&gt;" in html_out_err


def test_render_infra_failures_section_pulls_from_every_category():
    suites = {
        "backend_pytest": {"status": "ok", "category": "test"},
        "security_semgrep": {"status": "error", "category": "security", "error": "boom"},
        "typecheck_pyright": {"status": "not_executed", "category": "typecheck"},
    }
    html_out = render_infra_failures_section(suites)
    assert "security_semgrep" in html_out
    assert "typecheck_pyright" in html_out
    assert "backend_pytest" not in html_out


def test_render_infra_failures_section_empty_when_everything_ran():
    suites = {"backend_pytest": {"status": "ok", "category": "test"}}
    assert render_infra_failures_section(suites) == ""


def test_render_infra_failures_section_escapes_the_error_message():
    suites = {"security_semgrep": {"status": "error", "category": "security", "error": "<b>x</b>"}}
    html_out = render_infra_failures_section(suites)
    assert "<b>x</b>" not in html_out
    assert "&lt;b&gt;" in html_out


def test_category_sections_only_render_their_own_domain():
    suites = {
        "backend_pytest": {"status": "ok", "category": "test", "total": 0, "passed": 0, "failed": 0, "skipped": 0, "tests": []},
        "security_semgrep": {"status": "ok", "category": "security", "total": 0, "passed": 0, "failed": 0, "skipped": 0, "tests": []},
        "typecheck_pyright": {"status": "ok", "category": "typecheck", "total": 0, "passed": 0, "failed": 0, "skipped": 0, "tests": []},
    }
    test_html = render_test_section(suites)
    assert "backend_pytest" in test_html
    assert "security_semgrep" not in test_html
    assert "typecheck_pyright" not in test_html

    security_html = render_security_section(suites)
    assert "security_semgrep" in security_html
    assert "backend_pytest" not in security_html

    typecheck_html = render_typecheck_section(suites)
    assert "typecheck_pyright" in typecheck_html
    assert "backend_pytest" not in typecheck_html


def test_category_section_empty_when_no_suite_matches():
    suites = {"backend_pytest": {"status": "ok", "category": "test"}}
    assert render_security_section(suites) == ""
