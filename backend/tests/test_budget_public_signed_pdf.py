"""Regression coverage for the budget public signed-PDF data-contract
defect family (master ledger §Q.62, mandate Task 3).

Before this file there was **zero** test coverage of
``GET /public/budgets/{token}/pdf/signed`` at all — confirmed by grep
across the whole suite — which is exactly how the underlying defect
shipped undetected: ``public_router.py`` and ``workflow.py`` each built
a raw-SQL ``Row`` (missing ``timezone``/``organization``) instead of a
real ``Clinic`` ORM instance, and fed it into ``BudgetPDFService.
generate_pdf``, which needs both for ``effective_timezone(clinic)``.
Both call sites now fetch a real ``Clinic`` via
``db.get(Clinic, clinic_id, options=[selectinload(Clinic.organization)])``
— the same contract every other PDF-download call site in the app
already used — and a shared ``assert_real_clinic_or_none`` guard
(``core/pdf_branding.py``) now enforces that contract in all four PDF
services, not just budget's.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.modules.budget.models import Budget, BudgetItem, BudgetSignature
from app.modules.budget.pdf import BudgetPDFService
from app.modules.budget.workflow import BudgetWorkflowService
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory
from app.modules.patients.models import Patient

BUDGET = "/api/v1/budget/public/budgets"
PATIENT_PHONE = "+34600111222"  # last 4 "1222" — the phone_last4 knowledge factor


async def _org_clinic(
    db: AsyncSession, timezone: str | None = "Asia/Beirut"
) -> tuple[Organization, Clinic]:
    org = Organization(id=uuid4(), name="PDF Contract Org", timezone="Asia/Beirut")
    db.add(org)
    await db.flush()
    clinic = Clinic(
        id=uuid4(),
        name="PDF Contract Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
        timezone=timezone,
    )
    db.add(clinic)
    await db.flush()
    return org, clinic


async def _staff(db: AsyncSession, clinic_id: UUID) -> User:
    user = User(
        id=uuid4(),
        email=f"pdfbug-{uuid4().hex[:8]}@test.clinic",
        password_hash="not-a-real-hash",
        first_name="PDF",
        last_name="Staff",
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role="admin"))
    await db.commit()
    return user


async def _patient(db: AsyncSession, clinic_id: UUID) -> Patient:
    patient = Patient(
        id=uuid4(),
        clinic_id=clinic_id,
        first_name="Pub",
        last_name="Lic",
        phone=PATIENT_PHONE,
        email="public-pdf@example.com",
    )
    db.add(patient)
    await db.commit()
    return patient


async def _budget_with_item(
    db: AsyncSession, clinic_id: UUID, patient_id: UUID, user_id: UUID
) -> Budget:
    """A budget with exactly one line item — ``accept_budget`` rejects
    an empty budget, and every test here needs to reach acceptance."""
    budget = Budget(
        id=uuid4(),
        clinic_id=clinic_id,
        patient_id=patient_id,
        budget_number=f"PDFBUG-{uuid4().hex[:6]}",
        status="sent",
        valid_from=date.today() - timedelta(days=1),
        valid_until=date.today() + timedelta(days=30),
        created_by=user_id,
        total=Decimal("60.00"),
    )
    db.add(budget)
    await db.flush()

    category = TreatmentCategory(id=uuid4(), clinic_id=clinic_id, key=f"pdfbug-{uuid4().hex[:6]}")
    db.add(category)
    await db.flush()
    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic_id,
        category_id=category.id,
        internal_code=f"PDFBUG-{uuid4().hex[:6]}",
    )
    db.add(catalog_item)
    await db.flush()
    db.add(
        BudgetItem(
            id=uuid4(),
            clinic_id=clinic_id,
            budget_id=budget.id,
            catalog_item_id=catalog_item.id,
            unit_price=Decimal("60.00"),
            quantity=1,
            vat_rate=0.0,
            line_subtotal=Decimal("60.00"),
            line_discount=Decimal("0.00"),
            line_tax=Decimal("0.00"),
            line_total=Decimal("60.00"),
        )
    )
    await db.commit()
    return budget


async def _verified_cookie(client: AsyncClient, budget: Budget) -> str:
    verify = await client.post(
        f"{BUDGET}/{budget.public_token}/verify",
        json={"method": "phone_last4", "value": "1222"},
    )
    assert verify.status_code == 204, verify.text
    value = verify.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    return f"bdg_session_{budget.public_token}={value}"


async def _accept(client: AsyncClient, budget: Budget, cookie: str) -> None:
    response = await client.post(
        f"{BUDGET}/{budget.public_token}/accept",
        json={"signer_name": "Pub Lic"},
        headers={"Cookie": cookie},
    )
    assert response.status_code == 200, response.text


async def _full_accepted_flow(client: AsyncClient, db_session: AsyncSession, timezone: str | None):
    org, clinic = await _org_clinic(db_session, timezone)
    user = await _staff(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)
    budget = await _budget_with_item(db_session, clinic.id, patient.id, user.id)
    cookie = await _verified_cookie(client, budget)
    await _accept(client, budget, cookie)
    return org, clinic, budget, cookie


async def test_download_public_signed_pdf_returns_a_real_pdf_with_organization_inherited_timezone(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The actual bug: clinic.timezone is NULL (inheriting the
    organization's Asia/Beirut), the common post-migration case. Before
    the fix this raised an unhandled AttributeError (500)."""
    _org, _clinic, budget, cookie = await _full_accepted_flow(client, db_session, timezone=None)

    response = await client.get(
        f"{BUDGET}/{budget.public_token}/pdf/signed",
        headers={"Cookie": cookie},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    # A real WeasyPrint-rendered PDF, not a mocked response.
    assert response.content.startswith(b"%PDF-"), response.content[:20]


async def test_download_public_signed_pdf_with_explicit_clinic_timezone_override(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The other half of the contract: an explicit override (not
    inheriting) must keep working exactly as before."""
    _org, _clinic, budget, cookie = await _full_accepted_flow(
        client, db_session, timezone="Europe/Madrid"
    )

    response = await client.get(
        f"{BUDGET}/{budget.public_token}/pdf/signed",
        headers={"Cookie": cookie},
    )
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF-"), response.content[:20]


async def test_download_public_signed_pdf_404_when_not_yet_accepted(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, clinic = await _org_clinic(db_session, None)
    user = await _staff(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)
    budget = await _budget_with_item(db_session, clinic.id, patient.id, user.id)
    cookie = await _verified_cookie(client, budget)

    response = await client.get(
        f"{BUDGET}/{budget.public_token}/pdf/signed",
        headers={"Cookie": cookie},
    )
    assert response.status_code == 404, response.text


async def test_download_public_signed_pdf_404_for_unknown_token(client: AsyncClient) -> None:
    response = await client.get(f"{BUDGET}/{uuid4()}/pdf/signed")
    assert response.status_code == 404, response.text


async def test_download_public_signed_pdf_requires_the_session_cookie(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Accepted and signed, but the request carries no cookie at all —
    same per-token session requirement as every other data-bearing
    public endpoint."""
    _org, _clinic, budget, _cookie = await _full_accepted_flow(client, db_session, timezone=None)

    # httpx's AsyncClient keeps its own cookie jar and would otherwise
    # silently re-attach the cookie _full_accepted_flow's /verify and
    # /accept calls already set on it — clear it to actually send no
    # cookie, the condition this test means to exercise.
    client.cookies.clear()
    response = await client.get(f"{BUDGET}/{budget.public_token}/pdf/signed")
    assert response.status_code == 401, response.text


async def test_download_public_signed_pdf_rejects_a_cookie_scoped_to_a_different_token(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Cross-link isolation: a valid, signed cookie for budget B must
    never unlock budget A's signed PDF — the actual security property
    that makes a stolen cookie from one patient's link harmless to
    another's (CLAUDE.md: 'a stolen cookie from one budget cannot
    unlock another')."""
    _org_a, _clinic_a, budget_a, _cookie_a = await _full_accepted_flow(
        client, db_session, timezone=None
    )
    _org_b, _clinic_b, budget_b, cookie_b = await _full_accepted_flow(
        client, db_session, timezone=None
    )

    # Clear httpx's own cookie jar first — it already holds both
    # genuine cookies from the two flows above, and we want this
    # request to carry exactly one, explicit, forged Cookie header
    # with no ambiguity about what else might be auto-attached.
    client.cookies.clear()

    # budget_b's cookie, sent under budget_a's expected cookie name.
    forged_name = f"bdg_session_{budget_a.public_token}"
    forged_value = cookie_b.split("=", 1)[1]

    response = await client.get(
        f"{BUDGET}/{budget_a.public_token}/pdf/signed",
        headers={"Cookie": f"{forged_name}={forged_value}"},
    )
    assert response.status_code == 401, response.text


async def test_accept_budget_computes_document_hash_with_organization_inherited_timezone(
    db_session: AsyncSession,
) -> None:
    """Direct test of workflow.py's fix: before it, the raw-SQL Row
    passed into generate_pdf() made effective_timezone() raise
    AttributeError, silently swallowed by accept_budget's best-effort
    try/except — document_hash was just never set, with no visible
    error anywhere. This proves it is now actually computed."""
    org, clinic = await _org_clinic(db_session, timezone=None)  # inherits Asia/Beirut
    user = await _staff(db_session, clinic.id)
    patient = await _patient(db_session, clinic.id)
    budget = await _budget_with_item(db_session, clinic.id, patient.id, user.id)

    # Re-fetch with items eagerly loaded — exactly what every real
    # caller (public_router.py, router.py) does before calling
    # accept_budget. Calling it on the bare just-constructed instance
    # would lazy-load budget.items outside the async greenlet context.
    from app.modules.budget.service import BudgetService

    budget = await BudgetService.get_budget(db_session, clinic.id, budget.id, include_items=True)

    await BudgetWorkflowService.accept_budget(
        db_session,
        budget,
        signature_data={
            "signed_by_name": "Pub Lic",
            "relationship_to_patient": "patient",
            "signature_method": "click_accept",
            "signature_data": None,
        },
        accepted_by=user.id,
        accepted_via="remote_link",
    )
    await db_session.commit()

    signature = (
        await db_session.execute(
            select(BudgetSignature).where(BudgetSignature.budget_id == budget.id)
        )
    ).scalar_one()
    assert signature.document_hash is not None
    assert len(signature.document_hash) == 64  # sha256 hex digest


class _NotAClinic(NamedTuple):
    """Duck-types just enough to be mistaken for a Clinic row by
    anything that doesn't check the type — the exact shape of the bug
    this guard exists to catch."""

    name: str = "Fake Clinic"
    address: dict | None = None
    phone: str | None = None
    email: str | None = None
    settings: dict | None = None
    currency: str = "EUR"


async def test_budget_pdf_generation_rejects_a_raw_row_instead_of_a_real_clinic() -> None:
    fake = _NotAClinic()
    with pytest.raises(TypeError, match="Clinic ORM instance"):
        await BudgetPDFService.generate_pdf(
            budget=None,  # never reached — the guard runs first
            clinic=fake,
        )


async def test_billing_pdf_generation_also_rejects_a_raw_row() -> None:
    """The same contract guard is wired into every sibling PDF
    service, not just budget's — proving this is one uniform input
    contract, not a budget-specific patch."""
    from app.modules.billing.pdf import InvoicePDFService

    fake = _NotAClinic()
    with pytest.raises(TypeError, match="Clinic ORM instance"):
        await InvoicePDFService.generate_pdf(
            invoice=None,
            clinic=fake,
        )


async def test_pdf_generation_still_accepts_none_clinic() -> None:
    """None is the documented, intentional "no clinic" case (a few
    renderers fall back to a generic label) — the guard must not
    reject it."""
    from app.core.pdf_branding import assert_real_clinic_or_none

    assert_real_clinic_or_none(None)  # must not raise
