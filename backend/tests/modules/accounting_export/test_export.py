"""Tests for the accounting_export module.

Covers row building, the off-books invoice-centric boundary, clinic
isolation, and the HTTP endpoints (preview + ZIP download + RBAC).
"""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.permissions import has_permission
from app.core.auth.service import create_access_token, hash_password
from app.modules.accounting_export.service import (
    AccountingExportService,
    _allocate_cumulative_refund_shares,
    _allocate_minor_units,
)
from app.modules.billing.models import Invoice, InvoiceItem, InvoicePayment
from app.modules.billing.service import InvoiceService
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment, Refund


async def _invoice(
    db: AsyncSession,
    clinic_id,
    patient_id,
    user_id,
    *,
    number: str,
    status: str = "issued",
    rates: list[float] = (21.0,),
    issue_date_: date = date(2026, 5, 15),
) -> Invoice:
    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        invoice_number=number,
        sequential_number=sum(ord(c) for c in number),
        status=status,
        issue_date=issue_date_,
        billing_name="Acme SL",
        billing_tax_id="B12345678",
        subtotal=Decimal("100.00"),
        total_discount=Decimal("0.00"),
        total_tax=Decimal("21.00"),
        total=Decimal("121.00"),
        created_by=user_id,
        issued_by=user_id,
    )
    db.add(inv)
    await db.flush()
    for i, r in enumerate(rates):
        db.add(
            InvoiceItem(
                id=uuid4(),
                clinic_id=clinic_id,
                invoice_id=inv.id,
                description=f"Item {i}",
                unit_price=Decimal("100.00"),
                quantity=1,
                vat_rate=r,
                display_order=i,
            )
        )
    await db.flush()
    return inv


async def _pay_invoice(db, clinic_id, patient_id, user_id, invoice_id, amount) -> Payment:
    pay = Payment(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        amount=amount,
        currency="EUR",
        base_currency_equivalent=amount,
        method="card",
        payment_date=date(2026, 5, 16),
        reference="REF-1",
        recorded_by=user_id,
    )
    db.add(pay)
    await db.flush()
    db.add(
        InvoicePayment(
            id=uuid4(),
            clinic_id=clinic_id,
            invoice_id=invoice_id,
            payment_id=pay.id,
            amount=amount,
            created_by=user_id,
        )
    )
    await db.flush()
    return pay


async def _refund(
    db, clinic_id, payment_id, user_id, amount, refunded_at=date(2026, 5, 20)
) -> Refund:
    from datetime import UTC, datetime

    refund = Refund(
        id=uuid4(),
        clinic_id=clinic_id,
        payment_id=payment_id,
        amount=amount,
        method="card",
        reason_code="error",
        refunded_at=datetime.combine(refunded_at, datetime.min.time(), tzinfo=UTC),
        refunded_by=user_id,
    )
    db.add(refund)
    await db.flush()
    return refund


async def _me(client: AsyncClient, headers: dict) -> str:
    res = await client.get("/api/v1/auth/me", headers=headers)
    return res.json()["data"]["user"]["id"]


async def _payment_with_links(
    db,
    clinic_id,
    patient_id,
    user_id,
    payment_amount: Decimal,
    links: list[tuple],
    payment_date_: date = date(2026, 5, 16),
) -> Payment:
    """A payment with one or more ``InvoicePayment`` links, amounts
    given explicitly rather than inferred — needed for #103's
    partial-allocation and multi-way-split scenarios the simpler
    ``_pay_invoice`` helper can't express."""
    payment = Payment(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        amount=payment_amount,
        currency="EUR",
        base_currency_equivalent=payment_amount,
        method="card",
        payment_date=payment_date_,
        recorded_by=user_id,
    )
    db.add(payment)
    await db.flush()
    for invoice_id, amount in links:
        db.add(
            InvoicePayment(
                id=uuid4(),
                clinic_id=clinic_id,
                invoice_id=invoice_id,
                payment_id=payment.id,
                amount=amount,
                created_by=user_id,
            )
        )
    await db.flush()
    return payment


