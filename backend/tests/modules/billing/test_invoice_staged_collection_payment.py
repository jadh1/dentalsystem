"""F6 Task 31: ``InvoicePaymentApply.pending_collection_id`` passthrough.

Business rule: a bank_transfer/direct_debit payment is never recorded
directly (``payments.workflow.record_payment`` is the one chokepoint
rejecting these two methods without a valid, already-claimed
``StagedCollection``). ``POST /billing/invoices/{id}/payments`` is a
*second* entry point into that same chokepoint (the first is
``POST /payments``) — before this fix it never threaded
``pending_collection_id`` through at all, so a staged collection
confirmed via the invoice-collection UI path (``InvoiceCollectModal``)
would unconditionally 422 with "requires a pending_collection_id",
even with a valid, already-claimed row in hand.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.billing.models import Invoice, InvoiceItem, InvoiceSeries
from app.modules.patients.models import Patient
from app.modules.payments.staged_collection import StagedCollection


async def _draft_invoice(db: AsyncSession, clinic: Clinic, patient: Patient, user_id) -> Invoice:
    db.add(
        InvoiceSeries(
            id=uuid4(),
            clinic_id=clinic.id,
            prefix="FAC",
            series_type="invoice",
            is_default=True,
        )
    )
    inv = Invoice(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        status="draft",
        billing_name="Cliente Test",
        billing_tax_id="B12345678",
        subtotal=Decimal("100.00"),
        total=Decimal("100.00"),
        created_by=user_id,
    )
    db.add(inv)
    await db.flush()
    db.add(
        InvoiceItem(
            id=uuid4(),
            clinic_id=clinic.id,
            invoice_id=inv.id,
            description="Servicio",
            unit_price=Decimal("100.00"),
            quantity=1,
            vat_rate=0.0,
            line_subtotal=Decimal("100.00"),
            line_tax=Decimal("0.00"),
            line_total=Decimal("100.00"),
            display_order=0,
        )
    )
    await db.commit()
    return inv


async def _user_id(db: AsyncSession):
    return (await db.execute(select(User))).scalars().first().id


@pytest.mark.asyncio
async def test_invoice_payment_with_bank_transfer_and_no_staged_collection_is_422(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """Pre-fix baseline: the chokepoint's own rejection is unchanged."""
    inv = await _draft_invoice(db_session, test_clinic, test_patient, await _user_id(db_session))
    issued = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/issue", json={}, headers=auth_headers
    )
    assert issued.status_code == 200, issued.text

    resp = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/payments",
        json={
            "amount": "100.00",
            "method": "bank_transfer",
            "payment_date": date.today().isoformat(),
        },
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text
    assert "pending_collection_id" in resp.text


@pytest.mark.asyncio
async def test_invoice_payment_confirms_a_staged_bank_transfer_collection(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """The actual fix: a valid, already-claimed StagedCollection id now
    confirms successfully through the invoice-collection endpoint.
    """
    inv = await _draft_invoice(db_session, test_clinic, test_patient, await _user_id(db_session))
    issued = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/issue", json={}, headers=auth_headers
    )
    assert issued.status_code == 200, issued.text

    claim = await client.post(
        "/api/v1/payments/staged-collections",
        json={
            "patient_id": str(test_patient.id),
            "method": "bank_transfer",
            "amount": "100.00",
            "allocations": [{"target_type": "on_account", "amount": "100.00"}],
        },
        headers=auth_headers,
    )
    assert claim.status_code == 201, claim.text
    staged_id = claim.json()["data"]["id"]
    assert claim.json()["data"]["status"] == "pending"

    confirm = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/payments",
        json={
            "amount": "100.00",
            "method": "bank_transfer",
            "payment_date": date.today().isoformat(),
            "pending_collection_id": staged_id,
        },
        headers=auth_headers,
    )
    assert confirm.status_code == 201, confirm.text

    staged_after = await db_session.get(StagedCollection, staged_id)
    await db_session.refresh(staged_after)
    assert staged_after.status == "confirmed"
    assert str(staged_after.confirmed_payment_id) == confirm.json()["data"]["payment_id"]


@pytest.mark.asyncio
async def test_invoice_payment_rejects_a_stray_pending_collection_id_for_cash(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """Mirrors ``record_payment``'s own guard: ``pending_collection_id``
    is only valid for the staged methods — never silently ignored for
    cash/card.
    """
    inv = await _draft_invoice(db_session, test_clinic, test_patient, await _user_id(db_session))
    issued = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/issue", json={}, headers=auth_headers
    )
    assert issued.status_code == 200, issued.text

    resp = await client.post(
        f"/api/v1/billing/invoices/{inv.id}/payments",
        json={
            "amount": "100.00",
            "method": "cash",
            "payment_date": date.today().isoformat(),
            "pending_collection_id": str(uuid4()),
        },
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text
