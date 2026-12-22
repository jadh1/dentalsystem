"""Pure discount arithmetic shared by every consumer of a budget's prices.

The budget-level ("global") discount is applied by
``BudgetService._recalculate_totals`` to the **VAT-inclusive** sum of
line totals. Anything that needs the discount *per line* (invoice lines,
plan sessions, the from-budget wizard) must prorate it the same way —
this module is the only place that formula lives.
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol

CENT = Decimal("0.01")


class _LineTotals(Protocol):
    line_subtotal: Decimal
    line_discount: Decimal
    line_total: Decimal
    vat_rate: float


def _effective_vat_rate(item: _LineTotals, taxation_enabled: bool) -> Decimal:
    """The rate this calculation actually uses (financial architecture
    program F2, §10). When ``taxation_enabled`` is ``False``, every
    calculation in this module uses 0 regardless of what the item's own
    ``vat_rate`` says — the stored value itself is never read-written
    here, only the output of the *current* calculation is overridden,
    so re-enabling taxation later reproduces the original totals exactly."""
    return Decimal(str(item.vat_rate)) if taxation_enabled else Decimal("0")


def allocate_global_discount(
    discount_type: str | None,
    discount_value: Decimal | None,
    items: Sequence[_LineTotals],
    *,
    taxation_enabled: bool = True,
) -> list[Decimal]:
    """Ex-tax share of the global discount for each item (same order as ``items``).

    * ``percentage`` p: ``share_i = (line_subtotal_i - line_discount_i) * p / 100``.
      Tax scales with the base, so the gross drops by exactly p%.
    * ``absolute`` D (clamped to the gross items total): distributed by each
      line's share of the gross, then divided out of VAT so
      ``Σ (share_i * (1 + vat_i))`` == D. The last item absorbs cent drift.

    Returns zeros when there is no global discount or no items.

    ``taxation_enabled=False`` (§10): every ``vat_i`` used below is forced
    to 0 for this calculation — see ``_effective_vat_rate``.
    """
    zeros = [Decimal("0.00") for _ in items]
    if not items or not discount_type or not discount_value:
        return zeros

    value = Decimal(str(discount_value))
    if discount_type == "percentage":
        return [
            (
                (Decimal(str(i.line_subtotal)) - Decimal(str(i.line_discount))) * value / 100
            ).quantize(CENT)
            for i in items
        ]

    items_total = sum((Decimal(str(i.line_total)) for i in items), Decimal("0"))
    if items_total <= 0:
        return zeros
    discount = min(value, items_total)
    shares = [
        (
            discount
            * Decimal(str(i.line_total))
            / items_total
            / (1 + _effective_vat_rate(i, taxation_enabled) / 100)
        ).quantize(CENT)
        for i in items
    ]
    # ponytail: drift lands on the last line; VAT-weighted largest-remainder if a cent ever matters.
    gross_allocated = sum(
        (
            s * (1 + _effective_vat_rate(i, taxation_enabled) / 100)
            for s, i in zip(shares, items, strict=True)
        ),
        Decimal("0"),
    )
    last_vat = 1 + _effective_vat_rate(items[-1], taxation_enabled) / 100
    shares[-1] = (shares[-1] + (discount - gross_allocated) / last_vat).quantize(CENT)
    return shares


def allocate_bundle_discount(
    implied_discount_net: Decimal,
    items: Sequence[_LineTotals],
) -> list[Decimal]:
    """Ex-tax share of a bundle's implied discount for each member line
    (same order as ``items``) — GitHub #50, DF-49 · B10.

    **Net/ex-tax-based, not the same formula as
    ``allocate_global_discount``'s absolute branch, which is
    gross/VAT-inclusive.** A bundle (``catalog.TreatmentBundle``) stores
    only a flat ``bundle_price``, never a discount — the discount it
    implies is ``members_subtotal_now - bundle_price``, computed by the
    caller from each member's *current* catalog ``default_price``. That
    figure is already net (``default_price`` has no VAT baked in), so
    there is nothing to divide back out of VAT the way the global-discount
    absolute branch must; forcing it through that formula would need a
    spurious gross/VAT round-trip for a value that was never gross in the
    first place. Proportional by each line's own net base
    (``line_subtotal - line_discount``); the last line absorbs any cent
    drift, the same convention ``allocate_global_discount`` uses.

    Returns zeros when there is no discount (non-positive or ``None``) or
    no items. Clamps the discount to the items' total net base, same as
    ``allocate_global_discount`` clamps to the gross total.
    """
    zeros = [Decimal("0.00") for _ in items]
    if not items or not implied_discount_net or implied_discount_net <= 0:
        return zeros

    bases = [Decimal(str(i.line_subtotal)) - Decimal(str(i.line_discount)) for i in items]
    total_base = sum(bases, Decimal("0"))
    if total_base <= 0:
        return zeros

    discount = min(implied_discount_net, total_base)
    shares = [(discount * base / total_base).quantize(CENT) for base in bases]
    allocated = sum(shares, Decimal("0"))
    shares[-1] = (shares[-1] + (discount - allocated)).quantize(CENT)
    return shares


def net_line_amount(item: _LineTotals, global_share: Decimal) -> Decimal:
    """Ex-tax amount the patient actually agreed to pay for a line."""
    return (
        Decimal(str(item.line_subtotal)) - Decimal(str(item.line_discount)) - global_share
    ).quantize(CENT)


def net_line_total(
    item: _LineTotals, global_share: Decimal, *, taxation_enabled: bool = True
) -> Decimal:
    """VAT-inclusive amount the patient actually pays for a line (line + global
    discount applied, VAT on the discounted base). ``Σ net_line_total`` is the
    budget total — every price surface shows this figure (issue #181).

    ``taxation_enabled=False`` (§10): the rate used is forced to 0 for
    this calculation only — see ``_effective_vat_rate``.
    """
    base = net_line_amount(item, global_share)
    return (base * (1 + _effective_vat_rate(item, taxation_enabled) / 100)).quantize(CENT)


class _TaxedLine(Protocol):
    line_subtotal: Decimal
    line_discount: Decimal
    line_tax: Decimal
    vat_rate: float


def effective_rate_from_line_tax(item: _TaxedLine) -> Decimal:
    """Recovers the rate *actually* used for an item already run through
    ``BudgetItemService._calculate_line_totals`` — 0 if taxation was
    disabled when that calculation ran, the item's own ``vat_rate``
    otherwise (financial architecture program F2, §10).

    Use this (never ``item.vat_rate`` directly) for any further
    proration/display derived from an already-priced item — a
    *display*-time consumer (a response schema, a PDF, an event
    snapshot) has no reason to re-resolve the organization's current
    ``taxation_enabled`` flag: the item's own already-computed
    ``line_tax`` already encodes exactly what was charged, and deriving
    from it can never drift out of sync the way a second, independently
    -resolved flag could if a future call site forgot to pass it. Only
    the one place that computes ``line_tax`` for the *first* time
    (``BudgetItemService``) needs the real async resolver.
    """
    taxable = Decimal(str(item.line_subtotal)) - Decimal(str(item.line_discount))
    if not taxable:
        return Decimal(str(item.vat_rate))
    return Decimal(str(item.line_tax)) / taxable * 100


class EffectiveRateView:
    """Wraps any already-priced line item (a ``BudgetItem`` ORM row, a
    ``BudgetItemResponse``, ...) for ``allocate_global_discount``/
    ``net_line_total``, substituting ``vat_rate`` with
    ``effective_rate_from_line_tax`` — never the item's raw snapshot.
    One shared wrapper for every *display*/*post-hoc* consumer (response
    schemas, PDFs, event snapshots) that reads an already-computed item,
    as opposed to ``BudgetItemService``, which computes ``line_tax`` for
    the first time and legitimately needs the real async
    ``taxation_enabled_for_clinic`` resolver instead.
    """

    __slots__ = ("line_subtotal", "line_discount", "line_total", "vat_rate")

    def __init__(self, item: _TaxedLine) -> None:
        self.line_subtotal = item.line_subtotal
        self.line_discount = item.line_discount
        self.line_total = item.line_total
        self.vat_rate = effective_rate_from_line_tax(item)
