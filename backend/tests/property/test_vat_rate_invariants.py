"""Property-based invariants for VatTypeCreate.rate (P06 Task 11, QA
infrastructure program).

Locks in the FIN-14 follow-up fix (GitHub #9, DF-08 — see root CLAUDE.md's
"Database conventions" section): ``VatType.rate`` is ``Numeric(6, 3)`` and
``VatTypeCreate.rate`` is ``Field(ge=0, le=100, max_digits=6,
decimal_places=3)``. The whole point of widening ``max_digits`` from 5 to
6 was so the documented 0-100 range is actually representable at the
schema layer, not just at the DB layer — this test exists to make sure a
future, well-intentioned "tidy up the digit budget" edit can't quietly
re-narrow it and silently re-break the exact boundary (100) the original
fix was about.

Per the plan's own instruction for this task: if any test here fails,
STOP and report the finding — this task is about locking in already-
correct behavior, not repairing the schema.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.modules.catalog.schemas import VatTypeCreate

# 3 decimal places, matching VatTypeCreate.rate's own decimal_places=3 —
# this strategy can never itself produce a value the schema should
# reject, so every draw is expected to validate successfully.
_valid_rates = st.decimals(
    min_value=Decimal("0"),
    max_value=Decimal("100"),
    places=3,
    allow_nan=False,
    allow_infinity=False,
)


@given(rate=_valid_rates)
def test_vat_rate_accepts_full_0_to_100_range_at_3_decimal_places(rate: Decimal) -> None:
    vat_type = VatTypeCreate(rate=rate)
    assert vat_type.rate == rate


def test_vat_rate_accepts_exactly_zero() -> None:
    assert VatTypeCreate(rate=Decimal("0")).rate == Decimal("0")


def test_vat_rate_accepts_exactly_one_hundred() -> None:
    """The exact boundary FIN-14's follow-up fix was about: max_digits=5
    could only hold up to 99.999, silently rejecting a genuinely valid
    100 despite the schema's own le=100 bound. max_digits=6 fixes this —
    this assertion is the one that would have failed on the pre-fix
    schema."""
    assert VatTypeCreate(rate=Decimal("100")).rate == Decimal("100")


@given(
    rate=st.decimals(
        min_value=Decimal("100.001"),
        max_value=Decimal("999"),
        places=3,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_vat_rate_rejects_anything_above_one_hundred(rate: Decimal) -> None:
    with pytest.raises(ValidationError):
        VatTypeCreate(rate=rate)


@given(
    rate=st.decimals(
        min_value=Decimal("-999"),
        max_value=Decimal("-0.001"),
        places=3,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_vat_rate_rejects_negative_values(rate: Decimal) -> None:
    with pytest.raises(ValidationError):
        VatTypeCreate(rate=rate)
