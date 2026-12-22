"""DIR-01 (financial architecture program F3): direct, budget-free
treatment-to-invoice linkage.

End-to-end through the real event chain: odontogram's
`PATCH /treatments/{id}/perform` -> `odontogram.treatment.performed`
(now carrying `vat_rate`) -> payments' `on_treatment_performed` (now
persisting it onto `PatientEarnedEntry.vat_rate`) -> billing's new
`POST /invoices/{id}/items/from-earned-entry`, which snapshots that
rate onto the invoice line without ever re-deriving it from the
catalog item live. Also covers §3's live "eligible work" query and
the "never invoice the same entry twice" guard.

Mirrors `test_treatments.py`'s own clinic/patient fixture pattern
(a dedicated clinic via `auth_headers`'s shared user, no Organization
needed — this feature has no currency/org-settings dependency).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory, VatType


async def _setup(db_session: AsyncSession, client: AsyncClient, auth_headers: dict) -> dict:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]

    clinic = Clinic(
        id=uuid4(),
        name="DIR-01 Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    db_session.add(clinic)
    await db_session.flush()
    db_session.add(ClinicMembership(id=uuid4(), user_id=user_id, clinic_id=clinic.id, role="admin"))

    vat = VatType(
        id=uuid4(),
        clinic_id=clinic.id,
        names={"es": "General", "en": "Standard"},
        rate=21,
        is_default=True,
        is_system=True,
    )
    db_session.add(vat)
    await db_session.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="dir01", names={"es": "T", "en": "T"}
    )
    db_session.add(category)
    await db_session.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code="DIR01-001",
        names={"es": "Empaste", "en": "Filling"},
        default_price=Decimal("100.00"),
        vat_type_id=vat.id,
        treatment_scope="whole_tooth",
    )
    db_session.add(catalog_item)
    await db_session.commit()

    patient_resp = await client.post(
        "/api/v1/patients",
        headers=auth_headers,
        json={"first_name": "Dir", "last_name": "One"},
    )
    patient_id = patient_resp.json()["data"]["id"]

    return {
        "clinic_id": str(clinic.id),
        "catalog_item_id": str(catalog_item.id),
        "patient_id": patient_id,
    }


async def _perform_direct_treatment(client: AsyncClient, auth_headers: dict, ctx: dict) -> str:
    created = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=auth_headers,
        json={
            "catalog_item_id": ctx["catalog_item_id"],
            "clinical_type": "filling_composite",
            "tooth_numbers": [11],
            "status": "planned",
        },
    )
    assert created.status_code == 201, created.text
    treatment_id = created.json()["data"]["id"]

    performed = await client.patch(
        f"/api/v1/odontogram/treatments/{treatment_id}/perform",
        headers=auth_headers,
        json={},
    )
    assert performed.status_code == 200, performed.text
    return treatment_id


async def test_direct_treatment_appears_in_uninvoiced_earned_entries(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    response = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    entries = response.json()["data"]
    assert len(entries) == 1
    assert Decimal(entries[0]["amount"]) == Decimal("100.00")
    assert Decimal(entries[0]["vat_rate"]) == Decimal("21")


async def test_linking_to_invoice_preserves_amount_and_vat_rate_and_removes_from_eligible_list(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    earned_entry_id = eligible.json()["data"][0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert item.status_code == 201, item.text
    data = item.json()["data"]
    # §2's "pure linking operation": the amount/rate that was actually
    # earned, preserved exactly — not re-derived from the catalog item.
    assert Decimal(data["unit_price"]) == Decimal("100.00")
    assert Decimal(data["vat_rate"]) == Decimal("21")
    assert Decimal(data["line_tax"]) == Decimal("21.00")
    assert Decimal(data["line_total"]) == Decimal("121.00")

    # The linked entry no longer shows up as eligible work.
    eligible_after = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    assert eligible_after.json()["data"] == []


async def test_linking_the_same_earned_entry_twice_is_rejected(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    earned_entry_id = eligible.json()["data"][0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    invoice_id = invoice.json()["data"]["id"]

    first = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert first.status_code == 201, first.text

    second_invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    second_invoice_id = second_invoice.json()["data"]["id"]

    second = await client.post(
        f"/api/v1/billing/invoices/{second_invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert second.status_code == 400, second.text
    assert "already" in second.json()["message"].lower()


async def test_eligible_work_is_scoped_to_its_own_patient(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    other_patient = await client.post(
        "/api/v1/patients",
        headers=auth_headers,
        json={"first_name": "Other", "last_name": "Patient"},
    )
    other_patient_id = other_patient.json()["data"]["id"]

    response = await client.get(
        f"/api/v1/billing/patients/{other_patient_id}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"] == []


async def test_linking_earned_entry_to_a_different_patients_invoice_is_rejected(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    """GitHub #79 (DF-78): a direct-treatment invoice line must stay
    attributed to the same patient as the earned entry it links --
    linking patient A's earned entry onto an invoice already addressed
    to patient B would bill B for a treatment A actually received."""
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    earned_entry_id = eligible.json()["data"][0]["id"]

    other_patient = await client.post(
        "/api/v1/patients",
        headers=auth_headers,
        json={"first_name": "Other", "last_name": "Patient"},
    )
    other_patient_id = other_patient.json()["data"]["id"]

    other_invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": other_patient_id},
    )
    assert other_invoice.status_code == 201, other_invoice.text
    other_invoice_id = other_invoice.json()["data"]["id"]

    link = await client.post(
        f"/api/v1/billing/invoices/{other_invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert link.status_code == 400, link.text
    assert "different patient" in link.json()["message"].lower()

    # The entry is still untouched and still eligible for its own patient.
    still_eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    assert len(still_eligible.json()["data"]) == 1


async def test_reassigning_invoice_patient_is_rejected_once_a_direct_treatment_line_is_linked(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    """GitHub #79 (DF-78): the write-time half of the same invariant --
    once a draft invoice carries an earned-linked line, reassigning the
    invoice's own patient must be rejected (mirrors the existing
    budget-link guard), since it would otherwise leave
    `InvoiceItem.earned_entry_id` pointing at a `PatientEarnedEntry` for
    the OLD patient while the invoice now bills a different one. A
    truly unlinked draft must still allow the patient to be changed."""
    ctx = await _setup(db_session, client, auth_headers)
    await _perform_direct_treatment(client, auth_headers, ctx)

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    earned_entry_id = eligible.json()["data"][0]["id"]

    other_patient = await client.post(
        "/api/v1/patients",
        headers=auth_headers,
        json={"first_name": "Other", "last_name": "Patient"},
    )
    other_patient_id = other_patient.json()["data"]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    invoice_id = invoice.json()["data"]["id"]

    link = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert link.status_code == 201, link.text

    reassign = await client.put(
        f"/api/v1/billing/invoices/{invoice_id}",
        headers=auth_headers,
        json={"patient_id": other_patient_id},
    )
    assert reassign.status_code == 400, reassign.text
    assert "direct treatment" in reassign.json()["message"].lower()

    # A genuinely unlinked draft can still have its patient changed.
    unlinked_invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    unlinked_invoice_id = unlinked_invoice.json()["data"]["id"]
    reassign_unlinked = await client.put(
        f"/api/v1/billing/invoices/{unlinked_invoice_id}",
        headers=auth_headers,
        json={"patient_id": other_patient_id},
    )
    assert reassign_unlinked.status_code == 200, reassign_unlinked.text
    assert reassign_unlinked.json()["data"]["patient_id"] == other_patient_id


# ---------------------------------------------------------------------------
# DIR-02 / STG-01 verification (financial architecture program F3):
# "no budget-free plan activation" and "staged billing without a
# budget" were listed as needing new code (a new `activate_directly`
# method/endpoint; a new session-to-invoice link). Direct inspection
# before writing either found that the mechanism already exists and
# needed no new code, only this verification:
#   - `VALID_PLAN_TRANSITIONS` (treatment_plan/service.py) allows
#     draft -> pending -> active with no budget involved at all — only
#     the dedicated `confirm()` method creates a budget as a side
#     effect; the generic `PATCH /treatment-plans/{id}/status` endpoint
#     (already permission-gated, already existing) does not.
#   - A session's `amount` is set at add-time from the treatment's own
#     `price_snapshot` (catalog-derived), never from a budget —
#     §8's design was already true in the code before this program
#     touched anything.
#   - `on_session_completed` (payments/events.py) writes a
#     `PatientEarnedEntry` for every completed session regardless of
#     whether a budget exists — the exact same table DIR-01's
#     `create_from_earned_entry`/`list_uninvoiced_earned_entries`
#     already query, with no session-vs-direct distinction in either.
# This test proves the full chain end to end on a plan that never
# touches a budget at any point. A session-keyed earned entry's
# `vat_rate` is wired the same way as the direct path (both read the
# same `Treatment.vat_rate_snapshot`) — asserted explicitly below.
# ---------------------------------------------------------------------------


async def test_budget_free_plan_activation_and_staged_session_billing(
    db_session: AsyncSession, client: AsyncClient, auth_headers: dict
) -> None:
    ctx = await _setup(db_session, client, auth_headers)

    treatment = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=auth_headers,
        json={
            "catalog_item_id": ctx["catalog_item_id"],
            "clinical_type": "filling_composite",
            "tooth_numbers": [21],
            "status": "planned",
        },
    )
    assert treatment.status_code == 201, treatment.text
    treatment_id = treatment.json()["data"]["id"]

    plan = await client.post(
        "/api/v1/treatment_plan/treatment-plans",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"], "title": "Budget-free plan"},
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["data"]["id"]

    added = await client.post(
        f"/api/v1/treatment_plan/treatment-plans/{plan_id}/items",
        headers=auth_headers,
        json={"treatment_id": treatment_id},
    )
    assert added.status_code == 201, added.text
    item = added.json()["data"]
    item_id = item["id"]
    session_id = item["sessions"][0]["id"]
    assert Decimal(item["sessions"][0]["amount"]) == Decimal("100.00")

    # draft -> pending -> active, through the generic status endpoint —
    # never /confirm, never a budget of any kind.
    to_pending = await client.patch(
        f"/api/v1/treatment_plan/treatment-plans/{plan_id}/status",
        headers=auth_headers,
        json={"status": "pending"},
    )
    assert to_pending.status_code == 200, to_pending.text
    assert to_pending.json()["data"]["budget_id"] is None

    to_active = await client.patch(
        f"/api/v1/treatment_plan/treatment-plans/{plan_id}/status",
        headers=auth_headers,
        json={"status": "active"},
    )
    assert to_active.status_code == 200, to_active.text
    assert to_active.json()["data"]["budget_id"] is None

    completed = await client.patch(
        f"/api/v1/treatment_plan/treatment-plans/{plan_id}/items/{item_id}"
        f"/sessions/{session_id}/complete",
        headers=auth_headers,
        json={},
    )
    assert completed.status_code == 200, completed.text

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=auth_headers,
    )
    assert eligible.status_code == 200, eligible.text
    entries = eligible.json()["data"]
    assert len(entries) == 1
    assert Decimal(entries[0]["amount"]) == Decimal("100.00")
    # Session-keyed entries carry a vat_rate too (same
    # Treatment.vat_rate_snapshot the direct path reads) — not just the
    # null-session case.
    assert Decimal(entries[0]["vat_rate"]) == Decimal("21")
    earned_entry_id = entries[0]["id"]

    invoice = await client.post(
        "/api/v1/billing/invoices",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"]},
    )
    invoice_id = invoice.json()["data"]["id"]

    invoice_item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=auth_headers,
        json={"earned_entry_id": earned_entry_id},
    )
    assert invoice_item.status_code == 201, invoice_item.text
    data = invoice_item.json()["data"]
    assert Decimal(data["unit_price"]) == Decimal("100.00")
    assert Decimal(data["vat_rate"]) == Decimal("21")
    assert Decimal(data["line_tax"]) == Decimal("21.00")
    assert Decimal(data["line_total"]) == Decimal("121.00")
