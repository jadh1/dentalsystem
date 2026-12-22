"""Accounting export service — gestoría-ready rows + CSV/ZIP files.

Invoice-centric by design: only issued invoices and the payments
**allocated to them** (``InvoicePayment``) are exported. The raw payment
ledger is never surfaced — the off-books boundary (ADR 0010) forbids
juxtaposing the collection axis against the invoice axis. A cash payment
not tied to any invoice simply does not appear here.

Data is read through billing's service API (``InvoiceService``); this
module imports no billing/payments models and owns no tables.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.csv_safety import csv_cell
from app.core.utils.dates import clinic_zone_for
from app.modules.billing.service import InvoiceService

_CENT = Decimal("0.01")


def _allocate_minor_units(
    weights: list[tuple[UUID, Decimal]], target_total: Decimal
) -> dict[UUID, Decimal]:
    """GitHub #103 (DF-102): split ``target_total`` (already a clean
    2-decimal amount) across ``weights`` — ``(key, weight)`` pairs —
    proportional to each weight, in whole cents, with the rounding
    residual assigned deterministically so the parts sum to *exactly*
    ``target_total`` rather than drifting by a cent per independently-
    rounded link (losing or duplicating it when several links split one
    refund evenly).

    Each link's floor-rounded cents are computed first — floor never
    overshoots, so the sum of floors is always ≤ the rounded target —
    then the remaining cents (the residual) go to the links with the
    largest fractional remainder first, tie-broken by ``key`` (a stable
    UUID sort) so the same link always wins a given tie-break no matter
    what order the caller happened to list the weights in, or how many
    of its siblings got filtered out before reaching this function.

    GitHub #167 (QA12-SPLIT-01): the floor/remainder used to go through
    ``Decimal`` division (``target_total * 100 * weight / total_weight``)
    at the ambient 28-significant-digit context. Two weights that are
    mathematically proportional to the exact same fraction (e.g. 1:7:7
    splitting a 10-cent target, where both the 1-share and each 7-share
    reduce to an *identical* repeating 2/3 cents) can still round to
    textually different last digits purely because one computation's
    integer part consumes a significant digit the other's doesn't —
    confirmed directly: ``Decimal(10)/Decimal(15)`` and
    ``Decimal(70)/Decimal(15) - 4`` differ by 3e-28 despite both being
    exactly 2/3. That epsilon silently broke the UUID tie-break for
    links that should have tied, assigning the residual to the wrong
    link (the ticket's worked example: expected 0.01/0.05/0.04, got
    0.00/0.05/0.05 — link 1's cent went to link 3 instead, tested below).
    Fixed by never dividing at all until the final floor/modulo: every
    weight is scaled to an exact integer number of minor units first
    (safe since a money weight already has at most 2 decimal places, so
    ``weight * 100`` is an exact integer-valued Decimal with no
    rounding), then the whole allocation is integer quotient/remainder
    against one shared denominator — exact by construction, so two
    mathematically tied shares are now bit-for-bit, not epsilon-apart.
    """
    total_weight = sum((w for _, w in weights), Decimal("0"))
    if total_weight <= 0 or target_total == 0:
        return {k: Decimal("0.00") for k, _ in weights}

    target_cents = int((target_total * 100).to_integral_value(rounding=ROUND_HALF_UP))
    weight_units = {
        key: int((weight * 100).to_integral_value(rounding=ROUND_HALF_UP))
        for key, weight in weights
    }
    total_weight_units = sum(weight_units.values())

    remainder_units: dict[UUID, int] = {}
    floor_cents: dict[UUID, int] = {}
    for key, _ in weights:
        numerator = target_cents * weight_units[key]
        floor_cents[key] = numerator // total_weight_units
        remainder_units[key] = numerator % total_weight_units

    residual = target_cents - sum(floor_cents.values())
    ranked = sorted(
        (key for key, _ in weights),
        key=lambda key: (-remainder_units[key], str(key)),
    )
    for key in ranked[: max(residual, 0)]:
        floor_cents[key] += 1

    return {key: (Decimal(floor_cents[key]) * _CENT) for key, _ in weights}


def _allocate_refund_series(
    weights: list[tuple[UUID, Decimal]],
    payment_amount: Decimal,
    refund_amounts_in_order: list[Decimal],
) -> list[dict[UUID, Decimal]]:
    """GitHub #198: ``_allocate_minor_units`` conserves *one* refund's own
    total exactly, but a payment refunded across *several* separate refunds
    was allocating each one independently — including independently
    rounding the same fractional remainder — so the per-link corrections no
    longer summed to what full reversal actually owes. Two 0.01 refunds on
    a payment with two 0.01 links (total 0.02, fully linked) rounded the
    *same* 0.005-cent fractional share up to a whole cent on *both*
    refunds, leaving one link at -0.02 and the other at 0.00 instead of
    -0.01/-0.01; a half-linked payment refunded in many small steps drifts
    the same way, without ever needing competing links.

    Fixed by allocating the *cumulative* refunded amount at each step
    (``_allocate_minor_units`` against the running total, not each
    refund's own amount in isolation) and taking the per-link delta from
    the previous step's cumulative allocation — a telescoping sum, so the
    increments always add back up to exactly what the final cumulative
    allocation is. At full reversal (``cumulative_refunded ==
    payment_amount``), the cumulative target equals ``total_weight``
    itself, so each link's running total converges on exactly its own
    original weight — the invariant the ticket calls "full reversal zeros
    each link." ``refund_amounts_in_order`` must already be in the
    deterministic order the caller intends to attribute rows in (this
    module sorts by ``refunded_at`` then id) — this function trusts that
    order, it does not re-sort.
    """
    total_weight = sum((w for _, w in weights), Decimal("0"))
    cumulative_refunded = Decimal("0")
    previous_cumulative: dict[UUID, Decimal] = {k: Decimal("0.00") for k, _ in weights}
    increments: list[dict[UUID, Decimal]] = []
    for amount in refund_amounts_in_order:
        cumulative_refunded += amount
        exact_target = (
            (cumulative_refunded * total_weight / payment_amount)
            if payment_amount > 0
            else Decimal("0")
        ).quantize(_CENT, rounding=ROUND_HALF_UP)
        cumulative_allocation = _allocate_minor_units(weights, exact_target)
        increments.append(
            {k: cumulative_allocation[k] - previous_cumulative[k] for k, _ in weights}
        )
        previous_cumulative = cumulative_allocation
    return increments


# Non-draft statuses are the export universe. Drafts are not fiscal
# documents and never leave the clinic.
EXPORTABLE_STATUSES = ["issued", "partial", "paid", "cancelled", "voided"]

INVOICE_HEADERS = [
    "numero",
    "serie",
    "fecha_emision",
    "cliente",
    "nif",
    "base",
    "tipo_iva",
    "cuota_iva",
    "total",
    "estado",
]
PAYMENT_HEADERS = ["fecha_pago", "factura", "importe", "metodo", "referencia"]


def _vat_rate(invoice) -> str:
    """Single rate as ``21``/``10``; ``varios`` when the invoice mixes rates."""
    rates = {item.vat_rate for item in invoice.items}
    if len(rates) == 1:
        return f"{next(iter(rates)):g}"
    return "varios"


class AccountingExportService:
    @staticmethod
    async def fetch(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date | None,
        date_to: date | None,
        statuses: list[str] | None,
    ) -> list:
        """Issued invoices with items + allocated payments eager-loaded."""
        return await InvoiceService.list_for_export(
            db,
            clinic_id,
            date_from=date_from,
            date_to=date_to,
            statuses=statuses,
        )

    @staticmethod
    def invoice_rows(invoices: list) -> list[dict]:
        rows: list[dict] = []
        for inv in invoices:
            rows.append(
                {
                    "numero": inv.invoice_number or "",
                    "serie": inv.series.prefix if inv.series else "",
                    "fecha_emision": inv.issue_date.isoformat() if inv.issue_date else "",
                    "cliente": inv.billing_name or "",
                    "nif": inv.billing_tax_id or "",
                    # Taxable base = pre-tax subtotal minus discounts.
                    "base": inv.subtotal - inv.total_discount,
                    "tipo_iva": _vat_rate(inv),
                    "cuota_iva": inv.total_tax,
                    "total": inv.total,
                    "estado": inv.status,
                }
            )
        return rows

    @staticmethod
    async def payment_rows(db: AsyncSession, clinic_id: UUID, invoices: list) -> list[dict]:
        """One row per invoice↔payment allocation (off-books safe), plus
        one signed correction row per refund that actually affects an
        exported invoice (GitHub #19, DF-18 · FIN-04).

        The original allocation row is never mutated — a later refund
        on the underlying payment used to change the invoice's own
        live balance (``compute_paid_summary`` already nets refunds
        there) with no matching movement in this export, silently
        overstating net receipts by the refund amount. Each refund is
        attributed across every invoice its payment funded using the
        same proportional share ``compute_paid_summary`` already uses
        (``refund.amount * imputed / payment.amount``) — a payment
        split across several invoices only has some of its refund
        belonging to any one of them.

        GitHub #103 (DF-102): each link's share used to be rounded to
        the cent *independently* — two equal 50/50 links on a 0.01
        refund both rounded their 0.005 share up to 0.01, doubling the
        correction; three equal thirds on some refunds all rounded down
        to zero, erasing it. Shares for one refund are now allocated
        once, together, in whole cents (``_allocate_minor_units``), so
        they always sum to exactly the refund's own attributable total.

        GitHub #198: that per-refund conservation isn't enough when a
        payment is refunded across *several* refunds — each one still
        rounded its own independent share, so the *cumulative* per-link
        total could drift even though each refund's own total never did
        (see ``_allocate_refund_series``'s own docstring for the exact
        worked example). Refunds for a given payment are now allocated
        together, in deterministic ``refunded_at``-then-id order, via
        cumulative deltas — a full reversal now zeros every link exactly,
        not just on average.

        That allocation runs across *every* ``InvoicePayment`` link the
        payment has — fetched fresh here, not limited to ``invoices`` —
        so a given invoice's own share never shifts depending on which
        *other* invoices a particular export's date/status filter
        happened to include; filtering only decides which rows get
        printed, never how much any one of them is allocated.
        """
        rows: list[dict] = []
        # GitHub #164: a refund correction row used to date itself from
        # the refund's raw UTC calendar date — for any clinic not at
        # UTC+00:00, a refund made near local midnight landed on the
        # wrong accounting day.
        zone = await clinic_zone_for(db, clinic_id)
        payment_ids = {ip.payment_id for inv in invoices for ip in inv.invoice_payments}
        all_links = await InvoiceService.list_all_invoice_payment_links_for_payments(
            db, clinic_id, list(payment_ids)
        )
        weights_by_payment: dict[UUID, list[tuple[UUID, Decimal]]] = {}
        for payment_id, invoice_payment_id, amount in all_links:
            weights_by_payment.setdefault(payment_id, []).append((invoice_payment_id, amount))

        # payment_id -> {refund_id: {invoice_payment_id: incremental share}}
        allocations_by_payment: dict[UUID, dict[UUID, dict[UUID, Decimal]]] = {}

        for inv in invoices:
            for ip in inv.invoice_payments:
                p = ip.payment
                rows.append(
                    {
                        "fecha_pago": p.payment_date.isoformat() if p and p.payment_date else "",
                        "factura": inv.invoice_number or "",
                        "importe": ip.amount,
                        "metodo": p.method if p else "",
                        "referencia": (p.reference if p else "") or "",
                    }
                )
                if p is None or not p.amount or not getattr(p, "refunds", None):
                    continue

                weights = weights_by_payment.get(ip.payment_id) or [(ip.id, ip.amount)]

                if ip.payment_id not in allocations_by_payment:
                    # Only the share of the payment actually linked to an
                    # invoice (sum of weights) is ever attributable — the
                    # rest (on-account, never invoice-linked) is the
                    # "genuinely unallocated" share and must never be
                    # distributed onto these links. Deterministic order so
                    # repeated runs (and a reversed invoice iteration order,
                    # per test_refund_allocation_is_independent_of_invoice_
                    # iteration_order) attribute identically.
                    sorted_refunds = sorted(p.refunds, key=lambda r: (r.refunded_at, str(r.id)))
                    increments = _allocate_refund_series(
                        weights, p.amount, [r.amount for r in sorted_refunds]
                    )
                    allocations_by_payment[ip.payment_id] = dict(
                        zip((r.id for r in sorted_refunds), increments, strict=True)
                    )

                for refund in p.refunds:
                    share = allocations_by_payment[ip.payment_id][refund.id].get(
                        ip.id, Decimal("0.00")
                    )
                    if share <= 0:
                        continue
                    rows.append(
                        {
                            "fecha_pago": refund.refunded_at.astimezone(zone).date().isoformat()
                            if refund.refunded_at
                            else "",
                            "factura": inv.invoice_number or "",
                            "importe": -share,
                            "metodo": refund.method,
                            "referencia": f"Reembolso {str(refund.id)[:8]}",
                        }
                    )
        return rows

    @staticmethod
    def totals(rows: list[dict]) -> tuple[Decimal, Decimal, Decimal]:
        """(base, cuota, total) sums for the invoice preview."""
        base = sum((r["base"] for r in rows), Decimal("0.00"))
        cuota = sum((r["cuota_iva"] for r in rows), Decimal("0.00"))
        total = sum((r["total"] for r in rows), Decimal("0.00"))
        return base, cuota, total

    @staticmethod
    async def build_zip(
        db: AsyncSession, clinic_id: UUID, invoices: list, separator: str = ","
    ) -> bytes:
        inv_csv = to_csv(AccountingExportService.invoice_rows(invoices), INVOICE_HEADERS, separator)
        pay_rows = await AccountingExportService.payment_rows(db, clinic_id, invoices)
        pay_csv = to_csv(pay_rows, PAYMENT_HEADERS, separator)
        return to_zip({"facturas.csv": inv_csv, "cobros.csv": pay_csv})


def _fmt(value, separator: str) -> str:
    if isinstance(value, Decimal):
        s = f"{value:.2f}"
        # Spanish Excel pairs ";" with comma decimals; "," with dot.
        # Returned before the formula guard on purpose: a credit note is a
        # legitimately negative amount and must stay a number (#611).
        return s.replace(".", ",") if separator == ";" else s
    if value is None:
        return ""
    # Party names and invoice descriptions are free text, and this file goes
    # straight to the accountant's spreadsheet.
    return str(csv_cell(str(value)))


def to_csv(rows: list[dict], headers: list[str], separator: str = ",") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=separator)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_fmt(row[h], separator) for h in headers])
    # UTF-8 BOM so Excel-ES detects the encoding and renders accents.
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def to_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()
