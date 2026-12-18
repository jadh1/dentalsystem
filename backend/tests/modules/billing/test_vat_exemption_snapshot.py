"""FIN-10 (financial architecture program F5): VAT exemption reason,
structurally snapshotted end to end.

A catalog item's VAT type can carry a statutory exemption note (e.g.
the Spanish dental exemption "art. 20.Uno.5º LIVA"). Before this, that
note never flowed anywhere past the VAT type itself -- a budget item
(and, from it, an invoice line) had no field to carry it, so staff had
to type it in by hand on every invoice.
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
from app.modules.budget.models import BudgetItem
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory, VatType
from app.modules.patients.models import Patient

EXEMPT_NOTE = "art. 20.Uno.5º LIVA"


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession) -> dict:
    org = Organization(id=uuid4(), name="VAT Exemption Test Org")
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"vatexempt-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="VatExempt",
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
        name="VAT Exemption Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))

    exempt_vat = VatType(
        id=uuid4(),
        clinic_id=clinic.id,
        names={"es": "Exento", "en": "Exempt"},
        rate=Decimal("0"),
        legal_note=EXEMPT_NOTE,
        is_default=True,
        is_system=True,
    )
    db.add(exempt_vat)
    await db.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="vat_exempt_test", names={"es": "T", "en": "T"}
    )
    db.add(category)
    await db.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code=f"VEX-{uuid4().hex[:6]}",
        names={"es": "Tratamiento exento", "en": "Exempt treatment"},
        default_price=Decimal("100.00"),
        vat_type_id=exempt_vat.id,
        treatment_scope="whole_tooth",
    )
    db.add(catalog_item)

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="VatExempt",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)
    await db.commit()

    return {
        "headers": _headers(user),
        "clinic_id": str(clinic.id),
        "catalog_item_id": str(catalog_item.id),
        "vat_type_id": str(exempt_vat.id),
        "patient_id": str(patient.id),
    }


async def test_budget_item_snapshots_vat_exempt_reason_from_catalog(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    budget = await client.post(
        "/api/v1/budget/budgets",
        json={"patient_id": ctx["patient_id"], "valid_from": "2026-12-18"},
        headers=ctx["headers"],
    )
    assert budget.status_code == 201, budget.text
    budget_id = budget.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
        headers=ctx["headers"],
    )
    assert item.status_code == 201, item.text
    assert item.json()["data"]["vat_exempt_reason"] == EXEMPT_NOTE

    db_item = (
        await db_session.execute(
            select(BudgetItem).where(BudgetItem.id == item.json()["data"]["id"])
        )
    ).scalar_one()
    assert db_item.vat_exempt_reason == EXEMPT_NOTE


async def test_invoice_from_budget_inherits_the_snapshotted_exemption_reason(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    budget = await client.post(
        "/api/v1/budget/budgets",
        json={"patient_id": ctx["patient_id"], "valid_from": "2026-12-18"},
        headers=ctx["headers"],
    )
    budget_id = budget.json()["data"]["id"]
    item = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
        headers=ctx["headers"],
    )
    item_id = item.json()["data"]["id"]
    accepted = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/accept",
        headers=ctx["headers"],
        json={"signature": {"signed_by_name": "Test", "relationship_to_patient": "patient"}},
    )
    assert accepted.status_code == 200, accepted.text

    invoice = await client.post(
        f"/api/v1/billing/invoices/from-budget/{budget_id}",
        json={"items": [{"budget_item_id": item_id}]},
        headers=ctx["headers"],
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    fetched = await client.get(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["data"]["items"][0]["vat_exempt_reason"] == EXEMPT_NOTE


async def test_manual_invoice_item_auto_fills_exemption_reason_from_vat_type(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={
            "description": "Manual exempt line",
            "unit_price": "50.00",
            "vat_type_id": ctx["vat_type_id"],
        },
    )
    assert item.status_code == 201, item.text
    assert item.json()["data"]["vat_exempt_reason"] == EXEMPT_NOTE


async def test_manual_invoice_item_explicit_reason_is_never_overridden(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={
            "description": "Manual exempt line, custom reason",
            "unit_price": "50.00",
            "vat_type_id": ctx["vat_type_id"],
            "vat_exempt_reason": "Custom clinical reason",
        },
    )
    assert item.status_code == 201, item.text
    assert item.json()["data"]["vat_exempt_reason"] == "Custom clinical reason"
