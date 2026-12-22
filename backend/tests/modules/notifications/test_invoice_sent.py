"""GitHub #381: sending an invoice returned HTTP 200 and recorded a "sent"
history entry even though nothing was queued — ``on_invoice_sent`` read
``invoice.balance_due`` directly off the ORM object (removed as a stored
column; it's computed via ``compute_paid_summary`` now), caught the
resulting ``AttributeError`` itself, and returned cleanly before the
event bus ever saw a failure.

These exercise the real HTTP path end to end (issue -> send-email ->
outbox row), the same way the ticket's own reproduction did.
"""

from __future__ import annotations

from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import CommunicationMessage
from tests.modules.billing.helpers import accepted_budget, invoice_from_budget
from tests.test_budget import budget_clinic_setup  # noqa: F401  (re-exported fixture)

B = "/api/v1/billing/invoices"
TODAY = date.today().isoformat()


async def _issued_invoice(client: AsyncClient, h: dict, setup: dict) -> dict:
    budget_id, item_id = await accepted_budget(client, h, setup)
    r = await client.put(
        f"/api/v1/patients/{setup['patient_id']}", json={"billing_tax_id": "12345678Z"}, headers=h
    )
    assert r.status_code == 200, r.text
    for prefix, series_type in (("FAC", "invoice"), ("RECT", "credit_note")):
        r = await client.post(
            "/api/v1/billing/series",
            json={"prefix": prefix, "series_type": series_type, "is_default": True},
            headers=h,
        )
        assert r.status_code == 201, r.text
    inv = await invoice_from_budget(client, h, budget_id, item_id)
    r = await client.post(f"{B}/{inv['id']}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text
    return (await client.get(f"{B}/{inv['id']}", headers=h)).json()["data"]


@pytest.mark.asyncio
async def test_sending_an_issued_invoice_actually_queues_an_email_with_the_real_balance(
    client: AsyncClient,
    auth_headers: dict,
    budget_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)
    assert inv["total"] == "100.00"

    r = await client.post(
        f"{B}/{inv['id']}/send-email", json={"send_method": "email"}, headers=h
    )
    assert r.status_code == 200, r.text

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.clinic_id == budget_clinic_setup["clinic_id"],
                CommunicationMessage.template_key == "invoice_sent",
            )
        )
    ).scalar_one_or_none()
    assert row is not None, (
        "no outbox row was created — the handler's AttributeError on "
        "invoice.balance_due silently swallowed the enqueue (GitHub #381)"
    )
    assert row.status in ("queued", "sent", "sending")
    assert row.context_data["balance_due"] == 100.0
    assert row.context_data["total"] == 100.0


@pytest.mark.asyncio
async def test_sending_a_partially_paid_invoice_reports_the_real_outstanding_amount(
    client: AsyncClient,
    auth_headers: dict,
    budget_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    r = await client.post(
        f"{B}/{inv['id']}/payments",
        json={"amount": "40.00", "method": "cash", "payment_date": TODAY},
        headers=h,
    )
    assert r.status_code == 201, r.text

    r = await client.post(
        f"{B}/{inv['id']}/send-email", json={"send_method": "email"}, headers=h
    )
    assert r.status_code == 200, r.text

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.clinic_id == budget_clinic_setup["clinic_id"],
                CommunicationMessage.template_key == "invoice_sent",
            )
        )
    ).scalar_one_or_none()
    assert row is not None
    # 100 total, 40 paid -> 60 still due. Proves the fix calls the real
    # compute_paid_summary helper rather than a stale/missing attribute.
    assert row.context_data["balance_due"] == 60.0
    assert row.context_data["total"] == 100.0