# --- service / row building --------------------------------------------------


@pytest.mark.asyncio
async def test_rows_and_offbooks_boundary(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)

    paid = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-1")
    await _pay_invoice(
        db_session, test_clinic.id, test_patient.id, user_id, paid.id, Decimal("121.00")
    )
    await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-2")
    # A draft must never be exported.
    await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-3", status="draft"
    )
    # A payment NOT linked to any invoice — off-books cash. Must not leak.
    db_session.add(
        Payment(
            id=uuid4(),
            clinic_id=test_clinic.id,
            patient_id=test_patient.id,
            amount=Decimal("50.00"),
            currency="EUR",
            base_currency_equivalent=Decimal("50.00"),
            method="cash",
            payment_date=date(2026, 5, 20),
            recorded_by=user_id,
        )
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 5, 1), date(2026, 5, 31), None
    )
    inv_rows = AccountingExportService.invoice_rows(invoices)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    numbers = {r["numero"] for r in inv_rows}
    assert numbers == {"FAC-1", "FAC-2"}  # draft excluded
    assert all(r["base"] == Decimal("100.00") for r in inv_rows)
    assert all(r["cuota_iva"] == Decimal("21.00") for r in inv_rows)
    # Only the invoice-linked payment is exported; the cash payment is not.
    assert len(pay_rows) == 1
    assert pay_rows[0]["factura"] == "FAC-1"
    assert pay_rows[0]["importe"] == Decimal("121.00")


