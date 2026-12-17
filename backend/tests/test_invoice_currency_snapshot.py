"""CUR-08 (financial architecture program F4 foundation): an issued
invoice's legal total must be expressed in the currency it was actually
issued in, immutably — a later clinic currency-override change must
never retroactively relabel it.

Fixture setup mirrors ``test_treatment_reversal.py``'s own
Organization/User/Clinic/Patient/InvoiceSeries recipe.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.billing.models import Invoice, InvoiceSeries
from app.modules.catalog.models import TreatmentCategory, VatType
from app.modules.patients.models import Patient


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession) -> dict:
    org = Organization(
        id=uuid4(),
        name="CUR-08 Test Org",
        base_currency="USD",
        secondary_currency="LBP",
    )
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"cur08-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Cur08",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()

    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(id=uuid4(), user_id=user.id, organization_id=org.id, role_id=role.id)
    )

    clinic = Clinic(
        id=uuid4(),
        name="CUR-08 Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        currency=None,  # no override yet -- inherits the org's USD base
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))

    vat_type = VatType(
        id=uuid4(),
        clinic_id=clinic.id,
        names={"es": "General", "en": "Standard"},
        rate=Decimal("0"),
        is_default=True,
        is_system=True,
    )
    db.add(vat_type)

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="cur08_test", names={"es": "T", "en": "T"}
    )
    db.add(category)

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Cur08",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)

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
    await db.commit()

    return {
        "headers": _headers(user),
        "clinic_id": clinic.id,
        "patient_id": str(patient.id),
    }


async def test_issued_invoice_keeps_its_currency_after_clinic_override_changes(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)

    created = await client.post(
        "/api/v1/billing/invoices",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"]},
    )
    assert created.status_code == 201, created.text
    invoice_id = created.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={"description": "Manual line", "unit_price": "90.00", "quantity": 1},
    )
    assert item.status_code == 201, item.text

    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["data"]["currency"] == "USD"

    # The clinic now overrides to the org's own secondary currency --
    # a legitimate, allowed change (F2's validation only rejects an
    # unsupported *third* currency, never base-or-secondary).
    clinic = await db_session.get(Clinic, ctx["clinic_id"])
    clinic.currency = "LBP"
    await db_session.commit()

    after = await client.get(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert after.status_code == 200, after.text
    assert after.json()["data"]["currency"] == "USD", (
        "an issued invoice's own currency must never follow a later clinic override"
    )

    credit_note = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/credit-note",
        headers=ctx["headers"],
        json={"reason": "Test correction"},
    )
    assert credit_note.status_code == 201, credit_note.text
    assert credit_note.json()["data"]["currency"] == "USD", (
        "a credit note must inherit the original invoice's currency, not the clinic's current one"
    )


async def test_draft_invoice_has_no_currency_snapshot_yet(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)

    created = await client.post(
        "/api/v1/billing/invoices",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["data"]["currency"] is None

    invoice = await db_session.get(Invoice, created.json()["data"]["id"])
    assert invoice.currency is None
