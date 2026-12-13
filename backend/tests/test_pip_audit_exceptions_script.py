"""Regression for check_pip_audit_exceptions.py's exception-expiry date.

The expiry date is read from each ADR card's own "Review date: YYYY-MM-DD"
line at run time, not duplicated as a literal in this script — that was a
real fix (2026-12-13): the two ADR cards (0053, 0054) and their mirroring
scripts both started with the date hardcoded in two places, which drifts
silently if either one is edited without the other. These tests pin that
parsing behavior against synthetic cards rather than ``ACCEPTED_EXCEPTIONS``'
real, current contents — exceptions are expected to be added and retired as
vulnerabilities appear and get fixed (ADR 0053's own two entries were retired
this same day, migrating off `python-jose` to `PyJWT`), so a test of the
parsing *mechanism* shouldn't be coupled to whichever specific package
happens to have an open exception right now.
"""

from __future__ import annotations

import datetime as dt

import pytest

from scripts.check_pip_audit_exceptions import _review_date_from_adr


def test_review_date_parses_a_real_card_format(tmp_path) -> None:
    card = tmp_path / "card-with-review-date.md"
    card.write_text(
        "# An exception card\n\nSome prose.\n\nReview date: 2027-03-13\n",
        encoding="utf-8",
    )
    assert _review_date_from_adr(str(card)) == dt.date(2027, 3, 13)


def test_missing_review_date_line_raises(tmp_path) -> None:
    card = tmp_path / "no-review-date.md"
    card.write_text("# A card with no review date line at all\n", encoding="utf-8")
    # _review_date_from_adr does REPO_ROOT / card: pathlib discards the left
    # side when the right side is already absolute, so passing the absolute
    # tmp_path here still resolves to the right file.
    with pytest.raises(ValueError, match="no 'Review date"):
        _review_date_from_adr(str(card))
