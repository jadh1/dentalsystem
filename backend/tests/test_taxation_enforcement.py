"""Organization-level taxation enforcement (financial architecture
program F2, §10) — ``OrganizationFinancialSettings.taxation_enabled``
is checked at calculation time, never by mutating a stored
classification (``VatType.rate``, ``vat_type_id``).

Covers: budget items, direct invoice items, credit-note reversal
(preserves the *original* charge's tax state, not today's flag), and
the "no retroactive change" invariant.

Fixture helpers mirror ``test_organization_financial_settings.py`` /
``test_organization_regional_settings.py`` (own Organization + User +
OrganizationMembership + Clinic + ClinicMembership, own ``_headers``)
rather than the shared ``auth_headers`` fixture, which has no
organization membership.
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
from app.modules.billing.models import InvoiceSeries
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory, VatType
from app.modules.patients.models import Patient


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession) -> dict:
    org = Organization(id=uuid4(), name="Taxation Test Org")
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"tax-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Tax",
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
        name="Taxation Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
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
        rate=Decimal("21"),
        is_default=True,
        is_system=True,
    )
    db.add(vat_type)
    await db.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="tax_test", names={"es": "T", "en": "T"}
    )
    db.add(category)
    await db.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code="TAX-001",
        names={"es": "Tratamiento", "en": "Treatment"},
        default_price=Decimal("100.00"),
        vat_type_id=vat_type.id,
        treatment_scope="whole_tooth",
    )
    db.add(catalog_item)

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Tax",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)

    db.add(
        InvoiceSeries(
            id=uuid4(),
            clinic_id=clinic.id,
            prefix="FAC",
            series_type="invoice",
            is_default=True,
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
        "clinic_id": str(clinic.id),
        "catalog_item_id": str(catalog_item.id),
        "patient_id": str(patient.id),
        "vat_type_id": str(vat_type.id),
    }


async def _set_taxation_enabled(client: AsyncClient, headers: dict, enabled: bool) -> None:
    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"taxation_enabled": enabled},
        headers=headers,
    )
    assert response.status_code == 200, response.text


async def _create_budget(client: AsyncClient, ctx: dict) -> str:
    response = await client.post(
        "/api/v1/budget/budgets",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"], "valid_from": "2026-12-16"},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


async def test_budget_item_tax_is_zero_while_taxation_disabled_but_vat_rate_unchanged(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], False)

    budget_id = await _create_budget(client, ctx)
    response = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    assert response.status_code == 201, response.text
    item = response.json()["data"]

    # The stored classification is the item's own declared rate —
    # never mutated by the org's taxation_enabled flag.
    assert Decimal(item["vat_rate"]) == Decimal("21")
    # The calculation respects taxation_enabled: no tax charged.
    assert Decimal(item["line_tax"]) == Decimal("0.00")
    assert Decimal(item["line_total"]) == Decimal(item["line_subtotal"])


async def test_budget_item_tax_is_charged_when_taxation_enabled(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    # taxation_enabled now defaults False for a new org (2026-12-17
    # correction) — explicit enable required.
    await _set_taxation_enabled(client, ctx["headers"], True)

    budget_id = await _create_budget(client, ctx)
    response = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    assert response.status_code == 201, response.text
    item = response.json()["data"]

    assert Decimal(item["vat_rate"]) == Decimal("21")
    assert Decimal(item["line_tax"]) == Decimal("21.00")  # 100 * 21%
    assert Decimal(item["line_total"]) == Decimal("121.00")


async def test_re_enabling_taxation_does_not_retroactively_change_an_already_priced_item(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """§10: only the *current* calculation is overridden — an item
    already priced while taxation was disabled keeps its own line_tax
    forever, even after the org flag flips back on."""
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], False)

    budget_id = await _create_budget(client, ctx)
    created = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    item_id = created.json()["data"]["id"]
    assert Decimal(created.json()["data"]["line_tax"]) == Decimal("0.00")

    await _set_taxation_enabled(client, ctx["headers"], True)

    refetched = await client.get(f"/api/v1/budget/budgets/{budget_id}", headers=ctx["headers"])
    item = next(i for i in refetched.json()["data"]["items"] if i["id"] == item_id)
    assert Decimal(item["line_tax"]) == Decimal("0.00")  # unchanged, not retroactively taxed


async def test_header_recalculation_does_not_retax_an_already_priced_line(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """DF-19 (GitHub #20): ``BudgetService._recalculate_totals`` (run
    whenever items change — adding a second line, here) must not
    re-derive VAT for *every* line using the organization's *current*
    taxation_enabled flag. A line priced while taxation was enabled
    keeps its own frozen 21.00 tax even after the flag flips off and a
    second, genuinely untaxed line is added — the header's own
    total_tax must be the sum of each line's own frozen tax, not a
    uniform re-application of today's flag to yesterday's lines."""
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], True)

    budget_id = await _create_budget(client, ctx)
    first = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    assert Decimal(first.json()["data"]["line_tax"]) == Decimal("21.00")

    await _set_taxation_enabled(client, ctx["headers"], False)

    second = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    assert second.status_code == 201, second.text
    assert Decimal(second.json()["data"]["line_tax"]) == Decimal("0.00")

    refetched = await client.get(f"/api/v1/budget/budgets/{budget_id}", headers=ctx["headers"])
    budget = refetched.json()["data"]
    first_item = next(i for i in budget["items"] if i["id"] == first.json()["data"]["id"])
    second_item = next(i for i in budget["items"] if i["id"] == second.json()["data"]["id"])
    # Neither line was retroactively touched by the header recalculation.
    assert Decimal(first_item["line_tax"]) == Decimal("21.00")
    assert Decimal(second_item["line_tax"]) == Decimal("0.00")
    # The header's own total_tax is the sum of each line's own frozen
    # tax (21.00 + 0.00), never 0.00 (today's flag applied to both).
    assert Decimal(budget["total_tax"]) == Decimal("21.00")
    assert Decimal(budget["total"]) == Decimal("221.00")


async def test_invoice_item_tax_is_zero_while_taxation_disabled(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], False)

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"]},
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={
            "description": "Taxation test line",
            "unit_price": "100.00",
            "quantity": 1,
            "vat_type_id": ctx["vat_type_id"],
        },
    )
    assert item.status_code == 201, item.text
    data = item.json()["data"]
    assert Decimal(data["vat_rate"]) == Decimal("21")
    assert Decimal(data["line_tax"]) == Decimal("0.00")


async def test_reordering_an_invoice_item_after_a_tax_switch_does_not_reprice_it(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #177: a line priced at 100 while taxation is disabled
    totals 100 (line_tax 0.00). Enabling taxation afterward and editing
    ONLY display_order — no price input — must leave the stored line
    untouched: 100/0.00, never retaxed to 121."""
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], False)

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"]},
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={
            "description": "Reorder test line",
            "unit_price": "100.00",
            "quantity": 1,
            "vat_type_id": ctx["vat_type_id"],
        },
    )
    assert item.status_code == 201, item.text
    item_id = item.json()["data"]["id"]
    assert Decimal(item.json()["data"]["line_total"]) == Decimal("100.00")

    await _set_taxation_enabled(client, ctx["headers"], True)

    reordered = await client.put(
        f"/api/v1/billing/invoices/{invoice_id}/items/{item_id}",
        headers=ctx["headers"],
        json={"display_order": 5},
    )
    assert reordered.status_code == 200, reordered.text
    data = reordered.json()["data"]
    assert data["display_order"] == 5
    assert Decimal(data["line_tax"]) == Decimal("0.00"), (
        "a metadata-only edit (display_order) must never re-price the line under today's "
        "now-enabled taxation flag"
    )
    assert Decimal(data["line_total"]) == Decimal("100.00")

    refetched = (
        await client.get(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    ).json()["data"]
    assert Decimal(refetched["total"]) == Decimal("100.00")


async def test_reordering_a_budget_item_after_a_tax_switch_does_not_reprice_it(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Same GitHub #177 defect, budget side."""
    ctx = await _setup(db_session)
    await _set_taxation_enabled(client, ctx["headers"], False)

    budget_id = await _create_budget(client, ctx)
    item = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/items",
        headers=ctx["headers"],
        json={"catalog_item_id": ctx["catalog_item_id"], "quantity": 1},
    )
    assert item.status_code == 201, item.text
    item_id = item.json()["data"]["id"]
    assert Decimal(item.json()["data"]["line_tax"]) == Decimal("0.00")

    await _set_taxation_enabled(client, ctx["headers"], True)

    reordered = await client.put(
        f"/api/v1/budget/budgets/{budget_id}/items/{item_id}",
        headers=ctx["headers"],
        json={"display_order": 3},
    )
    assert reordered.status_code == 200, reordered.text
    data = reordered.json()["data"]
    assert Decimal(data["line_tax"]) == Decimal("0.00"), (
        "a metadata-only edit (display_order) must never re-price the line under today's "
        "now-enabled taxation flag"
    )


async def test_credit_note_reverses_the_original_charges_tax_state_not_todays_flag(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """A full credit note against an invoice issued while taxation was
    *enabled* must still reverse the real 21% tax even if the org later
    disables taxation — it is reversing a historical charge, not
    re-pricing it under today's policy."""
    ctx = await _setup(db_session)
    # taxation_enabled now defaults False for a new org (2026-12-17
    # correction) — explicit enable required before this invoice's line
    # is created, so it's actually taxed at issuance.
    await _set_taxation_enabled(client, ctx["headers"], True)

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"]},
    )
    invoice_id = invoice.json()["data"]["id"]
    await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={
            "description": "Taxed line",
            "unit_price": "100.00",
            "quantity": 1,
            "vat_type_id": ctx["vat_type_id"],
        },
    )
    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text

    # Taxation disabled *after* the invoice was issued and taxed.
    await _set_taxation_enabled(client, ctx["headers"], False)

    credit = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/credit-note",
        headers=ctx["headers"],
        json={"reason": "Taxation-enforcement test reversal"},
    )
    assert credit.status_code == 201, credit.text
    credit_note_id = credit.json()["data"]["id"]

    credit_detail = await client.get(
        f"/api/v1/billing/invoices/{credit_note_id}", headers=ctx["headers"]
    )
    assert credit_detail.status_code == 200, credit_detail.text
    credit_item = credit_detail.json()["data"]["items"][0]
    # The reversal still carries the real 21% tax that was actually
    # charged — not zeroed just because taxation is disabled today.
    assert Decimal(credit_item["line_tax"]) == Decimal("-21.00")


async def test_clinic_with_no_organization_at_all_still_defaults_to_taxed(
    db_session: AsyncSession,
) -> None:
    """A clinic with no organization at all (``organization_id`` is
    nullable — a legacy/fixture shape, not a "new organization") must
    keep the pre-correction "always taxed" behavior. Only a clinic that
    *belongs to* an organization can ever see the new off-by-default
    behavior (migration 0023) — flipping the fallback globally would
    have silently turned off taxation for every org-less clinic, caught
    for real via a regression in test_budget.py's
    test_global_discount_vat_on_discounted_base (uses the org-less
    shared test_clinic fixture, started computing 0 tax instead of the
    real VAT it always had)."""
    from app.core.auth.models import Clinic
    from app.core.utils.taxation import taxation_enabled_for_clinic

    clinic = Clinic(
        id=uuid4(),
        name="No-Organization Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    assert clinic.organization_id is None
    db_session.add(clinic)
    await db_session.commit()

    assert await taxation_enabled_for_clinic(db_session, clinic.id) is True
