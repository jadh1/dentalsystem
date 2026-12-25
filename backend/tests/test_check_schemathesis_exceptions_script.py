"""Regression for check_schemathesis_exceptions.py (QA/CI governance mandate, 2026-12-24).

Same shape as test_check_semgrep_exceptions_script.py / the pip-audit
sibling: the ADR review-date parsing is independent of the (real,
expected-to-change-over-time) ACCEPTED_EXCEPTIONS contents, and the
script genuinely distinguishes an approved finding from an unapproved
one rather than, say, always exiting 0.
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET

import pytest

from scripts.check_schemathesis_exceptions import ACCEPTED_EXCEPTIONS, _review_date_from_adr, main


def test_review_date_parses_a_real_card_format(tmp_path) -> None:
    card = tmp_path / "card-with-review-date.md"
    card.write_text(
        "# An exception card\n\nSome prose.\n\nReview date: 2027-03-24\n",
        encoding="utf-8",
    )
    assert _review_date_from_adr(str(card)) == dt.date(2027, 3, 24)


def test_missing_review_date_line_raises(tmp_path) -> None:
    card = tmp_path / "no-review-date.md"
    card.write_text("# A card with no review date line at all\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no 'Review date"):
        _review_date_from_adr(str(card))


def _write_junit(tmp_path, cases: list[tuple[str, bool]]):
    """``cases`` is a list of (operation_name, failed)."""
    root = ET.Element(
        "testsuites",
        {"tests": str(len(cases)), "failures": str(sum(1 for _, f in cases if f)), "errors": "0"},
    )
    suite = ET.SubElement(root, "testsuite", {"name": "schemathesis"})
    for name, failed in cases:
        case = ET.SubElement(suite, "testcase", {"name": name, "time": "0.1"})
        if failed:
            ET.SubElement(case, "failure", {"type": "failure", "message": "boom"})
    path = tmp_path / "schemathesis-report.xml"
    ET.ElementTree(root).write(path)
    return path


def test_an_unapproved_finding_fails_the_build(tmp_path) -> None:
    junit = _write_junit(tmp_path, [("POST /api/v1/new-endpoint", True)])
    assert main(["--junit-xml", str(junit)]) == 1


def test_a_passing_report_passes(tmp_path) -> None:
    junit = _write_junit(tmp_path, [("GET /api/v1/patients", False)])
    assert main(["--junit-xml", str(junit)]) == 0


def test_every_current_accepted_exception_alone_passes(tmp_path) -> None:
    """Replaying exactly the known baseline (nothing more, nothing less) must pass.

    Proves the script isn't failing for an unrelated reason — it
    genuinely recognizes every current entry. The baseline is empty as of
    2026-12-24, so this degrades to a single always-passing operation —
    still exercises the real pass path end to end; it'll exercise the
    exception-matching path for real the moment an entry is ever added.
    """
    cases = [(operation, True) for operation in ACCEPTED_EXCEPTIONS] or [
        ("GET /api/v1/patients", False)
    ]
    junit = _write_junit(tmp_path, cases)
    assert main(["--junit-xml", str(junit)]) == 0


def test_missing_junit_file_fails_closed(tmp_path) -> None:
    assert main(["--junit-xml", str(tmp_path / "does-not-exist.xml")]) == 1


def test_junit_with_no_testcases_fails_closed(tmp_path) -> None:
    """A Schemathesis crash that writes an empty/malformed report must not look like a clean run."""
    path = tmp_path / "broken.xml"
    ET.ElementTree(ET.Element("testsuites")).write(path)
    assert main(["--junit-xml", str(path)]) == 1