@pytest.mark.asyncio
async def test_full_refund_produces_a_signed_correction_row(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """DF-18 (GitHub #19): a full refund must produce a negative
    correction row -- the original allocation row stays unchanged
    (audit trail), but net exported receipts must reconcile."""
    user_id = await _me(client, auth_headers)
    inv = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-REF")
    payment = await _pay_invoice(
        db_session, test_clinic.id, test_patient.id, user_id, inv.id, Decimal("121.00")
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("121.00"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    assert len(pay_rows) == 2
    original = next(r for r in pay_rows if r["importe"] > 0)
    correction = next(r for r in pay_rows if r["importe"] < 0)
    assert original["importe"] == Decimal("121.00")
    assert correction["importe"] == Decimal("-121.00")
    assert correction["factura"] == "FAC-REF"
    assert correction["fecha_pago"] == "2026-05-20"
    assert sum(r["importe"] for r in pay_rows) == Decimal("0.00")


@pytest.mark.asyncio
async def test_partial_refund_produces_a_proportional_correction(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)
    inv = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-PART")
    payment = await _pay_invoice(
        db_session, test_clinic.id, test_patient.id, user_id, inv.id, Decimal("100.00")
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("30.00"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    assert sum(r["importe"] for r in pay_rows) == Decimal("70.00")


@pytest.mark.asyncio
async def test_refund_on_a_payment_split_across_two_invoices_is_attributed_proportionally(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """A single payment funding two invoices (60/40 split) is refunded
    in full -- each invoice's correction must reflect only its own
    share, not the whole refund."""
    user_id = await _me(client, auth_headers)
    inv_a = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-SPLIT-A"
    )
    inv_b = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-SPLIT-B"
    )

    payment = Payment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 5, 16),
        recorded_by=user_id,
    )
    db_session.add(payment)
    await db_session.flush()
    db_session.add_all(
        [
            InvoicePayment(
                id=uuid4(),
                clinic_id=test_clinic.id,
                invoice_id=inv_a.id,
                payment_id=payment.id,
                amount=Decimal("60.00"),
                created_by=user_id,
            ),
            InvoicePayment(
                id=uuid4(),
                clinic_id=test_clinic.id,
                invoice_id=inv_b.id,
                payment_id=payment.id,
                amount=Decimal("40.00"),
                created_by=user_id,
            ),
        ]
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("100.00"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    correction_a = next(r for r in pay_rows if r["factura"] == "FAC-SPLIT-A" and r["importe"] < 0)
    correction_b = next(r for r in pay_rows if r["factura"] == "FAC-SPLIT-B" and r["importe"] < 0)
    assert correction_a["importe"] == Decimal("-60.00")
    assert correction_b["importe"] == Decimal("-40.00")


@pytest.mark.asyncio
async def test_equal_halves_refund_correction_sums_to_exactly_the_refund(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """GitHub #103 (DF-102): a 2.00 payment split 1.00/1.00 across two
    invoices, refunded 0.01 -- independent per-link rounding rounded
    both 0.005 shares *up* to 0.01, doubling the correction to 0.02.
    The two links' corrections must now sum to exactly -0.01."""
    user_id = await _me(client, auth_headers)
    inv_a = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-HALF-A"
    )
    inv_b = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-HALF-B"
    )
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("2.00"),
        [(inv_a.id, Decimal("1.00")), (inv_b.id, Decimal("1.00"))],
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    corrections = [r["importe"] for r in pay_rows if r["importe"] < 0]
    assert sum(corrections) == Decimal("-0.01")
    assert len(corrections) == 1, "only one link may receive the single surviving cent"


@pytest.mark.asyncio
async def test_equal_thirds_refund_correction_never_rounds_away_to_zero(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """Three equal 1.00 links on a 3.00 payment, refunded 0.01 --
    independent per-link rounding rounded every ~0.00333 share *down*
    to zero, erasing the refund from the export entirely. The three
    links' corrections must now still sum to exactly -0.01."""
    user_id = await _me(client, auth_headers)
    invs = [
        await _invoice(
            db_session, test_clinic.id, test_patient.id, user_id, number=f"FAC-THIRD-{i}"
        )
        for i in range(3)
    ]
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("3.00"),
        [(inv.id, Decimal("1.00")) for inv in invs],
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    corrections = [r["importe"] for r in pay_rows if r["importe"] < 0]
    assert sum(corrections) == Decimal("-0.01")
    assert len(corrections) == 1, "only one of the three equal links may receive the surviving cent"


@pytest.mark.asyncio
async def test_two_equal_one_cent_refunds_fully_reverse_to_zero_each_link(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """The ticket's own worked example: a 0.02 payment split 0.01/0.01
    across two invoices, refunded in two 0.01 steps. Independent
    per-refund allocation handed the single residual cent to the same
    link both times (-0.02 total on one link, 0 on the other), leaving
    net receipts of -0.01 and +0.01 instead of exactly zero each.
    Computed independently here (not by calling the function under
    test): a full reversal must leave both links' original allocation
    exactly cancelled by their corrections, net zero, full stop.
    """
    user_id = await _me(client, auth_headers)
    inv_a = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-2C-A")
    inv_b = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-2C-B")
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("0.02"),
        [(inv_a.id, Decimal("0.01")), (inv_b.id, Decimal("0.01"))],
    )
    await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"), date(2026, 5, 20)
    )
    await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"), date(2026, 5, 21)
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    net_by_invoice: dict[str, Decimal] = {}
    for row in pay_rows:
        net_by_invoice[row["factura"]] = (
            net_by_invoice.get(row["factura"], Decimal("0")) + row["importe"]
        )

    assert net_by_invoice == {"FAC-2C-A": Decimal("0.00"), "FAC-2C-B": Decimal("0.00")}, (
        "a fully-refunded payment must leave exactly zero net on every link it funded, "
        "never a drifted +/-0.01 on either side"
    )
    assert sum(r["importe"] for r in pay_rows if r["importe"] < 0) == Decimal("-0.02")


@pytest.mark.asyncio
async def test_repeated_small_refunds_on_a_half_linked_payment_never_exceed_the_linked_ceiling(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """GitHub #198: a 1.00 payment with only 0.50 ever linked to an
    invoice, refunded via two separate 0.01 steps (0.02 total, partial
    reversal). The correctly-attributable cumulative share is
    0.02 * 0.50/1.00 = 0.01 exactly. The OLD code rounded each
    independent step's 0.005-cent fractional share up to a full cent,
    cumulatively attributing 0.02 — double the real linked share, and
    in the worst case (many small refunds) drifting the link's
    correction past its own original linked amount entirely."""
    user_id = await _me(client, auth_headers)
    inv = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-HALFLINK"
    )
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("1.00"),
        [(inv.id, Decimal("0.50"))],
    )
    await _refund(
        db_session,
        test_clinic.id,
        payment.id,
        user_id,
        Decimal("0.01"),
        refunded_at=date(2026, 5, 20),
    )
    await _refund(
        db_session,
        test_clinic.id,
        payment.id,
        user_id,
        Decimal("0.01"),
        refunded_at=date(2026, 5, 21),
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    correction = sum((r["importe"] for r in pay_rows if r["importe"] < 0), Decimal("0.00"))
    assert correction == Decimal("-0.01")


@pytest.mark.asyncio
async def test_earlier_refund_row_is_stable_when_a_later_refund_arrives(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """A refund already exported must keep the exact same correction
    amount once a later refund on the same payment is recorded — the
    cumulative walk must only ever affect the *new* refund's own delta,
    never retroactively rewrite an earlier one."""
    user_id = await _me(client, auth_headers)
    inv_a = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-ST-A")
    inv_b = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-ST-B")
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("10.00"),
        [(inv_a.id, Decimal("5.00")), (inv_b.id, Decimal("5.00"))],
    )
    first_refund = await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("1.00"), date(2026, 5, 20)
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    before_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)
    first_refund_corrections_before = {
        r["factura"]: r["importe"]
        for r in before_rows
        if r["importe"] < 0 and r["referencia"] == f"Reembolso {str(first_refund.id)[:8]}"
    }

    await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("3.00"), date(2026, 5, 21)
    )
    await db_session.commit()

    invoices_after = await AccountingExportService.fetch(
        db_session, test_clinic.id, None, None, None
    )
    after_rows = await AccountingExportService.payment_rows(
        db_session, test_clinic.id, invoices_after
    )
    first_refund_corrections_after = {
        r["factura"]: r["importe"]
        for r in after_rows
        if r["importe"] < 0 and r["referencia"] == f"Reembolso {str(first_refund.id)[:8]}"
    }

    assert first_refund_corrections_after == first_refund_corrections_before, (
        "the first refund's own exported correction must not change once a second, "
        "later refund on the same payment is recorded"
    )


def test_allocate_cumulative_refund_shares_sums_to_exact_weights_at_full_reversal():
    """Property check across several link counts and refund schedules
    (mirrors the ticket's own synthetic sweep): whatever the sequence of
    partial refunds, once their amounts sum to the full payment, the
    cumulative allocation must equal the original weights exactly —
    zero drift, zero residual left on any link."""
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    def _refund_obj(amount: Decimal, offset_minutes: int) -> SimpleNamespace:
        return SimpleNamespace(
            id=uuid4(),
            amount=amount,
            refunded_at=datetime(2026, 5, 1, tzinfo=UTC) + timedelta(minutes=offset_minutes),
        )

    scenarios = [
        # (weights, refund_amounts) — refund_amounts sum to the payment total.
        ([Decimal("0.01"), Decimal("0.01")], [Decimal("0.01"), Decimal("0.01")]),
        ([Decimal("1.00"), Decimal("1.00"), Decimal("1.00")], [Decimal("0.01")] * 300),
        ([Decimal("7.00"), Decimal("7.00"), Decimal("1.00")], [Decimal("0.05")] * 300),
        ([Decimal("3.33"), Decimal("3.33"), Decimal("3.34")], [Decimal("1.00")] * 10),
    ]
    for weight_amounts, refund_amounts in scenarios:
        keys = [uuid4() for _ in weight_amounts]
        weights = list(zip(keys, weight_amounts))
        total_weight = sum(weight_amounts, Decimal("0"))
        refunds = [_refund_obj(amt, i + 1) for i, amt in enumerate(refund_amounts)]

        deltas = _allocate_cumulative_refund_shares(weights, total_weight, total_weight, refunds)

        final_by_key = {key: Decimal("0.00") for key in keys}
        for refund in refunds:
            for key, share in deltas[refund.id].items():
                final_by_key[key] += share

        for key, original_weight in weights:
            assert final_by_key[key] == original_weight.quantize(Decimal("0.01")), (
                weight_amounts,
                refund_amounts,
            )


def test_allocate_minor_units_1_7_7_matches_exact_rational_tie_break():
    """GitHub #167 (QA12-SPLIT-01): weights 1.00/7.00/7.00 splitting a
    0.10 target have exact shares 2/3, 4+2/3, 4+2/3 cents — the first
    and every other link's *fractional remainder* is mathematically
    identical (2/3), so the two cents of residual must go to the two
    smallest UUIDs among all three (a genuine three-way tie), never
    preferring link 2/3 over link 1 just because they were computed via
    a different division (``70/15`` vs ``10/15``) that happens to round
    to a different last digit at 28-digit Decimal precision. Pinned
    against the ticket's own expected output, computed independently by
    hand (floor(2/3 cent)=0 for all three, residual=2, exact three-way
    tie breaks by ascending UUID), not by calling this same helper.
    """
    k1, k2, k3 = uuid4(), uuid4(), uuid4()
    while not (k1 < k2 < k3):  # pin a known ascending order for the assertion below
        k1, k2, k3 = uuid4(), uuid4(), uuid4()
    weights = [(k1, Decimal("1.00")), (k2, Decimal("7.00")), (k3, Decimal("7.00"))]

    result = _allocate_minor_units(weights, Decimal("0.10"))
    assert result[k1] == Decimal("0.01")
    assert result[k2] == Decimal("0.05")
    assert result[k3] == Decimal("0.04")
    assert sum(result.values()) == Decimal("0.10")

    # Reversed listing order must not change the outcome - the tie-break
    # is keyed on the UUID itself, never on list position.
    reversed_result = _allocate_minor_units(list(reversed(weights)), Decimal("0.10"))
    assert reversed_result == result

    # 7,1,1 splitting 0.03 cents: floors are 2/0/0 (21/9=2.33, 3/9=0.33
    # each) with all three remainders exactly tied at 1/3 - only one
    # residual cent this time, so it goes to the single smallest UUID
    # (k1), landing on k1=3, not an even 1/1/1 split.
    weights_711 = [(k1, Decimal("7.00")), (k2, Decimal("1.00")), (k3, Decimal("1.00"))]
    result_711 = _allocate_minor_units(weights_711, Decimal("0.03"))
    assert result_711[k1] == Decimal("0.03")
    assert result_711[k2] == Decimal("0.00")
    assert result_711[k3] == Decimal("0.00")
    assert sum(result_711.values()) == Decimal("0.03")


@pytest.mark.asyncio
async def test_refund_correction_splits_1_7_7_weighted_links_by_exact_tie_break(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """End-to-end version of the direct unit test above, through the
    real payment/refund/export path - not just the pure helper.

    The allocation's tie-break key is ``InvoicePayment.id`` (confirmed
    directly in service.py's ``payment_rows``), so the three links'
    ids are pinned here to a known ascending order matching the ticket's
    own canonical scenario (weight 1.00 gets the smallest id) - without
    that control, which two of the three genuinely-tied links win the
    residual is legitimately UUID-dependent and the exact per-link
    amounts aren't a meaningful assertion, only the conservation sum is.
    With the ids pinned, the per-link amounts are deterministic too.
    """
    user_id = await _me(client, auth_headers)
    invs = [
        await _invoice(
            db_session, test_clinic.id, test_patient.id, user_id, number=f"FAC-SPLIT-{i}"
        )
        for i in range(3)
    ]
    payment = Payment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        amount=Decimal("15.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("15.00"),
        method="card",
        payment_date=date(2026, 5, 16),
        recorded_by=user_id,
    )
    db_session.add(payment)
    await db_session.flush()
    for i, (inv, amount) in enumerate(
        zip(invs, [Decimal("1.00"), Decimal("7.00"), Decimal("7.00")], strict=True), start=1
    ):
        db_session.add(
            InvoicePayment(
                id=UUID(int=i),  # ascending 1, 2, 3 - matches the ticket's own vector
                clinic_id=test_clinic.id,
                invoice_id=inv.id,
                payment_id=payment.id,
                amount=amount,
                created_by=user_id,
            )
        )
    await db_session.flush()
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("0.10"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    corrections_by_invoice_number = {
        r["factura"]: r["importe"] for r in pay_rows if r["importe"] < 0
    }
    assert sum(corrections_by_invoice_number.values()) == Decimal("-0.10")
    assert corrections_by_invoice_number[invs[0].invoice_number] == Decimal("-0.01")
    assert corrections_by_invoice_number[invs[1].invoice_number] == Decimal("-0.05")
    assert corrections_by_invoice_number[invs[2].invoice_number] == Decimal("-0.04")


@pytest.mark.asyncio
async def test_refund_allocation_is_independent_of_invoice_iteration_order(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """The same refund allocated across the same links must land on
    the same invoice regardless of which order the caller happens to
    iterate the invoices in -- the residual-cent tie-break is by
    invoice_payment id, never by row order."""
    user_id = await _me(client, auth_headers)
    invs = [
        await _invoice(
            db_session, test_clinic.id, test_patient.id, user_id, number=f"FAC-ORDER-{i}"
        )
        for i in range(3)
    ]
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("3.00"),
        [(inv.id, Decimal("1.00")) for inv in invs],
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    forward = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)
    backward = await AccountingExportService.payment_rows(
        db_session, test_clinic.id, list(reversed(invoices))
    )

    def _corrections(rows: list[dict]) -> dict[str, Decimal]:
        return {r["factura"]: r["importe"] for r in rows if r["importe"] < 0}

    assert _corrections(forward) == _corrections(backward)


@pytest.mark.asyncio
async def test_refund_share_excludes_the_portion_never_linked_to_an_invoice(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """A 100.00 payment with only 60.00 actually linked to an invoice
    (the other 40.00 sat on-account, never invoiced) refunded in full
    must only ever attribute 60.00 of that refund to the invoice -- the
    unlinked 40.00 is a genuinely unallocated share and must never be
    force-distributed onto the one link that exists."""
    user_id = await _me(client, auth_headers)
    inv = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-PARTIAL")
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("100.00"),
        [(inv.id, Decimal("60.00"))],
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("100.00"))
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    pay_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)

    correction = next(r for r in pay_rows if r["importe"] < 0)
    assert correction["importe"] == Decimal("-60.00")


@pytest.mark.asyncio
async def test_invoice_correction_is_stable_across_a_filtered_export(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """A link's own allocated correction must not change just because
    a *different*, sibling invoice sharing the same payment gets left
    out of a particular export run -- allocation runs across the
    payment's complete link set first; filtering only decides which
    rows actually get printed, never how much any one of them was
    allocated (GitHub #103 acceptance criteria: 'apply export filters
    after allocation')."""
    user_id = await _me(client, auth_headers)
    inv_a = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-FILT-A"
    )
    inv_b = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-FILT-B"
    )
    inv_c = await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-FILT-C"
    )
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("3.00"),
        [(inv_a.id, Decimal("1.00")), (inv_b.id, Decimal("1.00")), (inv_c.id, Decimal("1.00"))],
    )
    await _refund(db_session, test_clinic.id, payment.id, user_id, Decimal("0.01"))
    await db_session.commit()

    full = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    full_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, full)
    full_corrections = {r["factura"]: r["importe"] for r in full_rows if r["importe"] < 0}

    filtered = [inv for inv in full if inv.invoice_number != "FAC-FILT-C"]
    filtered_rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, filtered)
    filtered_corrections = {r["factura"]: r["importe"] for r in filtered_rows if r["importe"] < 0}

    for invoice_number, amount in filtered_corrections.items():
        assert amount == full_corrections[invoice_number], (
            "a filtered-out sibling invoice must never change another invoice's own "
            "already-allocated correction"
        )


