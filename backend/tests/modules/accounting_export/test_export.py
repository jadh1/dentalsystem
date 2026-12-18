"""Tests for the accounting_export module.

Covers row building, the off-books invoice-centric boundary, clinic
isolation, and the HTTP endpoints (preview + ZIP download + RBAC).
"""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.permissions import has_permission
from app.core.auth.service import create_access_token, hash_password
from app.modules.accounting_export.service import AccountingExportService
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
) -> Invoice:
    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        invoice_number=number,
        sequential_number=sum(ord(c) for c in number),
        status=status,
        issue_date=date(2026, 5, 15),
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
    pay_rows = AccountingExportService.payment_rows(invoices)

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
    pay_rows = AccountingExportService.payment_rows(invoices)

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
    pay_rows = AccountingExportService.payment_rows(invoices)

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
    pay_rows = AccountingExportService.payment_rows(invoices)

    correction_a = next(r for r in pay_rows if r["factura"] == "FAC-SPLIT-A" and r["importe"] < 0)
    correction_b = next(r for r in pay_rows if r["factura"] == "FAC-SPLIT-B" and r["importe"] < 0)
    assert correction_a["importe"] == Decimal("-60.00")
    assert correction_b["importe"] == Decimal("-40.00")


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
