"""CrossHair contract wrappers — kept separate from app.core.utils.currency
so the QA-infrastructure program's "no business-logic repair" constraint
holds literally: the function under test is called, never edited."""

from decimal import Decimal

from app.core.utils.currency import minor_unit

_KNOWN = ("USD", "EUR", "LBP", "KWD", "BHD", "OMR", "JPY")


def minor_unit_contract(currency: str) -> Decimal:
    """
    pre: currency in _KNOWN
    post: __return__ > 0
    """
    return minor_unit(currency)