# --------------------------------------------------------------- GitHub #199
# "transaction" period_basis must report a real cash period (by
# payment_date / clinic-local refunded_at), not an invoice-issuance
# cohort — a January invoice paid in February and refunded in March must
# show up under February and March queries, not just January.


@pytest.mark.asyncio
async def test_transaction_period_basis_finds_the_invoice_by_payment_date_not_issue_date(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)
    inv = await _invoice(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        number="FAC-TXN-A",
        issue_date_=date(2026, 1, 15),
    )
    await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("100.00"),
        [(inv.id, Decimal("100.00"))],
        payment_date_=date(2026, 2, 10),
    )
    await db_session.commit()

    # Invoice-cohort mode (default): found only when querying its issue
    # month, January — unaffected by this fix, confirms no regression.
    january_invoice_mode = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 1, 1), date(2026, 1, 31), None
    )
    assert {i.invoice_number for i in january_invoice_mode} == {"FAC-TXN-A"}

    february_invoice_mode = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 2, 1), date(2026, 2, 28), None
    )
    assert february_invoice_mode == [], (
        "invoice-cohort mode must stay keyed to issue_date — unchanged by this fix"
    )

    # Transaction mode: found by payment_date (February), not issue_date
    # (January) — and NOT found querying January, since no cash event
    # happened then.
    february_txn_mode = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 2, 1), date(2026, 2, 28), None, "transaction"
    )
    assert {i.invoice_number for i in february_txn_mode} == {"FAC-TXN-A"}

    january_txn_mode = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 1, 1), date(2026, 1, 31), None, "transaction"
    )
    assert january_txn_mode == [], (
        "transaction mode must not surface an invoice whose issue month had "
        "no payment or refund activity of its own"
    )


