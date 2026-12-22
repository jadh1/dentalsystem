"""FIN-01/FIN-15 (financial architecture program F4): the authoritative
patient receivable, exercised against the canonical program's own §2/§7
worked numeric scenarios.

Fixture setup mirrors test_treatment_reversal.py's own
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
from app.modules.billing.models import InvoiceSeries
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory, VatType
from app.modules.patients.models import Patient


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession, *, vat_rate: str = "0") -> dict:
    org = Organization(id=uuid4(), name="Receivable Test Org", base_currency="USD")
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"receivable-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Receivable",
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
        name="Receivable Test Clinic",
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
        rate=Decimal(vat_rate),
        is_default=True,
        is_system=True,
    )
    db.add(vat_type)
    await db.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="receivable_test", names={"es": "T", "en": "T"}
    )
    db.add(category)
    await db.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code=f"REC-{uuid4().hex[:6]}",
        names={"es": "Tratamiento", "en": "Treatment"},
        default_price=Decimal("90.00"),
        vat_type_id=vat_type.id,
        treatment_scope="whole_tooth",
    )
    db.add(catalog_item)

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Receivable",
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
        "clinic_id": str(clinic.id),
        "catalog_item_id": str(catalog_item.id),
        "patient_id": str(patient.id),
    }


async def _receivable(client: AsyncClient, ctx: dict) -> dict:
    resp = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/receivable-summary",
        headers=ctx["headers"],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def _perform_treatment(client: AsyncClient, ctx: dict, *, tooth: int = 11) -> str:
    created = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=ctx["headers"],
        json={
            "catalog_item_id": ctx["catalog_item_id"],
            "clinical_type": "filling_composite",
            "tooth_numbers": [tooth],
            "status": "planned",
        },
    )
    assert created.status_code == 201, created.text
    treatment_id = created.json()["data"]["id"]
    performed = await client.patch(
        f"/api/v1/odontogram/treatments/{treatment_id}/perform", headers=ctx["headers"], json={}
    )
    assert performed.status_code == 200, performed.text
    return treatment_id


async def test_90_treatment_no_invoice_no_payment_is_fully_receivable(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    await _perform_treatment(client, ctx)

    summary = await _receivable(client, ctx)
    assert Decimal(summary["invoiced_open_balance"]) == Decimal("0.00")
    assert Decimal(summary["uninvoiced_gross"]) == Decimal("90.00")
    assert Decimal(summary["receivable"]) == Decimal("90.00")
    assert Decimal(summary["net_due"]) == Decimal("90.00")


async def test_payment_before_invoice_issuance_immediately_reduces_net_due(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """§2's A0 scenario: a prepayment before any invoice exists must
    immediately drop the amount to actually collect, even though the
    raw receivable (the uninvoiced charge) is still real and billable."""
    ctx = await _setup(db_session)
    await _perform_treatment(client, ctx)

    paid = await client.post(
        f"/api/v1/payments?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "amount": "90.00",
            "method": "cash",
            "payment_date": "2026-12-17",
            "allocations": [{"target_type": "on_account", "amount": "90.00"}],
        },
    )
    assert paid.status_code == 201, paid.text

    summary = await _receivable(client, ctx)
    assert Decimal(summary["receivable"]) == Decimal("90.00"), (
        "the uninvoiced charge is still real and still billable"
    )
    assert Decimal(summary["available_credit"]) == Decimal("90.00")
    assert Decimal(summary["net_due"]) == Decimal("0.00")
    assert Decimal(summary["credit_surplus"]) == Decimal("0.00")


async def test_100_payment_against_90_treatment_shows_credit_surplus(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    await _perform_treatment(client, ctx)

    await client.post(
        f"/api/v1/payments?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "amount": "100.00",
            "method": "cash",
            "payment_date": "2026-12-17",
            "allocations": [{"target_type": "on_account", "amount": "100.00"}],
        },
    )

    summary = await _receivable(client, ctx)
    assert Decimal(summary["net_due"]) == Decimal("0.00")
    assert Decimal(summary["credit_surplus"]) == Decimal("10.00")


async def test_manual_draft_invoice_line_counts_toward_receivable(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-15: a manual charge (no earned entry at all) sitting on a
    still-draft invoice must count -- payments' own ledger structurally
    cannot see it (no PatientEarnedEntry row), so this is the whole
    point of computing receivable in billing, not payments."""
    ctx = await _setup(db_session)

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={"description": "Manual charge", "unit_price": "30.00", "quantity": 1},
    )
    assert item.status_code == 201, item.text

    summary = await _receivable(client, ctx)
    assert Decimal(summary["uninvoiced_gross"]) == Decimal("30.00")
    assert Decimal(summary["receivable"]) == Decimal("30.00")

    # Issuing it moves the same amount from the uninvoiced bucket to the
    # invoiced-open-balance bucket -- the total receivable must not change.
    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text

    after = await _receivable(client, ctx)
    assert Decimal(after["uninvoiced_gross"]) == Decimal("0.00")
    assert Decimal(after["invoiced_open_balance"]) == Decimal("30.00")
    assert Decimal(after["receivable"]) == Decimal("30.00")


