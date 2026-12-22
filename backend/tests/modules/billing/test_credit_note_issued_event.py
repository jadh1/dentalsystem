"""B34 (Phase 1 reconciliation D.2/D.4): ``credit_note.issued`` now has a
publisher. ``invoice.issued`` fires identically for a regular invoice and
a credit note, so this pins the dedicated event: published only for the
credit-note leg, never for a plain invoice, with the right payload shape.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.events import EventType, event_bus
from app.modules.billing.models import Invoice, InvoiceItem, InvoiceSeries
from app.modules.billing.service import InvoiceService
from app.modules.billing.workflow import InvoiceWorkflowService
from app.modules.patients.models import Patient


async def _user_id(db: AsyncSession):
    return (await db.execute(select(User))).scalars().first().id


async def _reloaded(db: AsyncSession, clinic: Clinic, invoice_id) -> Invoice:
    """``invoice.items`` is lazy; a prior ``commit()`` expires it, and an
    async session can't service a lazy load from plain attribute access
    (``MissingGreenlet``) — same reload the real issue endpoint does."""
    return await InvoiceService.get_invoice(
        db, clinic.id, invoice_id, include_items=True, include_payments=False
    )


async def _draft_invoice(db: AsyncSession, clinic: Clinic, patient: Patient, user_id) -> Invoice:
    db.add(
        InvoiceSeries(
            id=uuid4(), clinic_id=clinic.id, prefix="FAC", series_type="invoice", is_default=True
        )
    )
    db.add(
        InvoiceSeries(
            id=uuid4(),
            clinic_id=clinic.id,
            prefix="RECT",
            series_type="credit_note",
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


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


@pytest.mark.asyncio
async def test_issuing_a_plain_invoice_does_not_publish_credit_note_issued(
    test_clinic: Clinic, test_patient: Patient, db_session: AsyncSession, monkeypatch
) -> None:
    user_id = await _user_id(db_session)
    inv = await _draft_invoice(db_session, test_clinic, test_patient, user_id)
    inv = await _reloaded(db_session, test_clinic, inv.id)
    calls = _record_published(monkeypatch)

    await InvoiceWorkflowService.issue_invoice(db_session, inv, user_id)

    assert EventType.CREDIT_NOTE_ISSUED not in [c[0] for c in calls]
    assert EventType.INVOICE_ISSUED in [c[0] for c in calls]


@pytest.mark.asyncio
async def test_issuing_a_credit_note_publishes_credit_note_issued(
    test_clinic: Clinic, test_patient: Patient, db_session: AsyncSession, monkeypatch
) -> None:
    user_id = await _user_id(db_session)
    original = await _draft_invoice(db_session, test_clinic, test_patient, user_id)
    original = await _reloaded(db_session, test_clinic, original.id)
    original = await InvoiceWorkflowService.issue_invoice(db_session, original, user_id)

    credit_note = await InvoiceWorkflowService.create_credit_note(
        db_session, original, user_id, reason="Patient refund"
    )
    await db_session.commit()
    credit_note = await _reloaded(db_session, test_clinic, credit_note.id)
    calls = _record_published(monkeypatch)

    await InvoiceWorkflowService.issue_invoice(db_session, credit_note, user_id)

    credit_note_events = [data for etype, data in calls if etype == EventType.CREDIT_NOTE_ISSUED]
    assert len(credit_note_events) == 1
    payload = credit_note_events[0]
    assert payload["clinic_id"] == str(test_clinic.id)
    assert payload["credit_note_id"] == str(credit_note.id)
    assert payload["original_invoice_id"] == str(original.id)
    assert payload["original_invoice_number"] == original.invoice_number
    assert payload["patient_id"] == str(test_patient.id)


@pytest.mark.asyncio
async def test_credit_note_issued_event_carries_the_original_documents_currency(
    test_clinic: Clinic, test_patient: Patient, db_session: AsyncSession, monkeypatch
) -> None:
    """GitHub #380: the event must carry the *issued document's own*
    currency (CUR-08's snapshot, frozen at the original invoice's own
    issue time) — never the clinic's currency *at credit-note time*,
    which can differ if the clinic's currency changed in between. The
    original invoice is issued while the clinic is on EUR; the clinic
    is then switched to USD before the credit note is created and
    issued. The event's own `currency` must still read EUR."""
    user_id = await _user_id(db_session)
    test_clinic.currency = "EUR"
    await db_session.commit()

    original = await _draft_invoice(db_session, test_clinic, test_patient, user_id)
    original = await _reloaded(db_session, test_clinic, original.id)
    original = await InvoiceWorkflowService.issue_invoice(db_session, original, user_id)
    assert original.currency == "EUR"

    test_clinic.currency = "USD"
    await db_session.commit()

    credit_note = await InvoiceWorkflowService.create_credit_note(
        db_session, original, user_id, reason="Patient refund"
    )
    await db_session.commit()
    credit_note = await _reloaded(db_session, test_clinic, credit_note.id)
    assert credit_note.currency == "EUR", "the credit note must inherit the original's currency"
    calls = _record_published(monkeypatch)

    await InvoiceWorkflowService.issue_invoice(db_session, credit_note, user_id)

    credit_note_events = [data for etype, data in calls if etype == EventType.CREDIT_NOTE_ISSUED]
    assert len(credit_note_events) == 1
    assert credit_note_events[0]["currency"] == "EUR", (
        "the event must report the document's own currency, not the clinic's "
        "current one (USD) which changed after the original invoice was issued"
    )