@pytest.mark.asyncio
async def test_transaction_period_basis_splits_payment_and_refund_rows_by_their_own_date(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """The ticket's own reproduction: a January invoice paid in February
    and refunded in March must show the payment row under February and
    the refund row under March — never both under the same query, and
    never omitted from both."""
    user_id = await _me(client, auth_headers)
    inv = await _invoice(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        number="FAC-TXN-B",
        issue_date_=date(2026, 1, 15),
    )
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("100.00"),
        [(inv.id, Decimal("100.00"))],
        payment_date_=date(2026, 2, 10),
    )
    await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("30.00"), date(2026, 3, 5)
    )
    await db_session.commit()

    async def _txn_rows(date_from: date, date_to: date) -> list[dict]:
        invoices = await AccountingExportService.fetch(
            db_session, test_clinic.id, date_from, date_to, None, "transaction"
        )
        return await AccountingExportService.payment_rows(
            db_session, test_clinic.id, invoices, date_from, date_to, "transaction"
        )

    february_rows = await _txn_rows(date(2026, 2, 1), date(2026, 2, 28))
    assert [r["importe"] for r in february_rows] == [Decimal("100.00")], (
        "February must show only the payment, not the March refund"
    )

    march_rows = await _txn_rows(date(2026, 3, 1), date(2026, 3, 31))
    assert [r["importe"] for r in march_rows] == [Decimal("-30.00")], (
        "March must show only the refund, not the February payment"
    )

    january_rows = await _txn_rows(date(2026, 1, 1), date(2026, 1, 31))
    assert january_rows == [], "January had no cash event of its own in transaction mode"