async def test_manual_invoice_payment_does_not_double_book_as_available_credit(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-05: paying a manual (budget-free) invoice via the dedicated
    "pay now" endpoint allocates the payment on_account *and* links it
    to that one invoice directly (issue #178) -- the same money must
    never also show up as spendable credit. One euro settles one
    obligation, never two."""
    ctx = await _setup(db_session)

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={"description": "Manual charge", "unit_price": "50.00", "quantity": 1},
    )
    assert item.status_code == 201, item.text

    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text

    paid = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/payments",
        headers=ctx["headers"],
        json={"amount": "50.00", "method": "cash", "payment_date": "2026-12-17"},
    )
    assert paid.status_code == 201, paid.text

    summary = await _receivable(client, ctx)
    assert Decimal(summary["invoiced_open_balance"]) == Decimal("0.00")
    assert Decimal(summary["available_credit"]) == Decimal("0.00"), (
        "the 50 just paid is already spent on this invoice -- it must not also "
        "appear as unassigned patient credit"
    )
    assert Decimal(summary["receivable"]) == Decimal("0.00")
    assert Decimal(summary["net_due"]) == Decimal("0.00")


async def test_tax_inclusive_treatment_fully_paid_has_zero_net_due(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-01: a 90 + 11% VAT = 99.90 treatment, invoiced and paid in
    full, must settle to exactly zero -- not a phantom balance from
    comparing a tax-exclusive figure against a tax-inclusive payment."""
    ctx = await _setup(db_session, vat_rate="11")
    # taxation_enabled defaults False for a new organization (2026-12-17
    # correction) -- this test is specifically about the taxed case.
    enabled = await client.put(
        "/api/v1/organizations/financial-settings",
        headers=ctx["headers"],
        json={"taxation_enabled": True},
    )
    assert enabled.status_code == 200, enabled.text

    treatment_id = await _perform_treatment(client, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert eligible.status_code == 200, eligible.text
    entry = eligible.json()["data"][0]
    assert Decimal(entry["amount"]) == Decimal("90.00")
    assert Decimal(entry["vat_rate"]) == Decimal("11")

    summary_before = await _receivable(client, ctx)
    assert Decimal(summary_before["uninvoiced_gross"]) == Decimal("99.90")

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]
    await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": entry["id"]},
    )
    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text
    assert Decimal(issued.json()["data"]["total"]) == Decimal("99.90")

    await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/payments",
        headers=ctx["headers"],
        json={"amount": "99.90", "method": "cash", "payment_date": "2026-12-17"},
    )

    summary_after = await _receivable(client, ctx)
    assert Decimal(summary_after["receivable"]) == Decimal("0.00")
    assert Decimal(summary_after["net_due"]) == Decimal("0.00")
    _ = treatment_id


