"""GitHub #50 (DF-49 · B10): a treatment bundle's implied discount —
``members_subtotal_now - bundle_price`` — must distribute across member
lines without losing a cent, the same conservation property
``allocate_global_discount`` already guarantees for ordinary budget
discounts, but net/ex-tax-based rather than gross/VAT-inclusive (see
``allocate_bundle_discount``'s own docstring for why).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.modules.budget.pricing import allocate_bundle_discount


@dataclass
class _Line:
    line_subtotal: Decimal
    line_discount: Decimal = Decimal("0")


def test_bundle_discount_one_cent_split_across_three_members_sums_exactly() -> None:
    """Three members at 10.00/10.00/10.01 (subtotal 30.01), bundle_price
    30.00 -> implied discount 0.01. Hand-computed: each line's naive share
    (0.01 * line / 30.01) rounds to 0.00, so the full cent lands on the
    last line — the exact "1.00 discount across three can lose a cent"
    risk class, proven conserved here."""
    items = [_Line(Decimal("10.00")), _Line(Decimal("10.00")), _Line(Decimal("10.01"))]
    implied_discount = Decimal("30.01") - Decimal("30.00")
    assert implied_discount == Decimal("0.01")

    shares = allocate_bundle_discount(implied_discount, items)

    assert shares == [Decimal("0.00"), Decimal("0.00"), Decimal("0.01")]
    assert sum(shares, Decimal("0")) == Decimal("0.01")


def test_bundle_discount_zero_when_bundle_price_equals_subtotal() -> None:
    items = [_Line(Decimal("100.00")), _Line(Decimal("50.00"))]
    implied_discount = Decimal("150.00") - Decimal("150.00")
    assert allocate_bundle_discount(implied_discount, items) == [
        Decimal("0.00"),
        Decimal("0.00"),
    ]


def test_bundle_discount_clamped_to_zero_when_members_now_cost_less_than_bundle_price() -> None:
    """If members' live prices have already dropped below what was valid
    at bundle-creation time, the caller's ``max(0, subtotal - price)``
    clamp means the implied discount is 0 — members bill at their
    now-lower full price, not at a bundle_price floor. Documented behavior
    (TreatmentBundle's own docstring), not a silent assumption."""
    items = [_Line(Decimal("40.00"))]
    members_subtotal_now = Decimal("40.00")
    bundle_price = Decimal("50.00")  # was valid when members cost more
    implied_discount = max(Decimal("0"), members_subtotal_now - bundle_price)

    assert implied_discount == Decimal("0")
    assert allocate_bundle_discount(implied_discount, items) == [Decimal("0.00")]


def test_bundle_discount_proportional_to_each_members_own_net_base() -> None:
    """A member with an existing line-level discount contributes a
    smaller base, and gets a proportionally smaller share of the bundle
    discount too."""
    items = [_Line(Decimal("100.00"), Decimal("20.00")), _Line(Decimal("100.00"))]
    # bases: 80.00 and 100.00 -> total 180.00
    implied_discount = Decimal("18.00")

    shares = allocate_bundle_discount(implied_discount, items)

    assert sum(shares, Decimal("0")) == Decimal("18.00")
    assert shares[0] == Decimal("8.00")  # 18 * 80/180
    assert shares[1] == Decimal("10.00")  # 18 * 100/180


def test_bundle_discount_empty_items_returns_empty() -> None:
    assert allocate_bundle_discount(Decimal("10.00"), []) == []


def test_bundle_discount_negative_discount_returns_zeros() -> None:
    items = [_Line(Decimal("50.00"))]
    assert allocate_bundle_discount(Decimal("-5.00"), items) == [Decimal("0.00")]
