"""Property-based invariants for app.core.utils.currency.minor_unit (P06
Task 11, QA infrastructure program).

minor_unit(currency) is the one place every money-rounding/money-input
call site in this codebase is supposed to go through (see root CLAUDE.md's
"Currency decimal-precision convention") instead of hardcoding
.toFixed(2)/step="0.01". This file locks in the invariant Hypothesis is
actually good at: for every currency this app ships, the returned unit is
always a positive, exact power-of-ten fraction (1, 0.1, 0.01, 0.001, ...)
— never zero, negative, or an inexact float-rounding artifact — regardless
of which currency code is passed in.
"""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from app.core.utils.currency import minor_unit

# Every currency this product actually ships (root CLAUDE.md's currency
# conventions + the India GST demo's INR) plus a couple of common ones
# babel/Intl are guaranteed to know, spanning every decimal-precision
# bucket this app cares about: 0 (LBP), 2 (USD/EUR/most), 3 (KWD/BHD/OMR).
KNOWN_CURRENCIES = ("USD", "EUR", "LBP", "KWD", "BHD", "OMR", "JPY", "INR", "AED")


@given(currency=st.sampled_from(KNOWN_CURRENCIES))
def test_minor_unit_is_always_a_positive_power_of_ten_fraction(currency: str) -> None:
    unit = minor_unit(currency)
    assert unit > 0
    n, scaled = 0, unit
    while scaled != scaled.to_integral_value() and n < 10:
        scaled *= 10
        n += 1
    assert scaled == 1, f"minor_unit({currency!r}) = {unit} is not a clean power-of-ten fraction"


@given(currency=st.sampled_from(KNOWN_CURRENCIES))
def test_minor_unit_matches_the_currencys_own_known_decimal_count(currency: str) -> None:
    """Independently-derived expected value (never calling minor_unit or
    its own get_currency_precision internals to compute the expectation) —
    a hardcoded table of what every currency in KNOWN_CURRENCIES is
    actually supposed to resolve to, per ISO 4217 / this app's own
    documented examples (root CLAUDE.md: LBP=0, USD/EUR=2, KWD/BHD/OMR=3)."""
    expected_decimals = {
        "USD": 2,
        "EUR": 2,
        "LBP": 0,
        "KWD": 3,
        "BHD": 3,
        "OMR": 3,
        "JPY": 0,
        "INR": 2,
        "AED": 2,
    }
    unit = minor_unit(currency)
    assert unit == Decimal(1).scaleb(-expected_decimals[currency])


def test_minor_unit_of_an_unrecognized_currency_still_returns_something_positive() -> None:
    """Defensive floor: an unrecognized/malformed code must never raise or
    return a non-positive value that a caller could use as a rounding
    step of zero (which would make every amount round to itself,
    silently defeating the whole point of a minor-unit step)."""
    unit = minor_unit("ZZZ")
    assert unit > 0