async def test_earned_linked_draft_line_never_drops_out_of_receivable(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #78 (DF-77): linking a direct treatment's earned entry to
    a still-draft invoice used to make the charge disappear from the
    patient's receivable entirely. `list_uninvoiced_earned_entries`
    excludes any entry referenced by *any* invoice item the instant
    `create_from_earned_entry` links it to the draft -- but the draft-
    manual-lines query only ever counted lines with no earned-entry
    link at all, so the same charge was invisible in both buckets until
    the invoice was actually issued. Receivable must stay at 90.00
    throughout: before linking, right after linking to the draft, and
    after issuing (just moving buckets, never changing the total)."""
    ctx = await _setup(db_session)
    await _perform_treatment(client, ctx)

    before = await _receivable(client, ctx)
    assert Decimal(before["uninvoiced_gross"]) == Decimal("90.00")
    assert Decimal(before["receivable"]) == Decimal("90.00")

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    earned_entry_id = eligible.json()["data"][0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    link = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": earned_entry_id},
    )
    assert link.status_code == 201, link.text

    # Still a draft -- the charge must not have vanished.
    while_draft = await _receivable(client, ctx)
    assert Decimal(while_draft["invoiced_open_balance"]) == Decimal("0.00")
    assert Decimal(while_draft["uninvoiced_gross"]) == Decimal("90.00"), (
        "an earned-linked draft line must still count toward receivable"
    )
    assert Decimal(while_draft["receivable"]) == Decimal("90.00")

    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text

    after_issue = await _receivable(client, ctx)
    assert Decimal(after_issue["uninvoiced_gross"]) == Decimal("0.00")
    assert Decimal(after_issue["invoiced_open_balance"]) == Decimal("90.00")
    assert Decimal(after_issue["receivable"]) == Decimal("90.00"), (
        "issuing must only move the charge between buckets, never change the total"
    )


async def test_deleting_a_draft_restores_its_direct_treatment_line_as_uninvoiced(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #169: delete_invoice only sets Invoice.deleted_at (status
    stays "draft") and never touches the item's earned_entry_id - a
    direct-treatment line on a deleted draft used to stay permanently
    excluded from "uninvoiced" (the re-link guard checked for *any*
    existing InvoiceItem row regardless of its invoice's state) while
    simultaneously not counting toward receivable either (the draft-
    manual bucket's own query had no deleted_at filter, but this
    specific accounting only kept the SAME line counted while the
    invoice stayed a non-deleted draft - deleting it dropped it from
    that bucket too) - the charge vanished from the patient's balance
    and could never be billed again. One legal re-link must now work.
    """
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    entry_id = eligible.json()["data"][0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]
    linked = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": entry_id},
    )
    assert linked.status_code == 201, linked.text

    summary = await _receivable(client, ctx)
    assert Decimal(summary["receivable"]) == Decimal("90.00"), (
        "linked to a live draft - still fully receivable"
    )

    deleted = await client.delete(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert deleted.status_code == 204, deleted.text

    after_delete = await _receivable(client, ctx)
    assert Decimal(after_delete["receivable"]) == Decimal("90.00"), (
        "the treatment still happened - deleting the draft that held its stale link "
        "must not make the charge vanish from the patient's balance"
    )
    assert Decimal(after_delete["uninvoiced_gross"]) == Decimal("90.00"), (
        "exactly one restored direct charge, back in the uninvoiced bucket"
    )

    eligible_again = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert any(e["id"] == entry_id for e in eligible_again.json()["data"]), (
        "the entry must become invoiceable again, not permanently stranded"
    )

    new_invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    new_invoice_id = new_invoice.json()["data"]["id"]
    relinked = await client.post(
        f"/api/v1/billing/invoices/{new_invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": entry_id},
    )
    assert relinked.status_code == 201, f"one legal re-link must succeed: {relinked.text}"

    issued = await client.post(
        f"/api/v1/billing/invoices/{new_invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text

    reversed_resp = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "GitHub #169 regression"},
    )
    assert reversed_resp.status_code == 200, (
        f"reversal must find and correct the NEW active link, not reject on the stale "
        f"deleted invoice's own link: {reversed_resp.text}"
    )


async def test_voiding_a_draft_restores_its_direct_treatment_line_as_uninvoiced(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Same bug, the void path: void_invoice sets status="voided" and
    deleted_at, but also never touches the item's earned_entry_id - a
    voided direct-treatment line used to vanish from BOTH receivable
    buckets entirely (excluded from uninvoiced by the unscoped "any
    link" check, and never counted anywhere since its invoice is no
    longer "draft") while still permanently blocking re-invoicing."""
    ctx = await _setup(db_session)
    await _perform_treatment(client, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    entry_id = eligible.json()["data"][0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]
    await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": entry_id},
    )

    voided = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/void", headers=ctx["headers"], json={}
    )
    assert voided.status_code == 200, voided.text

    after_void = await _receivable(client, ctx)
    assert Decimal(after_void["receivable"]) == Decimal("90.00"), (
        "voiding must not make a real, already-performed treatment disappear from "
        "the patient's balance"
    )

    eligible_again = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert any(e["id"] == entry_id for e in eligible_again.json()["data"])


async def test_deleting_a_draft_drops_its_manual_charge_from_receivable(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Contrast case: a MANUAL line (no earned entry at all) has
    nothing to "restore" - deleting its draft must still correctly
    drop it from receivable entirely (zero deleted manual charges
    counted), confirming the new deleted_at filter on the draft-manual
    bucket query doesn't just add more counting by accident."""
    ctx = await _setup(db_session)

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]
    await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items",
        headers=ctx["headers"],
        json={"description": "Manual charge", "unit_price": "30.00", "quantity": 1},
    )

    before = await _receivable(client, ctx)
    assert Decimal(before["receivable"]) == Decimal("30.00")

    deleted = await client.delete(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert deleted.status_code == 204, deleted.text

    after = await _receivable(client, ctx)
    assert Decimal(after["receivable"]) == Decimal("0.00"), (
        "a manual charge on a deleted draft has nothing to restore - it must drop "
        "out of receivable entirely, not keep counting"
    )