@pytest.mark.asyncio
async def test_invoice_period_basis_still_prints_every_row_regardless_of_cash_date(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    """Regression guard: the pre-existing invoice-cohort behavior is
    completely unchanged by this fix — once an invoice is in scope, every
    payment/refund row it has is printed, whatever its own date."""
    user_id = await _me(client, auth_headers)
    inv = await _invoice(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        number="FAC-TXN-C",
        issue_date_=date(2026, 1, 15),
    )
    payment = await _payment_with_links(
        db_session,
        test_clinic.id,
        test_patient.id,
        user_id,
        Decimal("100.00"),
        [(inv.id, Decimal("100.00"))],
        payment_date_=date(2026, 2, 10),
    )
    await _refund(
        db_session, test_clinic.id, payment.id, user_id, Decimal("30.00"), date(2026, 3, 5)
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(
        db_session, test_clinic.id, date(2026, 1, 1), date(2026, 1, 31), None
    )
    rows = await AccountingExportService.payment_rows(db_session, test_clinic.id, invoices)
    assert sorted(r["importe"] for r in rows) == [Decimal("-30.00"), Decimal("100.00")]


@pytest.mark.asyncio
async def test_mixed_vat_rate_is_varios(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)
    await _invoice(
        db_session, test_clinic.id, test_patient.id, user_id, number="FAC-9", rates=[21.0, 10.0]
    )
    await db_session.commit()

    invoices = await AccountingExportService.fetch(db_session, test_clinic.id, None, None, None)
    rows = AccountingExportService.invoice_rows(invoices)
    assert rows[0]["tipo_iva"] == "varios"


@pytest.mark.asyncio
async def test_clinic_isolation(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)
    await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-A")

    other = Clinic(id=uuid4(), name="Other", tax_id="B99999999")
    db_session.add(other)
    await db_session.flush()
    other_patient = Patient(id=uuid4(), clinic_id=other.id, first_name="O", last_name="P")
    db_session.add(other_patient)
    await db_session.flush()
    await _invoice(db_session, other.id, other_patient.id, user_id, number="FAC-B")
    await db_session.commit()

    invoices = await InvoiceService.list_for_export(db_session, test_clinic.id)
    assert {i.invoice_number for i in invoices} == {"FAC-A"}


# --- HTTP endpoints ----------------------------------------------------------


@pytest.mark.asyncio
async def test_preview_and_download(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
):
    user_id = await _me(client, auth_headers)
    inv = await _invoice(db_session, test_clinic.id, test_patient.id, user_id, number="FAC-1")
    await _pay_invoice(
        db_session, test_clinic.id, test_patient.id, user_id, inv.id, Decimal("121.00")
    )
    await db_session.commit()

    res = await client.get(
        "/api/v1/accounting_export/preview?date_from=2026-05-01&date_to=2026-05-31",
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["invoice_count"] == 1
    assert data["payment_count"] == 1

    res = await client.get(
        "/api/v1/accounting_export/run?date_from=2026-05-01&date_to=2026-05-31&separator=;",
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert set(zf.namelist()) == {"facturas.csv", "cobros.csv"}
        facturas = zf.read("facturas.csv").decode("utf-8")
        assert facturas.startswith("﻿")  # BOM
        assert "FAC-1" in facturas
        assert "121,00" in facturas  # comma decimals for separator ";"


@pytest.mark.asyncio
async def test_requires_permission(
    db_session: AsyncSession,
    client: AsyncClient,
    test_clinic: Clinic,
):
    # Receptionist has no accounting_export permissions.
    user = User(
        id=uuid4(),
        email="recep@example.com",
        password_hash=hash_password("ReceptionPass1234"),
        first_name="Re",
        last_name="Cept",
        is_active=True,
        token_version=0,
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=test_clinic.id, role="receptionist")
    )
    await db_session.commit()
    token = create_access_token(user.id, token_version=user.token_version)

    res = await client.get(
        "/api/v1/accounting_export/preview",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 403


@pytest.mark.parametrize(
    "role,expected",
    [
        ("admin", True),
        ("dentist", False),
        ("receptionist", False),
    ],
)
def test_rbac_admin_only(role: str, expected: bool):
    assert has_permission(role, "accounting_export.export.read") is expected
    assert has_permission(role, "accounting_export.export.run") is expected
