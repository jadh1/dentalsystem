"""Phase 4 Batch 10: organization-level billing report.

ADR 0048 (Model B) moved this endpoint's auth gate and aggregation scope
from "clinics the caller has a ClinicMembership in" to a real
organization-scoped permission check (``require_org_permission`` via
``OrganizationContext``) gating "every clinic in the organization" —
the privilege-escalation/tenant-isolation/revocation adversarial
coverage for that move lives in
``tests/test_organization_scoped_rbac.py``, not duplicated here. This
file covers what's specific to the report itself: aggregation
correctness (per-clinic rows + organization totals) and that both
organization-system roles can reach it per their declared grants.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization, OrganizationMembership, Role, User
from app.core.auth.service import create_access_token
from app.modules.billing.models import Invoice
from app.modules.patients.models import Patient


async def _make_org(db: AsyncSession, name: str = "Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _make_clinic(db: AsyncSession, organization_id, name: str, tax_id: str) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=tax_id,
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _headers_for(db: AsyncSession, email: str) -> tuple[dict[str, str], User]:
    user = User(
        id=uuid4(),
        email=email,
        password_hash="not-a-real-hash",
        first_name="Test",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}, user


async def _org_member(db: AsyncSession, user_id, organization_id, role_name: str) -> None:
    from sqlalchemy import select

    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(
            id=uuid4(), user_id=user_id, organization_id=organization_id, role_id=role.id
        )
    )


async def _invoice(
    db: AsyncSession,
    clinic_id,
    created_by,
    *,
    total: str,
    status: str = "issued",
    currency: str | None = None,
    credit_note_for_id=None,
) -> Invoice:
    patient = Patient(id=uuid4(), clinic_id=clinic_id, first_name="Test", last_name="Patient")
    db.add(patient)
    await db.flush()
    invoice = Invoice(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient.id,
        invoice_number=f"INV-{uuid4().hex[:8]}",
        issue_date=date(2026, 6, 1),
        due_date=date(2026, 6, 30),
        total=Decimal(total),
        status=status,
        currency=currency,
        credit_note_for_id=credit_note_for_id,
        created_by=created_by,
    )
    db.add(invoice)
    await db.flush()
    return invoice


@pytest.mark.asyncio
async def test_org_admin_sees_aggregated_totals_across_every_clinic(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Per-clinic rows and organization totals both reflect every clinic
    in the organization, summed correctly — not just "clinic is present",
    the gap the pre-ADR-0048 test suite never actually checked."""
    org = await _make_org(db_session)
    headers, user = await _headers_for(db_session, "org-admin-totals@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")

    clinic_a = await _make_clinic(db_session, org.id, "Clinic A", "B88888881")
    clinic_b = await _make_clinic(db_session, org.id, "Clinic B", "B88888882")
    await _invoice(db_session, clinic_a.id, user.id, total="100.00")
    await _invoice(db_session, clinic_b.id, user.id, total="50.00")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert Decimal(data["total_invoiced"]) == Decimal("150.00")
    assert data["invoice_count"] == 2
    by_clinic = {c["clinic_id"]: c for c in data["clinics"]}
    assert Decimal(by_clinic[str(clinic_a.id)]["total_invoiced"]) == Decimal("100.00")
    assert Decimal(by_clinic[str(clinic_b.id)]["total_invoiced"]) == Decimal("50.00")


@pytest.mark.asyncio
async def test_org_reporting_viewer_can_read_the_report(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """``org_reporting_viewer``'s one declared grant
    (``reports.organization.read``) is exactly this endpoint — a
    read-only org-level viewer must reach it."""
    org = await _make_org(db_session)
    headers, user = await _headers_for(db_session, "org-viewer-reads@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_org_billing_summary_keeps_different_currencies_in_separate_buckets(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """GitHub #161: a $100 USD invoice and a 9,000,000 LBP invoice must
    never be blended into one meaningless "9,000,100" total — neither
    per clinic nor across the organization."""
    org = await _make_org(db_session)
    headers, user = await _headers_for(db_session, "org-admin-currency@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_admin")

    clinic_usd = await _make_clinic(db_session, org.id, "Clinic USD", "B88888883")
    clinic_lbp = await _make_clinic(db_session, org.id, "Clinic LBP", "B88888884")
    await _invoice(db_session, clinic_usd.id, user.id, total="100.00", currency="USD")
    await _invoice(db_session, clinic_lbp.id, user.id, total="9000000.00", currency="LBP")
    await db_session.commit()

    response = await client.get(
        "/api/v1/reports/organization/billing-summary",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]

    by_currency = {b["currency"]: b for b in data["by_currency"]}
    assert set(by_currency) == {"USD", "LBP"}
    assert Decimal(by_currency["USD"]["total_invoiced"]) == Decimal("100.00")
    assert Decimal(by_currency["LBP"]["total_invoiced"]) == Decimal("9000000.00")
    # The headline total must mirror exactly one real bucket, never a
    # blended cross-currency sum.
    assert Decimal(data["total_invoiced"]) in (Decimal("100.00"), Decimal("9000000.00"))
    assert data["invoice_count"] == 2

    by_clinic = {c["clinic_id"]: c for c in data["clinics"]}
    assert by_clinic[str(clinic_usd.id)]["currency"] == "USD"
    assert Decimal(by_clinic[str(clinic_usd.id)]["total_invoiced"]) == Decimal("100.00")
    assert by_clinic[str(clinic_lbp.id)]["currency"] == "LBP"
    assert Decimal(by_clinic[str(clinic_lbp.id)]["total_invoiced"]) == Decimal("9000000.00")
