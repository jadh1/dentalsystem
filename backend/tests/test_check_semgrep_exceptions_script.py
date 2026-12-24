"""Regression for check_semgrep_exceptions.py (QA/CI governance mandate, 2026-12-24).

Same two things test_pip_audit_exceptions_script.py already pins for its own
sibling script: the ADR review-date parsing is independent of the (real,
expected-to-change-over-time) ACCEPTED_EXCEPTIONS contents, and the script
genuinely distinguishes an approved finding from an unapproved one rather
than, say, always exiting 0.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from scripts.check_semgrep_exceptions import ACCEPTED_EXCEPTIONS, _review_date_from_adr, main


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


def _write_sarif(tmp_path, results: list[dict]):
    sarif = tmp_path / "semgrep.sarif"
    sarif.write_text(json.dumps({"runs": [{"results": results}]}), encoding="utf-8")
    return sarif


def _sarif_result(rule_id: str, path: str, line: int) -> dict:
    return {
        "ruleId": rule_id,
        "locations": [
            {"physicalLocation": {"artifactLocation": {"uri": path}, "region": {"startLine": line}}}
        ],
    }


def test_an_unapproved_finding_fails_the_build(tmp_path) -> None:
    """A finding not in ACCEPTED_EXCEPTIONS must fail, not pass silently."""
    sarif = _write_sarif(
        tmp_path,
        [_sarif_result("python.lang.security.audit.some-new-rule", "backend/app/new.py", 1)],
    )
    assert main(["--sarif", str(sarif)]) == 1


def test_every_current_accepted_exception_alone_passes(tmp_path) -> None:
    """Replaying exactly the known baseline (nothing more, nothing less) must pass.

    Proves the script isn't failing for an unrelated reason (e.g. a parsing
    bug) — it genuinely recognizes every one of the 12 current entries.
    """
    results = [_sarif_result(rule_id, path, line) for (rule_id, path, line) in ACCEPTED_EXCEPTIONS]
    sarif = _write_sarif(tmp_path, results)
    assert main(["--sarif", str(sarif)]) == 0


def test_a_known_finding_at_a_shifted_line_is_not_approved(tmp_path) -> None:
    """The exact-line keying is load-bearing: a one-line shift must re-trigger review."""
    rule_id, path, line = next(iter(ACCEPTED_EXCEPTIONS))
    sarif = _write_sarif(tmp_path, [_sarif_result(rule_id, path, line + 1)])
    assert main(["--sarif", str(sarif)]) == 1


def test_no_findings_at_all_passes(tmp_path) -> None:
    sarif = _write_sarif(tmp_path, [])
    assert main(["--sarif", str(sarif)]) == 0


def test_missing_sarif_file_fails_closed(tmp_path) -> None:
    assert main(["--sarif", str(tmp_path / "does-not-exist.sarif")]) == 1


def test_sarif_with_no_runs_fails_closed(tmp_path) -> None:
    """A scanner crash that writes an empty/malformed report must not look like a clean scan."""
    sarif = tmp_path / "broken.sarif"
    sarif.write_text(json.dumps({"runs": []}), encoding="utf-8")
    assert main(["--sarif", str(sarif)]) == 1
