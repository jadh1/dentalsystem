"""Regression for check_pip_audit_exceptions.py's exception-expiry date.

The expiry date is read from each ADR card's own "Review date: YYYY-MM-DD"
line at run time, not duplicated as a literal in this script — that was a
real fix (2026-12-13): the two ADR cards (0053, 0054) and their mirroring
scripts both started with the date hardcoded in two places, which drifts
silently if either one is edited without the other. These tests pin that
parsing behavior so it can't quietly regress back to a hardcoded literal.
"""

from __future__ import annotations

import datetime as dt

import pytest

from scripts.check_pip_audit_exceptions import ACCEPTED_EXCEPTIONS, _review_date_from_adr


def test_review_date_parses_the_real_sa2_card() -> None:
    card = ACCEPTED_EXCEPTIONS["ecdsa"]["card"]
    assert _review_date_from_adr(card) == dt.date(2027, 3, 13)


def test_missing_review_date_line_raises(tmp_path) -> None:
    card = tmp_path / "no-review-date.md"
    card.write_text("# A card with no review date line at all\n", encoding="utf-8")
    # _review_date_from_adr does REPO_ROOT / card: pathlib discards the left
    # side when the right side is already absolute, so passing the absolute
    # tmp_path here still resolves to the right file.
    with pytest.raises(ValueError, match="no 'Review date"):
        _review_date_from_adr(str(card))


def test_both_sa2_identifiers_point_at_the_same_card() -> None:
    """ecdsa and python-jose share one exception card (0053) — both must
    read the same date, not two independently-drifting ones."""
    assert ACCEPTED_EXCEPTIONS["ecdsa"]["card"] == ACCEPTED_EXCEPTIONS["python-jose"]["card"]
