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
from typing import Literal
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


def _allocate_cumulative_refund_shares(
    weights: list[tuple[UUID, Decimal]],
    total_weight: Decimal,
    payment_amount: Decimal,
    refunds: list,
) -> dict[UUID, dict[UUID, Decimal]]:
    """GitHub #198 (DF-197): allocate every refund on one payment against
    the *running cumulative* attributable total, not each refund's own
    amount independently.

    ``_allocate_minor_units`` is exact for a single allocation — called
    fresh for each refund's own (small) amount, repeated partial refunds
    of the same payment can still drift: two equal-weight links splitting
    a string of 1-cent refunds have no way to split a single cent, so the
    largest-remainder tie-break hands it to the same link every time
    (same weight ratios -> same ranking), and that link keeps absorbing
    whole cents the other link never gets back — detectable only across
    *multiple* refunds, which is exactly what independent per-refund
    allocation can't see. Allocating the cumulative total after each
    refund, then taking this refund's share as the *delta* against the
    previous cumulative allocation, telescopes to the exact original
    weights once every cent has been refunded (target == total_weight
    makes ``_allocate_minor_units`` return the weights back unchanged,
    with zero remainder) — a full reversal always zeros every link
    exactly, and an already-exported refund's own row never changes
    retroactively when a later refund arrives, since it's the earlier
    delta, not the running total, that was written.

    Refunds are processed in ``(refunded_at, id)`` order so the
    cumulative walk — and therefore every delta — is deterministic
    regardless of what order the caller's own collection happens to be
    in.
    """
    ordered = sorted(refunds, key=lambda r: (r.refunded_at, r.id))
    cumulative_refunded = Decimal("0")
    cumulative_allocation: dict[UUID, Decimal] = {key: Decimal("0.00") for key, _ in weights}
    deltas: dict[UUID, dict[UUID, Decimal]] = {}
    for refund in ordered:
        cumulative_refunded += refund.amount
        target = (
            (cumulative_refunded * total_weight / payment_amount).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            if payment_amount > 0
            else Decimal("0.00")
        )
        new_allocation = _allocate_minor_units(weights, target)
        deltas[refund.id] = {
            key: new_allocation[key] - cumulative_allocation.get(key, Decimal("0.00"))
            for key, _ in weights
        }
        cumulative_allocation = new_allocation
    return deltas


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
        period_basis: Literal["invoice", "transaction"] = "invoice",
    ) -> list:
        """Issued invoices with items + allocated payments eager-loaded.

        GitHub #199: ``period_basis`` is forwarded unchanged to
        ``InvoiceService.list_for_export`` — see that function's own
        docstring for the invoice-cohort vs. transaction-period
        distinction. ``payment_rows`` below does the precise,
        clinic-local-day row filtering for transaction mode; this call
        only decides which invoices are even candidates.
        """
        return await InvoiceService.list_for_export(
            db,
            clinic_id,
            date_from=date_from,
            date_to=date_to,
            statuses=statuses,
            period_basis=period_basis,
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
    async def payment_rows(
        db: AsyncSession,
        clinic_id: UUID,
        invoices: list,
        date_from: date | None = None,
        date_to: date | None = None,
        period_basis: Literal["invoice", "transaction"] = "invoice",
    ) -> list[dict]:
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

        GitHub #199: ``period_basis="transaction"`` filters each row by
        its *own* date — ``payment_date`` for the allocation row,
        clinic-local ``refunded_at`` for a refund correction — rather
        than by the invoice's issue date. The allocation itself (the
        block above) is computed over every link regardless of mode;
        only whether a given row is *printed* changes, so a transaction-
        period export still agrees cent-for-cent with an invoice-cohort
        one on how much any single link was ever allocated.
        """
        rows: list[dict] = []
        # GitHub #164: a refund correction row used to date itself from
        # the refund's raw UTC calendar date — for any clinic not at
        # UTC+00:00, a refund made near local midnight landed on the
        # wrong accounting day.
        zone = await clinic_zone_for(db, clinic_id)

        def _in_window(d: date | None) -> bool:
            if period_basis != "transaction":
                return True
            if d is None:
                return False
            if date_from and d < date_from:
                return False
            if date_to and d > date_to:
                return False
            return True

        payment_ids = {ip.payment_id for inv in invoices for ip in inv.invoice_payments}
        all_links = await InvoiceService.list_all_invoice_payment_links_for_payments(
            db, clinic_id, list(payment_ids)
        )
        weights_by_payment: dict[UUID, list[tuple[UUID, Decimal]]] = {}
        for payment_id, invoice_payment_id, amount in all_links:
            weights_by_payment.setdefault(payment_id, []).append((invoice_payment_id, amount))

        # payment_id -> {refund_id: {invoice_payment_id: allocated share}}
        # — one cumulative walk per payment (GitHub #198), not one
        # independent allocation per refund.
        allocations: dict[UUID, dict[UUID, dict[UUID, Decimal]]] = {}

        for inv in invoices:
            for ip in inv.invoice_payments:
                p = ip.payment
                if _in_window(p.payment_date if p else None):
                    rows.append(
                        {
                            "fecha_pago": p.payment_date.isoformat()
                            if p and p.payment_date
                            else "",
                            "factura": inv.invoice_number or "",
                            "importe": ip.amount,
                            "metodo": p.method if p else "",
                            "referencia": (p.reference if p else "") or "",
                        }
                    )
                if p is None or not p.amount or not getattr(p, "refunds", None):
                    continue

                weights = weights_by_payment.get(ip.payment_id) or [(ip.id, ip.amount)]
                total_weight = sum((w for _, w in weights), Decimal("0"))

                if ip.payment_id not in allocations:
                    # Only the share of the payment actually linked to an
                    # invoice (total_weight) is ever attributable — the
                    # rest (on-account, never invoice-linked) is the
                    # "genuinely unallocated" share and must never be
                    # distributed onto these links.
                    allocations[ip.payment_id] = _allocate_cumulative_refund_shares(
                        weights, total_weight, p.amount, list(p.refunds)
                    )

                for refund in p.refunds:
                    share = (
                        allocations[ip.payment_id].get(refund.id, {}).get(ip.id, Decimal("0.00"))
                    )
                    if share <= 0:
                        continue
                    refund_local_date = (
                        refund.refunded_at.astimezone(zone).date() if refund.refunded_at else None
                    )
                    if not _in_window(refund_local_date):
                        continue
                    rows.append(
                        {
                            "fecha_pago": refund_local_date.isoformat()
                            if refund_local_date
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
        db: AsyncSession,
        clinic_id: UUID,
        invoices: list,
        separator: str = ",",
        date_from: date | None = None,
        date_to: date | None = None,
        period_basis: Literal["invoice", "transaction"] = "invoice",
    ) -> bytes:
        inv_csv = to_csv(AccountingExportService.invoice_rows(invoices), INVOICE_HEADERS, separator)
        pay_rows = await AccountingExportService.payment_rows(
            db, clinic_id, invoices, date_from, date_to, period_basis
        )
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
